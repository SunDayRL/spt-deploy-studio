"""Project Fika 官方 Release 目录、版本匹配与下载校验。

数据源仅限 https://github.com/project-fika 官方组织：
- Fika-Plugin           : 客户端 BepInEx 插件（Fika.Core.dll）
- Fika-Server-CSharp    : 服务端 Mod（fika-server）
- Fika-Headless         : 无头客户端插件（Fika.Headless.dll）
- Fika-Headless-Manager : 无头启动器（FikaHeadlessManager.exe）

版本匹配不硬编码任何 build：解析官方 Release 说明中的
「Compatible with EFT x.y.z.build」「Updated to SPT a.b.c」「Requires Fika x.y.z」，
与用户已选择的客户端/服务端压缩包识别出的版本进行匹配；
识别不到版本时绝不自动下载，必须由用户明确选择版本分组。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from spt_deploy_studio.core.fika_packages import inspect_fika_archive

ProgressFn = Callable[[float, str], None]

GITHUB_API = "https://api.github.com"
RELEASE_REPOS = {
    "plugin": "project-fika/Fika-Plugin",
    "server": "project-fika/Fika-Server-CSharp",
    "headless": "project-fika/Fika-Headless",
    "manager": "project-fika/Fika-Headless-Manager",
}
RELEASE_LABELS = {
    "plugin": "Fika Plugin（客户端插件）",
    "server": "Fika Server（服务端 Mod）",
    "headless": "Fika Headless（无头插件）",
    "manager": "Fika Headless Manager（无头启动器）",
}
COMPONENT_ORDER = ("plugin", "server", "headless", "manager")
CATALOG_TTL_SECONDS = 30 * 60
_CATALOG_CACHE: tuple[float, list[ReleaseAsset], str] | None = None

_VER_RE = re.compile(r"(\d+\.\d+\.\d+(?:\.\d+)?)(?!\d)")
_EFT_RE = re.compile(r"EFT\s+(\d+\.\d+\.\d+(?:\.\d+)?)", re.I)
_SPT_RE = re.compile(r"SPT\s+(\d+\.\d+(?:\.x|\.\d+)?)", re.I)
_REQUIRES_FIKA_RE = re.compile(r"Requires?\s+Fika(?:\s+(?:Server|Headless|Release))?\s+(\d+\.\d+\.\d+)", re.I)
_BUILD_RE = re.compile(r"(?<!\d)(\d{5})(?!\d)")


@dataclass
class ReleaseAsset:
    component: str
    version: str
    tag: str
    name: str
    url: str
    size: int = 0
    sha256: str = ""
    published_at: str = ""
    compatible_eft: str = ""
    compatible_spt: str = ""
    requires_fika: str = ""
    notes: str = ""

    @property
    def build(self) -> str:
        if self.compatible_eft:
            parts = self.compatible_eft.split(".")
            if parts[-1].isdigit() and len(parts[-1]) >= 4:
                return parts[-1]
        match = _BUILD_RE.search(self.notes.splitlines()[0] if self.notes else "")
        return match.group(1) if match else ""

    @property
    def label(self) -> str:
        return f"{RELEASE_LABELS[self.component]} {self.version}"


@dataclass
class DownloadGroup:
    """一组互相兼容的官方组件。"""
    eft: str = ""
    spt: str = ""
    fika_version: str = ""
    assets: dict[str, ReleaseAsset] = field(default_factory=dict)
    source: str = "project-fika 官方 Release"

    @property
    def title(self) -> str:
        parts = []
        if self.eft:
            parts.append(f"EFT {self.eft}")
        if self.spt:
            parts.append(f"SPT {self.spt}")
        if self.fika_version:
            parts.append(f"Fika {self.fika_version}")
        return " · ".join(parts) if parts else "未标注版本"

    @property
    def build(self) -> str:
        for comp in COMPONENT_ORDER:
            b = self.assets.get(comp).build if self.assets.get(comp) else ""
            if b:
                return b
        return ""


# ---------------------------------------------------------------- 网络


def _request_json(url: str, *, timeout: float = 20.0) -> Any:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "SPTDeployStudio", "Accept": "application/vnd.github+json"},
    )
    with _proxy_opener().open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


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


# ---------------------------------------------------------------- 解析


def _parse_release(component: str, data: dict) -> ReleaseAsset | None:
    tag = str(data.get("tag_name") or "")
    ver_match = _VER_RE.search(tag)
    if not ver_match:
        return None
    ver = ver_match.group(1)
    assets = data.get("assets") or []
    expected = {
        "plugin": f"fika.release.{ver}.zip",
        "server": f"fika.server.release.{ver}.zip",
        "headless": f"fika.headless.{ver}.zip",
        "manager": f"fika.headless.manager.{ver}.zip",
    }[component]
    asset = next((a for a in assets if str(a.get("name", "")).lower() == expected), None)
    if asset is None:
        return None
    digest = str(asset.get("digest") or "")
    sha = digest.split(":", 1)[1] if digest.startswith("sha256:") else ""
    body = str(data.get("body") or "")
    first_lines = "\n".join(body.splitlines()[:6])
    eft = _EFT_RE.search(body)
    spt = _SPT_RE.search(body)
    requires = _REQUIRES_FIKA_RE.search(body)
    return ReleaseAsset(
        component=component,
        version=ver,
        tag=tag,
        name=str(asset["name"]),
        url=str(asset["browser_download_url"]),
        size=int(asset.get("size") or 0),
        sha256=sha,
        published_at=str(data.get("published_at") or ""),
        compatible_eft=eft.group(1) if eft else "",
        compatible_spt=spt.group(1) if spt else "",
        requires_fika=requires.group(1) if requires else "",
        notes=first_lines,
    )


def fetch_catalog(
    *, timeout: float = 25.0, per_page: int = 50, force_refresh: bool = False
) -> tuple[list[ReleaseAsset], str]:
    """拉取官方 4 个仓库的全部 Release 元数据（30 分钟内复用缓存，可强制刷新）。"""
    global _CATALOG_CACHE
    now = time.monotonic()
    if (
        not force_refresh
        and _CATALOG_CACHE is not None
        and now - _CATALOG_CACHE[0] < CATALOG_TTL_SECONDS
    ):
        return _CATALOG_CACHE[1], _CATALOG_CACHE[2]

    catalog: list[ReleaseAsset] = []
    errors: list[str] = []
    for component, repo in RELEASE_REPOS.items():
        try:
            data = _request_json(
                f"{GITHUB_API}/repos/{repo}/releases?per_page={per_page}",
                timeout=timeout,
            )
            if not isinstance(data, list):
                raise ValueError("响应不是 Release 列表")
            for item in data:
                parsed = _parse_release(component, item)
                if parsed:
                    catalog.append(parsed)
        except (urllib.error.URLError, ValueError, OSError) as exc:
            errors.append(f"{RELEASE_LABELS[component]}：{exc}")
    result = (catalog, "; ".join(errors))
    if not errors:
        _CATALOG_CACHE = (now, catalog, "")
    return result


def build_compatibility_groups(catalog: list[ReleaseAsset]) -> list[DownloadGroup]:
    """依据官方 Release 说明中的 EFT/SPT/Requires Fika 关系组装兼容分组，按发布时间倒序。"""
    def _fika_family_match(requires: str, version: str) -> bool:
        if not requires:
            return False
        if requires == version:
            return True
        r, v = requires.split("."), version.split(".")
        return len(r) >= 2 and len(v) >= 2 and r[:2] == v[:2]

    plugins = [a for a in catalog if a.component == "plugin"]
    servers = [a for a in catalog if a.component == "server"]
    headless = [a for a in catalog if a.component == "headless"]
    managers = [a for a in catalog if a.component == "manager"]
    latest_manager = max(managers, key=lambda a: a.published_at, default=None)

    groups: list[DownloadGroup] = []
    for plugin in sorted(plugins, key=lambda a: a.published_at, reverse=True):
        # Server：明确 Requires Fika <plugin.version> 或版本号相同
        server = next(
            (s for s in servers if _fika_family_match(s.requires_fika, plugin.version)),
            None,
        ) or next(
            (s for s in servers if s.version.split(".")[:2] == plugin.version.split(".")[:2]),
            None,
        )
        # Headless：明确 Requires Fika <plugin.version>（不依赖 headless 自身版本号）
        headless_asset = next(
            (h for h in headless if _fika_family_match(h.requires_fika, plugin.version)),
            None,
        )
        # 若该 plugin 没有配对的 headless 官方说明，则不强行塞入
        assets = {"plugin": plugin}
        if server:
            assets["server"] = server
        if headless_asset:
            assets["headless"] = headless_asset
        if latest_manager:
            assets["manager"] = latest_manager

        groups.append(
            DownloadGroup(
                eft=plugin.compatible_eft,
                spt=plugin.compatible_spt or (server.compatible_spt if server else ""),
                fika_version=plugin.version,
                assets=assets,
            )
        )
    return groups


def detect_game_identity(*archives: Path | None) -> tuple[str, str, str]:
    """从用户选择的客户端/服务端压缩包名识别 (eft版本, build, spt版本)。"""
    eft = build = spt = ""
    for archive in archives:
        if not archive:
            continue
        stem = archive.stem
        m_eft = re.search(r"(?<!\d)(\d+\.\d+\.\d+(?:\.\d+){0,2})(?!\d)", stem)
        m_spt = re.search(r"(?:SPT|SPTushonka)[^\d]*(\d+\.\d+\.\d+)", stem, re.I)
        m_build = _BUILD_RE.search(stem)
        if m_spt:
            spt = m_spt.group(1)
        if m_eft and "SPT" not in stem.upper():
            eft = m_eft.group(1)
            if m_build:
                build = m_build.group(1)
        elif m_build and not build:
            build = m_build.group(1)
    return eft, build, spt


def match_groups(groups: list[DownloadGroup], *, build: str = "", eft: str = "", spt: str = "") -> list[DownloadGroup]:
    """按用户实际版本筛选兼容分组；没有可靠版本信息时返回空列表（绝不盲目下载）。"""
    if not (build or eft or spt):
        return []
    scored: list[tuple[int, DownloadGroup]] = []
    for g in groups:
        score = 0
        if build and g.build == build:
            score += 3
        if eft and g.eft and (g.eft == eft or g.eft.startswith(eft) or eft.startswith(g.eft)):
            score += 2
        if spt and g.spt and g.spt.rstrip("Xx") in spt:
            score += 1
        if score:
            scored.append((score, g))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [g for _, g in scored]


# ---------------------------------------------------------------- 下载校验


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _validate_download(dest: Path, asset: ReleaseAsset) -> None:
    """校验类型与内容：SHA256 / 大小 / 包类型。"""
    if asset.component == "manager":
        with zipfile.ZipFile(dest) as zf:
            has_manager = any(n.lower().endswith("fikaheadlessmanager.exe") for n in zf.namelist())
        if not has_manager:
            raise ValueError(f"下载内容不含 FikaHeadlessManager.exe：{asset.name}")
        return
    info = inspect_fika_archive(dest)
    expected = {"plugin": "plug", "server": "server", "headless": "headless"}[asset.component]
    if info.kind not in (expected, "combined"):
        raise ValueError(f"下载内容类型不符：期望 {RELEASE_LABELS[asset.component]}，实际 {info.label}")


def download_asset(
    asset: ReleaseAsset,
    dest_dir: Path,
    *,
    on_progress: ProgressFn | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> Path:
    """下载单个官方资产并校验 SHA256 与包类型；已缓存则直接复用。"""
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / asset.name
    if dest.is_file() and asset.sha256 and _sha256(dest).lower() == asset.sha256.lower():
        try:
            _validate_download(dest, asset)
            if on_progress:
                on_progress(100, f"已缓存：{asset.name}")
            return dest
        except (ValueError, zipfile.BadZipFile, OSError):
            dest.unlink(missing_ok=True)

    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(asset.url, headers={"User-Agent": "SPTDeployStudio"})
    try:
        with _proxy_opener().open(req, timeout=60) as resp, tmp.open("wb") as out:
            total = asset.size or int(resp.headers.get("Content-Length") or 0)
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
                    on_progress(pct, f"下载 {asset.name} · {done / 1024 / 1024:.1f} MB")
    except Exception:
        tmp.unlink(missing_ok=True)
        raise

    if asset.sha256:
        actual = _sha256(tmp)
        if actual.lower() != asset.sha256.lower():
            tmp.unlink(missing_ok=True)
            raise ValueError(f"SHA256 校验失败：{asset.name}（文件可能损坏或被篡改）")
    elif asset.size and tmp.stat().st_size != asset.size:
        tmp.unlink(missing_ok=True)
        raise ValueError(f"文件大小不符：{asset.name}")

    tmp.replace(dest)
    try:
        _validate_download(dest, asset)
    except (ValueError, zipfile.BadZipFile, OSError):
        dest.unlink(missing_ok=True)
        raise
    if on_progress:
        on_progress(100, f"已校验：{asset.name}")
    return dest


def download_group(
    group: DownloadGroup,
    components: tuple[str, ...],
    dest_dir: Path,
    *,
    on_progress: ProgressFn | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Path]:
    """下载一个兼容分组中的指定组件。"""
    selected = [group.assets[c] for c in COMPONENT_ORDER if c in components and c in group.assets]
    if not selected:
        raise ValueError("该版本分组没有可下载的组件")
    result: dict[str, Path] = {}
    for idx, asset in enumerate(selected):
        if cancel_check and cancel_check():
            raise InterruptedError("用户取消了下载")
        base = idx / len(selected) * 100
        path = download_asset(
            asset,
            dest_dir / (group.fika_version or "official"),
            on_progress=lambda p, s, b=base: on_progress(b + p / len(selected), s) if on_progress else None,
            cancel_check=cancel_check,
        )
        result[asset.component] = path
    return result
