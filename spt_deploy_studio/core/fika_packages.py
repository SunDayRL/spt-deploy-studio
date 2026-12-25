"""Fika 三分包（plug / server / headless）识别、版本对应校验与定向安装。

依据社区与官方教程（Fika-Plugin / Fika-Server / Fika-Headless 各为独立 zip）：
- plug    : 含 BepInEx\\plugins\\...\\Fika.Core.dll → 装到游戏根 BepInEx（客户端与无头端共用）
- server  : 含 user\\mods\\fika-server\\package.json 或 SPT\\user\\mods\\... → 装到服务端 user/mods
- headless: 含 Fika.Headless.dll（BepInEx）与可选 FikaHeadlessManager.exe → 只装到无头副本

plug 与 server 必须版本对应，否则联机无法建立或进游戏即掉线。
"""

from __future__ import annotations

import io
import json
import re
import shutil
import tempfile
import zipfile
from collections.abc import Callable
from dataclasses import dataclass

from spt_deploy_studio.core.archive import extract_archive, merge_tree
from spt_deploy_studio.core.config_patch import backup_file
from spt_deploy_studio.core.version_detect import _pe_version

LogFn = Callable[[str, str], None]
ProgressFn = Callable[[float, str], None]
CancelFn = Callable[[], bool] | None

KIND_LABELS = {
    "plug": "Fika Plugin（客户端插件）",
    "server": "Fika Server（服务端 Mod）",
    "headless": "Fika Headless（无头插件）",
    "combined": "Fika 合并包（plug + server）",
    "installer": "Fika-Installer.exe",
    "unknown": "未识别",
}

# 版本串：优先取 X.Y.Z（不要抓 SPT 5.0.0 或 EFT 1.3.5.1）
_VER_RE = re.compile(r"(?<!\d)(\d+\.\d+\.\d+(?:\.\d+)?)(?!\d)")
_SPT_TAG_RE = re.compile(r"(?:spt|SPTushonka)[-_ ]?(\d+\.\d+\.\d+)", re.I)
_FIKA_VER_RE = re.compile(r"(?:Fika[._\- ]?(?:Release|Server|Plugin|Headless)?[._\- ]?)(\d+\.\d+\.\d+)", re.I)


@dataclass
class FikaPackageInfo:
    path: str
    kind: str = "unknown"
    version: str = ""
    has_bepinex: bool = False
    has_user_mods: bool = False
    has_headless_dll: bool = False
    has_manager_exe: bool = False
    package_name: str = ""
    note: str = ""

    @property
    def label(self) -> str:
        return KIND_LABELS.get(self.kind, self.kind)


def _read_zip_json(zf: zipfile.ZipFile, suffix: str) -> dict | None:
    for info in zf.infolist():
        if info.is_dir():
            continue
        name = info.filename.replace("\\", "/").lower()
        if name.endswith(suffix.lower()):
            try:
                data = json.loads(zf.read(info).decode("utf-8-sig"))
                if isinstance(data, dict):
                    return data
            except (ValueError, OSError, UnicodeError):
                continue
    return None


def _pe_version_from_bytes(data: bytes) -> str:
    """从内存中的 DLL 字节读取版本：借助临时文件复用 _pe_version。"""
    import os
    from pathlib import Path

    with tempfile.NamedTemporaryFile(suffix=".dll", delete=False) as tmp:
        tmp.write(data)
        path = tmp.name
    try:
        return _pe_version(Path(path)) or ""
    finally:
        os.unlink(path)


def _version_from_filename(name: str) -> str:
    stem = re.sub(r"\.(zip|7z|rar)$", "", name, flags=re.I)
    # 去掉 SPT 版本标记，避免把 5.0.0 当成 Fika 版本
    cleaned = _SPT_TAG_RE.sub(" ", stem)
    # 去掉客户端 build 号（如 48982 / 48558）
    cleaned = re.sub(r"(?<!\d)\d{5}(?!\d)", " ", cleaned)
    match = _FIKA_VER_RE.search(cleaned)
    if match:
        return match.group(1)
    versions = _VER_RE.findall(cleaned)
    return versions[0] if versions else ""


def _norm_ver(text: str) -> str:
    """统一版本串：3.0.0.0 与 3.0.0 视为同一版本。"""
    m = _VER_RE.search(text or "")
    if not m:
        return ""
    parts = m.group(1).split(".")
    while len(parts) > 3 and parts[-1] == "0":
        parts.pop()
    return ".".join(parts)


def inspect_fika_archive(archive) -> FikaPackageInfo:
    """只读检查 zip 内容以识别包类型、版本与安装归属。"""
    from pathlib import Path

    path = Path(archive)
    info = FikaPackageInfo(path=str(path))
    if not path.is_file():
        info.note = "文件不存在"
        return info
    if path.suffix.lower() == ".exe":
        info.kind = "installer"
        info.version = _version_from_filename(path.name)
        return info

    if path.suffix.lower() != ".zip":
        info.note = "仅支持 zip 预检；安装时可用 7-Zip 解压"
        info.version = _version_from_filename(path.name)
        return info

    try:
        with zipfile.ZipFile(path) as zf:
            names = [i.filename.replace("\\", "/").lower() for i in zf.infolist() if not i.is_dir()]
            info.has_bepinex = any("bepinex/plugins/" in n for n in names)
            info.has_user_mods = any("user/mods/" in n for n in names)
            info.has_headless_dll = any(n.endswith("fika.headless.dll") for n in names)
            info.has_manager_exe = any(n.endswith("fikaheadlessmanager.exe") for n in names)

            has_plug_core = any(n.endswith("fika.core.dll") for n in names)
            has_server_mod = any("user/mods/fika-server/package.json" in n for n in names)
            has_any_server_mod = info.has_user_mods and any(n.endswith("package.json") for n in names)

            if info.has_headless_dll:
                info.kind = "headless"
            elif has_plug_core and (has_server_mod or has_any_server_mod):
                info.kind = "combined"
            elif has_plug_core or (info.has_bepinex and not info.has_user_mods):
                info.kind = "plug"
            elif has_server_mod or has_any_server_mod or info.has_user_mods:
                info.kind = "server"
            else:
                info.kind = "unknown"

            # 版本优先级：package.json > Fika.Core.dll PE 版本 > 文件名
            pkg = _read_zip_json(zf, "user/mods/fika-server/package.json")
            if pkg is None:
                for candidate in zf.namelist():
                    n = candidate.replace("\\", "/").lower()
                    if n.endswith("package.json") and "user/mods/" in n:
                        pkg = _read_zip_json(zf, n)
                        break
            if pkg:
                info.package_name = str(pkg.get("name") or pkg.get("guid") or "")
                ver = pkg.get("version")
                if isinstance(ver, str) and _VER_RE.search(ver):
                    info.version = _VER_RE.search(ver).group(1)

            if not info.version:
                for candidate in zf.namelist():
                    if candidate.replace("\\", "/").lower().endswith("fika.core.dll"):
                        try:
                            ver = _pe_version_from_bytes(zf.read(candidate))
                        except (OSError, zipfile.BadZipFile):
                            ver = ""
                        if ver and _VER_RE.search(ver):
                            info.version = _VER_RE.search(ver).group(1)
                            break

            if not info.version:
                info.version = _version_from_filename(path.name)
    except (zipfile.BadZipFile, OSError) as exc:
        info.note = f"读取失败：{exc}"
    return info


def check_pair_compatibility(plug, server) -> tuple[bool, str]:
    """校验 plug 与 server 是否版本对应。返回 (是否确认匹配, 说明)。"""
    p = inspect_fika_archive(plug) if plug else None
    s = inspect_fika_archive(server) if server else None
    if p is None or s is None:
        return False, "请选择 Fika Plugin 与 Fika Server 两个压缩包"
    if p.kind == "installer" or s.kind == "installer":
        return False, "使用官方 Fika-Installer 时无法预检版本，请确认 Plugin 与 Server 为同一发行版"
    if p.kind not in ("plug", "combined"):
        return False, f"Fika Plugin 字段识别为 {p.label}，请确认选错文件"
    if s.kind not in ("server", "combined"):
        return False, f"Fika Server 字段识别为 {s.label}，请确认选错文件"
    pv, sv = _norm_ver(p.version), _norm_ver(s.version)
    if not pv or not sv:
        if pv and pv == sv:
            return True, f"版本对应：{pv}"
        return False, (
            f"版本识别不完全（Plugin: {p.version or '未知'}，Server: {s.version or '未知'}）；"
            "请确认二者来自同一 Fika 发行版，否则联机会失败"
        )
    if pv == sv:
        return True, f"版本对应：{sv}"
    return False, f"版本不一致：Plugin {pv} ≠ Server {sv}，必须更换为同一版本"


def _staging_base(staging: Path) -> Path:
    candidates = [staging] + [p for p in staging.iterdir() if p.is_dir()]
    return next(
        (
            p for p in candidates
            if (p / "BepInEx").is_dir()
            or (p / "SPT").is_dir()
            or (p / "user").is_dir()
            or (p / "SPT_Runtime" / "user").is_dir()
        ),
        staging,
    )


def install_fika_component(
    archive,
    root: Path,
    log: LogFn,
    *,
    component: str = "auto",
    on_progress: ProgressFn | None = None,
    cancel_check: CancelFn = None,
) -> list[Path]:
    """定向安装单个 Fika 组件。

    component:
      plug     → 只合并 BepInEx（客户端插件）
      server   → 只合并 user / SPT（服务端 Mod）
      headless → 只合并 BepInEx 与根目录 FikaHeadlessManager.exe
      auto     → 根据包内容自动决定（兼容旧合并包）
    """
    from pathlib import Path

    pack = Path(archive)
    if not pack.is_file():
        raise FileNotFoundError(f"找不到 Fika 文件：{pack}")

    if pack.suffix.lower() == ".exe":
        target = root / pack.name
        backup_file(target)
        shutil.copy2(pack, target)
        log(f"已复制 Fika 工具：{pack.name} → {root}", "ok")
        return [target]

    changed: list[Path] = []
    with tempfile.TemporaryDirectory(prefix="spt_fika_") as tmp:
        staging = Path(tmp)
        extract_archive(
            pack,
            staging,
            on_progress=on_progress or (lambda _p, _s: None),
            on_log=lambda msg: log(msg, "warn"),
            cancel_check=cancel_check,
        )
        base = _staging_base(staging)
        info = inspect_fika_archive(pack)
        kind = component if component != "auto" else info.kind

        if kind == "manager":
            for exe in base.rglob("*.exe"):
                if "headlessmanager" in exe.name.lower():
                    target = root / exe.name
                    backup_file(target)
                    shutil.copy2(exe, target)
                    changed.append(target)
                    log(f"已安装 Fika 工具：{exe.name} → {root}", "ok")
            return changed

        if kind in ("plug", "headless", "combined", "unknown"):
            src = base / "BepInEx"
            if src.is_dir():
                changed.extend(merge_tree(src, root / "BepInEx"))
                log(f"已安装 {info.label} 的 BepInEx → {root / 'BepInEx'}", "ok")
        if kind in ("server", "combined", "unknown"):
            for folder_name in ("user", "SPT"):
                src = base / folder_name
                if src.is_dir():
                    changed.extend(merge_tree(src, root / folder_name))
                    log(f"已安装 {info.label} 的 {folder_name} → {root / folder_name}", "ok")
            # 官方 Fika Server 3.0.0 使用 SPT_Runtime/user/mods/fika-server
            runtime_user = base / "SPT_Runtime" / "user"
            if runtime_user.is_dir():
                changed.extend(merge_tree(runtime_user, root / "SPT_Runtime" / "user"))
                log(f"已安装 {info.label} 的 SPT_Runtime\\user → {root / 'SPT_Runtime' / 'user'}", "ok")
        for exe in base.glob("*.exe"):
            target = root / exe.name
            backup_file(target)
            shutil.copy2(exe, target)
            changed.append(target)
            log(f"已复制 Fika 工具：{exe.name} → {root}", "ok")

    return changed
