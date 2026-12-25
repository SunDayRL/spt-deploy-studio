"""SPT / SPTushonka 官方发布元数据与下载（动态解析，不硬编码版本链接）。

数据源来自 SP-Tushonka 官方 SPT Installer 源码（github.com/SP-Tushonka/installer）：

- 发布清单 ``release.json``：列出所有 SPT 版本、对应 EFT build、运行时目录名、官方镜像。
- 补丁清单 ``mirrors.json``：官方 EFT 客户端降级补丁（本模块仅提供补丁信息读取，不下载）。
- 官方主机：patcher.sp-tushonka.com / mirror.sp-tushonka.com / si.sp-tushonka.com

清单里的 Hash 是 Base64 编码的 MD5，新的清单条目可能带 Sha256（十六进制）。
下载完成后按清单校验哈希，并检查 7z 文件头。
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

OFFICIAL_HOSTS = (
    "https://patcher.sp-tushonka.com",
    "https://mirror.sp-tushonka.com",
    "https://si.sp-tushonka.com",
)
OFFICIAL_BASE = OFFICIAL_HOSTS[0]
RELEASE_MANIFEST_NAME = "release.json"
PATCH_MANIFEST_NAME = "mirrors.json"

EFT_OFFICIAL_PAGE = "https://www.escapefromtarkov.com/"
SPT_INSTALLER_PAGE = "https://sp-mod.com/installer"
SPT_INSTALLER_URL = "https://patcher.sp-tushonka.com/SPTInstaller.exe"

MANIFEST_TTL_SECONDS = 30 * 30
_RELEASE_CACHE: tuple[float, list[SptRelease], str] | None = None

ProgressFn = Callable[[float, str], None]
CancelFn = Callable[[], bool] | None


@dataclass
class OfficialMirror:
    name: str
    url: str
    sha256: str = ""
    md5_b64: str = ""

    @property
    def algorithm(self) -> str:
        if self.sha256:
            return "SHA-256"
        if self.md5_b64:
            return "MD5"
        return ""


@dataclass
class SptRelease:
    spt_version: str
    client_build: str
    runtime_folder: str = ""
    legacy: bool = False
    linux_compatible: bool = False
    required_runtimes: list[dict] = field(default_factory=list)
    mirrors: list[OfficialMirror] = field(default_factory=list)

    @property
    def label(self) -> str:
        parts = [f"SPT {self.spt_version}", f"EFT build {self.client_build}"]
        if self.runtime_folder:
            parts.append(self.runtime_folder)
        if self.legacy:
            parts.append("Legacy（旧版）")
        return " · ".join(parts)

    @property
    def archive_name(self) -> str:
        if self.mirrors:
            name = urllib.parse.unquote(urllib.parse.urlparse(self.mirrors[0].url).path.rsplit("/", 1)[-1])
            if name:
                return name
        return f"SPT-{self.spt_version}-{self.client_build}.7z"


def _proxy_opener() -> urllib.request.OpenerDirector:
    proxies: dict[str, str] = {}
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        val = os.environ.get(key)
        if val:
            scheme = "https" if "https" in key.lower() else "http"
            proxies[scheme] = val
    return urllib.request.build_opener(urllib.request.ProxyHandler(proxies)) if proxies else urllib.request.build_opener()


def _get_text(url: str, *, timeout: float = 20.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "SPTDeployStudio/1.0", "Accept": "application/json"})
    with _proxy_opener().open(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8-sig")


def _parse_release(item: dict, host: str) -> SptRelease | None:
    if not isinstance(item, dict):
        return None
    raw_version = str(item.get("SPTVersion") or "").strip()
    build = str(item.get("ClientVersion") or "").strip()
    mirrors_raw = item.get("Mirrors") or []
    if not raw_version or not build or not isinstance(mirrors_raw, list):
        return None
    mirrors: list[OfficialMirror] = []
    for m in mirrors_raw:
        if not isinstance(m, dict):
            continue
        url = str(m.get("DownloadUrl") or "").strip()
        if not url.startswith(("https://", "http://")):
            continue
        mirrors.append(
            OfficialMirror(
                name=str(m.get("Name") or "Mirror"),
                url=url,
                sha256=str(m.get("Sha256") or "").strip(),
                md5_b64=str(m.get("Hash") or "").strip(),
            )
        )
    if not mirrors:
        return None
    full_version = raw_version
    m = re.search(r"SPT-([\d.]+)-\d+-", mirrors[0].url)
    if m:
        full_version = m.group(1)
    runtimes = item.get("RequiredRuntimes") or []
    return SptRelease(
        spt_version=full_version,
        client_build=build,
        runtime_folder=str(item.get("RuntimeFolderName") or "").strip(),
        legacy=bool(item.get("Legacy")),
        linux_compatible=bool(item.get("LinuxCompatible")),
        required_runtimes=[r for r in runtimes if isinstance(r, dict)],
        mirrors=mirrors,
    )


def fetch_spt_releases(*, force_refresh: bool = False, timeout: float = 20.0) -> tuple[list[SptRelease], str, str]:
    """读取官方 release.json，返回 (发布列表, 实际命中的官方主机, 错误)。

    依次尝试官方三个主机；30 分钟内复用内存缓存。不会回退到任何网盘或第三方源。
    """
    global _RELEASE_CACHE
    now = time.monotonic()
    if not force_refresh and _RELEASE_CACHE is not None and now - _RELEASE_CACHE[0] < MANIFEST_TTL_SECONDS:
        return _RELEASE_CACHE[1], _RELEASE_CACHE[2], ""

    errors: list[str] = []
    for host in OFFICIAL_HOSTS:
        url = f"{host}/{RELEASE_MANIFEST_NAME}"
        try:
            data = json.loads(_get_text(url, timeout=timeout))
            items = data.get("Releases") if isinstance(data, dict) else None
            if not isinstance(items, list):
                raise ValueError("release.json 缺少 Releases 列表")
            releases = [r for r in (_parse_release(item, host) for item in items) if r]
            if not releases:
                raise ValueError("release.json 没有可用的 SPT 发布项")
            _RELEASE_CACHE = (now, releases, host)
            return releases, host, ""
        except (urllib.error.URLError, OSError, ValueError, json.JSONDecodeError) as exc:
            errors.append(f"{host}: {exc}")
    return [], "", "官方 SPT 发布清单获取失败：" + "；".join(errors)


def match_release_index(releases: list[SptRelease], build: str = "", spt: str = "") -> int:
    """按识别到的 EFT build / SPT 版本选出建议的发布项索引；没有匹配时回退到 0（由用户手动选择）。"""
    if build:
        for i, r in enumerate(releases):
            if r.client_build == build:
                return i
    if spt:
        for i, r in enumerate(releases):
            if r.spt_version == spt or r.spt_version.startswith(spt + ".") or spt.startswith(r.spt_version + "."):
                return i
    return 0


# ---------------------------------------------------------------- 哈希与下载


def _file_hash(path: Path, algorithm: str) -> str:
    h = hashlib.sha256() if algorithm == "sha256" else hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_file_hash(path: Path, mirror: OfficialMirror) -> bool:
    """按官方清单校验：优先 SHA-256，其次 Base64 MD5。清单两者都没有时返回 True。"""
    if mirror.sha256:
        return _file_hash(path, "sha256").lower() == mirror.sha256.strip().lower()
    if mirror.md5_b64:
        try:
            expected = base64.b64decode(mirror.md5_b64.strip()).hex()
        except (ValueError, TypeError):
            return False
        return _file_hash(path, "md5").lower() == expected.lower()
    return True


def _looks_like_7z(path: Path) -> bool:
    try:
        with path.open("rb") as f:
            return f.read(6) == b"7z\xbc\xaf'\x1c"
    except OSError:
        return False


def _download_stream(
    url: str,
    dest: Path,
    *,
    on_progress: ProgressFn | None = None,
    cancel_check: CancelFn = None,
) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "SPTDeployStudio/1.0"})
    try:
        with _proxy_opener().open(req, timeout=60) as resp, part.open("wb") as out:
            total = int(resp.headers.get("Content-Length") or 0)
            done = 0
            while True:
                if cancel_check and cancel_check():
                    raise InterruptedError("用户取消了下载")
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if on_progress:
                    pct = min(99.0, done / total * 100) if total else 0.0
                    on_progress(pct, f"下载 {dest.name} · {done / 1024 / 1024:.1f} MB" + (f" / {total / 1024 / 1024:.0f} MB" if total else ""))
    except Exception:
        part.unlink(missing_ok=True)
        raise
    return part


def download_spt_release(
    release: SptRelease,
    mirror: OfficialMirror,
    dest_dir: Path,
    *,
    on_progress: ProgressFn | None = None,
    cancel_check: CancelFn = None,
) -> Path:
    """从官方清单里选中的镜像下载 SPT 发布包，校验清单哈希与 7z 文件头。

    不会尝试任何非官方镜像。
    """
    dest_dir = Path(dest_dir)
    dest = dest_dir / release.archive_name
    if dest.is_file() and verify_file_hash(dest, mirror) and _looks_like_7z(dest):
        if on_progress:
            on_progress(100.0, f"已缓存并通过校验：{dest.name}")
        return dest

    if on_progress:
        on_progress(0.0, f"连接 {mirror.name}：{mirror.url}")
    part = _download_stream(mirror.url, dest, on_progress=on_progress, cancel_check=cancel_check)
    if not _looks_like_7z(part):
        part.unlink(missing_ok=True)
        raise ValueError(f"下载内容不是 7z 归档：{mirror.url}（可能被网关拦截或链接失效）")
    if not verify_file_hash(part, mirror):
        part.unlink(missing_ok=True)
        algo = mirror.algorithm or "未知算法"
        raise ValueError(f"哈希校验失败（{algo}），已删除下载文件；可切换另一个官方镜像重试：{dest.name}")
    if on_progress:
        on_progress(100.0, f"已校验（{mirror.algorithm or '文件头'}）：{dest.name}")
    part.replace(dest)
    return dest


def download_official_installer(
    dest_dir: Path,
    *,
    on_progress: ProgressFn | None = None,
    cancel_check: CancelFn = None,
) -> Path:
    """下载 SP-Tushonka 官方 SPT Installer（sp-mod.com/installer 页面提供的链接）。"""
    dest = Path(dest_dir) / "SPTInstaller.exe"
    if dest.is_file() and dest.stat().st_size > 1024:
        with dest.open("rb") as f:
            if f.read(2) == b"MZ":
                if on_progress:
                    on_progress(100.0, f"已缓存：{dest.name}")
                return dest
    errors: list[str] = []
    for host in OFFICIAL_HOSTS:
        url = f"{host}/SPTInstaller.exe"
        try:
            part = _download_stream(url, dest, on_progress=on_progress, cancel_check=cancel_check)
            with part.open("rb") as f:
                magic = f.read(2)
            if magic != b"MZ":
                part.unlink(missing_ok=True)
                raise ValueError(f"下载内容不是有效的 Windows 可执行文件：{url}")
            part.replace(dest)
            return dest
        except (urllib.error.URLError, OSError, ValueError) as exc:
            errors.append(f"{host}: {exc}")
    raise ValueError("官方 SPT Installer 下载失败：" + "；".join(errors))
