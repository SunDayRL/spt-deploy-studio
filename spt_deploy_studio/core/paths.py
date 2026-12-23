"""目标路径解析。"""

from __future__ import annotations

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
