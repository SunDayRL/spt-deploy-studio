"""归档解压：优先调用 7-Zip（大文件速度快、兼容 7z/rar），回退 Python 解压。"""

from __future__ import annotations

import os
import queue
import re
import shutil
import subprocess
import threading
import zipfile
from collections.abc import Callable
from pathlib import Path

from spt_deploy_studio.core.environment import find_7zip

ProgressFn = Callable[[float, str], None]
LogFn = Callable[[str], None]
CancelFn = Callable[[], bool] | None


class ExtractCancelled(InterruptedError):
    """用户取消了解压；继承 InterruptedError，部署编排统一识别为“已取消”而不是失败。"""


def _safe_target(dest: Path, member: str) -> Path:
    """防止Zip Slip路径穿越。"""
    normalized = member.replace("\\", "/")
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        raise ValueError(f"归档包含非法绝对路径：{member}")
    parts = [p for p in normalized.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise ValueError(f"归档包含非法上级目录：{member}")
    return dest.joinpath(*parts)


def _decode_zip_name(info: zipfile.ZipInfo) -> str:
    name = info.filename
    if not (info.flag_bits & 0x800):
        try:
            return name.encode("cp437").decode("utf-8")
        except UnicodeError:
            try:
                return name.encode("cp437").decode("gb18030")
            except UnicodeError:
                return name
    return name


def _extract_zip(
    archive: Path,
    dest: Path,
    on_progress: ProgressFn,
    cancel_check: CancelFn,
) -> None:
    with zipfile.ZipFile(archive) as zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        total = sum(max(i.file_size, 1) for i in infos) or 1
        done = 0
        for idx, info in enumerate(infos, 1):
            if cancel_check and cancel_check():
                raise ExtractCancelled()
            target = _safe_target(dest, _decode_zip_name(info))
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, target.open("wb") as dst:
                while True:
                    if cancel_check and cancel_check():
                        raise ExtractCancelled()
                    chunk = src.read(1024 * 1024)
                    if not chunk:
                        break
                    dst.write(chunk)
                    done += len(chunk)
            on_progress(min(100.0, done / total * 100), f"{idx}/{len(infos)} · {target.name}")


def _extract_with_7z(
    sevenzip: Path,
    archive: Path,
    dest: Path,
    on_progress: ProgressFn,
    on_log: LogFn,
    cancel_check: CancelFn,
) -> None:
    cmd = [
        str(sevenzip),
        "x",
        str(archive),
        f"-o{dest}",
        "-y",
        "-bso1",
        "-bse1",
        "-bsp1",
    ]
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        bufsize=0,
    )
    assert proc.stdout is not None
    # 7-Zip 的进度以 \r 输出，且读取管道会阻塞；用后台线程把原始字节送入队列，
    # 主线程轮询取消标志，保证取消后能立刻终止 7z 而不是卡在 read() 上。
    output_queue: queue.Queue[bytes | None] = queue.Queue()

    def _pump(stream) -> None:
        try:
            fd = stream.fileno()
            while True:
                data = os.read(fd, 4096)
                if not data:
                    break
                output_queue.put(data)
        except (OSError, ValueError):
            pass
        finally:
            output_queue.put(None)

    pump_thread = threading.Thread(target=_pump, args=(proc.stdout,), daemon=True)
    pump_thread.start()
    buffer = ""
    last_pct = -1

    def _parse_output() -> None:
        nonlocal buffer, last_pct
        # 7-Zip -bsp1 的进度用退格符在同一行刷新，不能只按换行切分；
        # 直接在缓冲中取最新的百分比，保证界面进度与取消反馈及时。
        pct_matches = re.findall(r"(?<!\d)(\d{1,3})%", buffer)
        if pct_matches:
            pct = min(100, int(pct_matches[-1]))
            if pct != last_pct:
                last_pct = pct
                on_progress(float(pct), f"7-Zip 解压进度 {pct}%")
        lines = re.split(r"[\r\n]+", buffer)
        buffer = lines.pop()
        if len(buffer) > 8192:
            buffer = buffer[-8192:]
        for line in lines:
            text = line.strip()
            if not text:
                continue
            if "error" in text.lower() or "wrong" in text.lower() or "cannot" in text.lower():
                on_log(text)

    try:
        while True:
            if cancel_check and cancel_check():
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
                raise ExtractCancelled()
            try:
                chunk = output_queue.get(timeout=0.1)
            except queue.Empty:
                if proc.poll() is not None:
                    # 进程退出后再排空一次剩余输出，避免丢失最终进度
                    try:
                        chunk = output_queue.get_nowait()
                    except queue.Empty:
                        break
                else:
                    continue
            if chunk is None:
                # 等待后台读线程结束并处理残余 buffer
                break
            buffer += chunk.decode("utf-8", errors="replace")
            _parse_output()
        _parse_output()
        code = proc.wait()
        if code not in (0, 1):
            raise RuntimeError(f"7-Zip 解压失败（退出码 {code}）")
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
        try:
            proc.stdout.close()
        except OSError:
            pass


def _extract_with_py7zr(
    archive: Path,
    dest: Path,
    on_progress: ProgressFn,
    cancel_check: CancelFn,
) -> None:
    import py7zr

    with py7zr.SevenZipFile(archive, "r") as zf:
        entries = [f for f in zf.get_files() if not f.is_directory]
        total = sum(max(f.uncompressed, 1) for f in entries) or 1
        done = 0
        for idx, entry in enumerate(entries, 1):
            if cancel_check and cancel_check():
                raise ExtractCancelled()
            target = _safe_target(dest, entry.filename)
            target.parent.mkdir(parents=True, exist_ok=True)
            data = zf.read([entry.filename])[entry.filename]
            target.write_bytes(data.read())
            done += max(entry.uncompressed, 1)
            on_progress(min(100.0, done / total * 100), f"{idx}/{len(entries)} · {target.name}")


def extract_archive(
    archive: Path,
    dest: Path,
    *,
    on_progress: ProgressFn,
    on_log: LogFn,
    cancel_check: CancelFn = None,
    sevenzip: Path | None = None,
) -> None:
    """解压压缩包到目标目录。"""
    if not archive.is_file():
        raise FileNotFoundError(f"找不到压缩包：{archive}")
    dest.mkdir(parents=True, exist_ok=True)
    suffix = archive.suffix.lower()
    argv7z = sevenzip or find_7zip()

    on_log(f"解压 {archive.name} → {dest}")
    if suffix == ".zip":
        _extract_zip(archive, dest, on_progress, cancel_check)
    elif suffix in (".7z", ".rar", ".tar", ".gz") and argv7z:
        _extract_with_7z(argv7z, archive, dest, on_progress, on_log, cancel_check)
    elif suffix == ".7z":
        _extract_with_py7zr(archive, dest, on_progress, cancel_check)
    else:
        raise RuntimeError(
            f"不支持的归档格式 {suffix}，请安装 7-Zip 或提供 .zip / .7z 文件"
        )
    on_progress(100.0, "解压完成")


def find_in_tree(root: Path, filename: str, max_depth: int = 5) -> list[Path]:
    """在限定深度内查找文件（避免扫描整个游戏资源目录）。"""
    if not root.is_dir():
        return []
    matches: list[Path] = []
    base_depth = len(root.parts)

    for dirpath, dirnames, filenames in os.walk(root):
        depth = len(Path(dirpath).parts) - base_depth
        if depth >= max_depth:
            dirnames[:] = []
        if filename in filenames:
            matches.append(Path(dirpath) / filename)
    return sorted(matches, key=lambda p: (len(p.parts), str(p)))


def merge_tree(src: Path, dst: Path, *, on_file: Callable[[Path], None] | None = None) -> list[Path]:
    """把 src 目录内容合并到 dst，返回实际写入（新增或覆盖）的文件列表。"""
    changed: list[Path] = []
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        target = dst / item.name
        if item.is_dir():
            changed.extend(merge_tree(item, target, on_file=on_file))
        else:
            if target.exists():
                backup = target.with_name(target.name + ".spt_deploy_bak")
                if not backup.exists():
                    shutil.copy2(target, backup)
                # 无头副本与主目录可能通过 NTFS 硬链接共享同一 inode；
                # 覆盖前先断开链接，否则会把另一个目录里的同名文件一起改掉。
                try:
                    if target.is_file() and target.stat().st_nlink > 1:
                        target.unlink()
                except OSError:
                    pass
            shutil.copy2(item, target)
            changed.append(target)
            if on_file:
                on_file(target)
    return changed


def archive_info(archive: Path) -> str:
    """返回给 UI 提示用的归档简介。"""
    if not archive.is_file():
        return ""
    size_gb = archive.stat().st_size / (1024**3)
    if archive.suffix.lower() == ".zip":
        try:
            with zipfile.ZipFile(archive) as zf:
                return f"{len(zf.infolist())} 个条目 · {size_gb:.2f} GB"
        except (zipfile.BadZipFile, OSError):
            pass
    return f"{size_gb:.2f} GB"
