"""游戏客户端 / SPT 服务端压缩包的获取来源。

官方不提供稳定的直链 API（EFT 客户端与 SPT 整合包发布在 sp-mod.com / hub.sp-tarkov.com /
社区附件），因此这里采用：
1. 内置官方下载页链接（按当前识别版本选择）；
2. 可选直链清单（用户自己维护 JSON），有直链时直接下载并校验 SHA256；
3. 始终保留本地文件选择。

用户直链清单路径： %LOCALAPPDATA%\\SPT Deploy Studio\\game_sources.json
格式示例：
{
  "48982": {
    "client": "https://example.com/1.3.5.1.48982.zip",
    "server": "https://example.com/SPT-5.0.0-48982.zip",
    "client_sha256": "...",
    "server_sha256": "..."
  }
}
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

SPT_INSTALLER_URL = "https://sp-mod.com/installer"
SPT_FILES_URL = "https://hub.sp-tarkov.com/files/"
ODDBA_48982_URL = "https://sns.oddba.cn/article/FzQApPqjRDp"

ProgressFn = Callable[[float, str], None]


def sources_file() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "SPT Deploy Studio" / "game_sources.json"


def load_direct_sources() -> dict:
    path = sources_file()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def default_page(kind: str, build: str = "") -> str:
    if kind == "client":
        return ODDBA_48982_URL if build == "48982" else SPT_FILES_URL
    return SPT_INSTALLER_URL


def resolve_source(kind: str, build: str = "") -> tuple[str, str, bool]:
    """返回 (url, sha256, is_direct)。无直链时返回官方下载页。"""
    sources = load_direct_sources()
    entry = sources.get(build, {}) if build else {}
    if not isinstance(entry, dict):
        entry = {}
    url = str(entry.get(kind) or "").strip()
    sha = str(entry.get(f"{kind}_sha256") or "").strip()
    if url.startswith(("http://", "https://")):
        return url, sha, True
    return default_page(kind, build), "", False


def _proxy_opener() -> urllib.request.OpenerDirector:
    proxies: dict[str, str] = {}
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        val = os.environ.get(key)
        if val:
            scheme = "http" if "https" not in key.lower() else "https"
            proxies[scheme] = val
    if "https" not in proxies:
        try:
            proc = subprocess.run(
                ["git", "config", "--global", "http.proxy"],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                proxies["http"] = proxies["https"] = proc.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return urllib.request.build_opener(urllib.request.ProxyHandler(proxies)) if proxies else urllib.request.build_opener()


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def download_direct(
    url: str,
    dest: Path,
    *,
    sha256: str = "",
    on_progress: ProgressFn | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> Path:
    """从直链下载任意压缩包，可选 SHA256 校验。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.is_file() and sha256 and _sha256(dest).lower() == sha256.lower():
        if on_progress:
            on_progress(100, f"已缓存：{dest.name}")
        return dest
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "SPTDeployStudio"})
    try:
        with _proxy_opener().open(req, timeout=60) as resp, tmp.open("wb") as out:
            total = int(resp.headers.get("Content-Length") or 0)
            done = 0
            while True:
                if cancel_check and cancel_check():
                    raise InterruptedError("用户取消了下载")
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if on_progress:
                    pct = min(99.0, done / total * 100) if total else 0.0
                    on_progress(pct, f"下载 {dest.name} · {done / 1024 / 1024:.1f} MB")
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    if sha256 and _sha256(tmp).lower() != sha256.lower():
        tmp.unlink(missing_ok=True)
        raise ValueError(f"SHA256 校验失败：{dest.name}")
    tmp.replace(dest)
    if on_progress:
        on_progress(100, f"已校验：{dest.name}")
    return dest
