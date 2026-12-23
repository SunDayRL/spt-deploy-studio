"""归档解压：优先调用 7-Zip（大文件速度快、兼容 7z/rar），回退 Python 解压。"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import zipfile
from collections.abc import Callable
from pathlib import Path

from spt_deploy_studio.core.environment import find_7zip

ProgressFn = Callable[[float, str], None]
LogFn = Callable[[str], None]
CancelFn = Callable[[], bool] | None


class ExtractCancelled(Exception):
    """用户取消了解压。"""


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
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    assert proc.stdout is not None
    buffer = ""
    last_pct = -1
    try:
        while True:
            if cancel_check and cancel_check():
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                raise ExtractCancelled()
            chunk = proc.stdout.read(4096)
            if not chunk:
                break
            buffer += chunk
            lines = re.split(r"[\r\n]+", buffer)
            buffer = lines.pop()
            for line in lines:
                text = line.strip()
                if not text:
                    continue
                match = re.search(r"(\d{1,3})%", text)
                if match:
                    pct = int(match.group(1))
                    if pct != last_pct:
                        last_pct = pct
                        on_progress(float(pct), text[:90])
                elif "error" in text.lower() or "wrong" in text.lower() or "cannot" in text.lower():
                    on_log(text)
        code = proc.wait()
        if code not in (0, 1):
            raise RuntimeError(f"7-Zip 解压失败（退出码 {code}）")
    finally:
        if proc.poll() is None:
            proc.terminate()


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
    """把 src 目录内容合并到 dst，返回被覆盖的文件列表。"""
    overwritten: list[Path] = []
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        target = dst / item.name
        if item.is_dir():
            overwritten.extend(merge_tree(item, target, on_file=on_file))
        else:
            if target.exists():
                backup = target.with_name(target.name + ".spt_deploy_bak")
                if not backup.exists():
                    shutil.copy2(target, backup)
                overwritten.append(target)
            shutil.copy2(item, target)
            if on_file:
                on_file(target)
    return overwritten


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
