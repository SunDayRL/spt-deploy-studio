"""识别 EFT 客户端、SPT 服务端与 Fika 版本（文件名 + PE 版本资源 + 配置文件）。"""

from __future__ import annotations

import ctypes
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from spt_deploy_studio.constants import CLIENT_EXE, FIKA_CORE_DLL, SERVER_EXE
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


def detect_from_deployment(root: Path | None) -> VersionInfo:
    """从已部署目录中的 exe/dll 版本资源和 SPT 配置识别版本。"""
    info = VersionInfo()
    if not root or not root.is_dir():
        return info

    client = find_in_tree(root, CLIENT_EXE, max_depth=3)
    if client:
        ver = _pe_version(client[0])
        if ver:
            info.game = ver
            m = _EFT_RE.search(ver)
            if m:
                info.game = m.group(1) + (f".{m.group(2)}" if m.group(2) else "")
                info.build = m.group(2) or info.build

    server = find_in_tree(root, SERVER_EXE, max_depth=4)
    if server:
        ver = _pe_version(server[0])
        if ver:
            info.spt = _clean_spt_version(ver)
    if not info.spt:
        for cfg in find_in_tree(root, "core.json", max_depth=6) + find_in_tree(root, "server.json", max_depth=6):
            try:
                data = json.loads(strip_jsonc_comments(cfg.read_text(encoding="utf-8-sig", errors="ignore")))
                if isinstance(data, dict):
                    for key in ("sptVersion", "spt_version", "version", "Version"):
                        val = data.get(key)
                        if isinstance(val, str) and re.match(r"^\d+\.\d+\.\d+", val):
                            info.spt = _clean_spt_version(val)
                            break
                if info.spt:
                    break
            except (ValueError, OSError):
                continue

    fika_dll = find_in_tree(root, FIKA_CORE_DLL, max_depth=5)
    if fika_dll:
        ver = _pe_version(fika_dll[0])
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
