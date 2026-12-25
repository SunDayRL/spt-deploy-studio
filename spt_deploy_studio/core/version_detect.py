"""识别 EFT 客户端、SPT 服务端与 Fika 版本（文件名 + PE 版本资源 + 配置文件）。"""

from __future__ import annotations

import ctypes
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from spt_deploy_studio.constants import CLIENT_EXE, FIKA_CORE_DLL, SERVER_EXE, SERVER_RUNTIME_DIR
from spt_deploy_studio.core.archive import find_in_tree
from spt_deploy_studio.core.config_patch import strip_jsonc_comments

_EFT_RE = re.compile(r"(?<!\d)(\d+\.\d+\.\d+\.\d+)(?:\.(\d{4,6}))?(?!\d)")
_SPT_RE = re.compile(
    r"(?:SPT|BLEEDINGEDGE|BLEEDINGEDGEMODS)[^\d]*(\d+\.\d{1,2}\.\d{1,2})(?!\d)(?:[^\d]*(\d{4,6}))?",
    re.I,
)
_BUILD_RE = re.compile(r"(?<!\d)(\d{5})(?!\d)")
_FIKA_RE = re.compile(r"Fika[^\d]*(\d+\.\d+\.\d+)", re.I)
_VER_IN_TEXT = re.compile(r"\d+\.\d+\.\d+(?:\.\d+\.\d+)?")
_JSON_VER = re.compile(r'"(?:sptVersion|spt_version|version|Version)"\s*:\s*"(\d+\.\d+\.\d+(?:\.\d+)?)"')


@dataclass
class VersionInfo:
    game: str = ""
    spt: str = ""
    fika: str = ""
    build: str = ""
    source: str = ""

    def has_any(self) -> bool:
        return bool(self.game or self.spt or self.fika)


def _pe_version(path: Path) -> str | None:
    """读取 Windows PE 文件版本资源（ProductVersion / FileVersion）。"""
    if os.name != "nt" or not hasattr(ctypes, "windll") or not path.is_file():
        return None
    try:
        version = ctypes.windll.version
        size = version.GetFileVersionInfoSizeW(str(path), None)
        if not size:
            return None
        buf = ctypes.create_string_buffer(size)
        if not version.GetFileVersionInfoW(str(path), 0, size, buf):
            return None
        trans_ptr = ctypes.c_void_p()
        trans_len = ctypes.c_uint()
        if not version.VerQueryValueW(
            buf, r"\VarFileInfo\Translation", ctypes.byref(trans_ptr), ctypes.byref(trans_len)
        ) or trans_len.value < 4:
            return None
        shorts = ctypes.cast(trans_ptr, ctypes.POINTER(ctypes.c_ushort))
        lang, codepage = shorts[0], shorts[1]
        for key in ("ProductVersion", "FileVersion"):
            sub = f"\\StringFileInfo\\{lang:04x}{codepage:04x}\\{key}"
            val_ptr = ctypes.c_void_p()
            val_len = ctypes.c_uint()
            if version.VerQueryValueW(buf, sub, ctypes.byref(val_ptr), ctypes.byref(val_len)) and val_len.value:
                text = ctypes.wstring_at(val_ptr.value).strip()
                if text:
                    return text
    except Exception:
        return None
    return None


def _clean_spt_version(text: str) -> str:
    m = _VER_IN_TEXT.search(text)
    if not m:
        return ""
    parts = m.group(0).split(".")
    return ".".join(parts[:3])


def detect_from_filename(path: Path | None, *, kind: str = "auto") -> VersionInfo:
    """从压缩包文件名推断版本；kind 限定只解析对应类型的字段。"""
    info = VersionInfo()
    if not path:
        return info
    stem = path.stem
    if kind in ("auto", "client"):
        m = _EFT_RE.search(stem)
        if m:
            info.game = m.group(1) + (f".{m.group(2)}" if m.group(2) else "")
            info.build = m.group(2) or ""
            info.source = "客户端文件名"
    if kind in ("auto", "server"):
        spt = _SPT_RE.search(stem)
        if spt:
            info.spt = spt.group(1)
            info.build = info.build or spt.group(2) or ""
            info.source = info.source or "服务端文件名"
    if kind in ("auto", "fika"):
        fika = _FIKA_RE.search(stem)
        if fika:
            info.fika = fika.group(1)
        if kind == "fika":
            spt = _SPT_RE.search(stem)
            if spt:
                info.spt = spt.group(1)
    if kind in ("auto", "client", "server") and not info.build:
        builds = _BUILD_RE.findall(stem)
        if builds:
            info.build = builds[-1]
    return info


def _candidate_install_roots(root: Path) -> list[Path]:
    """返回版本根目录候选：当前目录；若当前目录是只含一个版本子目录的基础目录也兼容。

    只检查根目录和它的直接子目录，绝不再向下递归整棵游戏目录。
    """
    roots = [root]
    if (root / CLIENT_EXE).is_file():
        return roots
    try:
        children = [
            p
            for p in root.iterdir()
            if p.is_dir()
            and not p.name.lower().endswith("-headless")
            and (p / CLIENT_EXE).is_file()
        ]
    except OSError:
        children = []
    if len(children) == 1:
        roots.insert(0, children[0])
    return roots


def _spt_version_from_config(cfg: Path) -> str:
    try:
        data = json.loads(strip_jsonc_comments(cfg.read_text(encoding="utf-8-sig", errors="ignore")))
    except (ValueError, OSError):
        return ""
    if not isinstance(data, dict):
        return ""
    for key in ("sptVersion", "spt_version", "version", "Version"):
        val = data.get(key)
        if isinstance(val, str) and re.match(r"^\d+\.\d+\.\d+", val):
            return _clean_spt_version(val)
    return ""


def detect_from_deployment(root: Path | None) -> VersionInfo:
    """从已部署目录中的 exe/dll 版本资源和 SPT 配置识别版本。

    性能约束：界面线程在每次输入路径/勾选选项时都会调用本函数，因此不得对整棵游戏目录
    做多轮递归。优先检查已知位置；配置兜底只扫描 SPT_Data，Fika 兜底只扫描 BepInEx\\plugins。
    """
    info = VersionInfo()
    if not root or not root.is_dir():
        return info

    bases = _candidate_install_roots(root)

    client = next((p for base in bases if (p := base / CLIENT_EXE).is_file()), None)
    if client is None:
        found = find_in_tree(root, CLIENT_EXE, max_depth=1)
        client = found[0] if found else None
    if client:
        ver = _pe_version(client)
        if ver:
            info.game = ver
            m = _EFT_RE.search(ver)
            if m:
                info.game = m.group(1) + (f".{m.group(2)}" if m.group(2) else "")
                info.build = m.group(2) or info.build

    server: Path | None = None
    for base in bases:
        for candidate in (base / SERVER_RUNTIME_DIR / SERVER_EXE, base / SERVER_EXE):
            if candidate.is_file():
                server = candidate
                break
        if server is not None:
            break
    if server is None:
        found = find_in_tree(root, SERVER_EXE, max_depth=2)
        server = found[0] if found else None
    if server:
        ver = _pe_version(server)
        if ver:
            info.spt = _clean_spt_version(ver)

    if not info.spt:
        config_bases = list(bases)
        if server is not None:
            server_base = server.parent.parent
            if server_base not in config_bases:
                config_bases.append(server_base)
        known_rel_paths = (
            "SPT_Data/Server/database/core.json",
            "SPT_Data/Server/configs/core.json",
            "SPT_Data/Server/database/server.json",
            "SPT_Data/Server/configs/server.json",
        )
        for base in config_bases:
            for data_root in (base / SERVER_RUNTIME_DIR, base):
                for rel in known_rel_paths:
                    cfg = data_root / rel
                    if cfg.is_file():
                        info.spt = _spt_version_from_config(cfg)
                        if info.spt:
                            break
                if info.spt:
                    break
            if info.spt:
                break
        if not info.spt:
            # 非标准布局的兜底：只搜索 SPT_Data 小目录，绝不扫整个游戏根
            data_roots: list[Path] = []
            for base in config_bases:
                for data_root in (base / SERVER_RUNTIME_DIR / "SPT_Data", base / "SPT_Data"):
                    if data_root.is_dir() and data_root not in data_roots:
                        data_roots.append(data_root)
            for data_root in data_roots:
                for name in ("core.json", "server.json"):
                    for cfg in find_in_tree(data_root, name, max_depth=3):
                        info.spt = _spt_version_from_config(cfg)
                        if info.spt:
                            break
                    if info.spt:
                        break
                if info.spt:
                    break

    fika_dll: Path | None = None
    for base in bases:
        plugins_dir = base / "BepInEx" / "plugins"
        if not plugins_dir.is_dir():
            continue
        for candidate in (
            plugins_dir / "Fika" / FIKA_CORE_DLL,
            plugins_dir / "fika" / FIKA_CORE_DLL,
            plugins_dir / FIKA_CORE_DLL,
        ):
            if candidate.is_file():
                fika_dll = candidate
                break
        if fika_dll is not None:
            break
    if fika_dll is None:
        # 插件目录通常只有几十到几百个文件，有限深度搜索足够且远远快于遍历游戏根
        for base in bases:
            plugins_dir = base / "BepInEx" / "plugins"
            if plugins_dir.is_dir():
                found = find_in_tree(plugins_dir, FIKA_CORE_DLL, max_depth=3)
                if found:
                    fika_dll = found[0]
                    break
    if fika_dll:
        ver = _pe_version(fika_dll)
        if ver:
            info.fika = _clean_spt_version(ver)

    if info.has_any():
        info.source = "已部署文件"
    return info


def merge_versions(*infos: VersionInfo) -> VersionInfo:
    """按优先级合并版本信息：越靠后优先级越高。"""
    merged = VersionInfo()
    for info in infos:
        if info.game:
            merged.game = info.game
        if info.spt:
            merged.spt = info.spt
        if info.fika:
            merged.fika = info.fika
        if info.build:
            merged.build = info.build
        if info.source:
            merged.source = info.source
    return merged
