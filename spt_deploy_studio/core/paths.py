"""目标路径解析。"""

from __future__ import annotations

import os
import re
from pathlib import Path

_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def resolve_target_dir(base: Path, client_archive: Path | None) -> Path:
    """按客户端压缩包文件名建立版本子目录。

    例如 base=C:\\EFT，client_archive=1.3.5.1.48982.zip
    -> C:\\EFT\\1.3.5.1.48982
    """
    if client_archive is None:
        return base
    stem = _INVALID_CHARS.sub("_", client_archive.stem).strip(" .")
    return base / (stem or "SPT")


def is_network_path(path: Path | str | None) -> bool:
    """判断目标是否位于另一台电脑（UNC 路径或 Windows 映射的网络驱动器）。"""
    if path is None:
        return False
    text = str(path)
    if text.startswith(("\\\\", "//")):
        return True
    if os.name == "nt":
        try:
            import ctypes

            drive = os.path.splitdrive(text)[0]
            if drive and drive.endswith(":"):
                # GetDriveTypeW: 4 = DRIVE_REMOTE（映射的网络驱动器）
                return int(ctypes.windll.kernel32.GetDriveTypeW(drive + "\\")) == 4
        except Exception:
            pass
    return False
