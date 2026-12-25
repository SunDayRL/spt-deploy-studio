"""Fika 官方 Release 版本清单与下载（带 SHA256 校验和包类型/版本校验）。

设计原则：
- 本地已下载的 zip 始终是首选；下载是可选补充入口。
- 默认只下载「与当前已识别 EFT/SPT build 匹配的官方 Release」，不盲目拉最新。
- 下载后校验 SHA256、包类型（Plugin/Server/Headless）与 Plugin↔Server 版本对应。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from spt_deploy_studio.core.fika_packages import (
    check_pair_compatibility,
    inspect_fika_archive,
)

ProgressFn = Callable[[float, str], None]

GITHUB_API = "https://api.github.com"
RELEASE_REPOS = {
    "plugin": "project-fika/Fika-Plugin",
    "server": "project-fika/Fika-Server-CSharp",
    "headless": "project-fika/Fika-Headless",
    "manager": "project-fika/Fika-Headless-Manager",
}
RELEASE_LABELS = {
    "plugin": "Fika Plugin",
    "server": "Fika Server",
    "headless": "Fika Headless",
    "manager": "Fika Headless Manager",
}
# 按 EFT build 匹配官方 release（官方文档：v3.0.0 兼容 EFT 1.3.5.48982 / SPT 5.0.0）
BUILD_COMPATIBILITY = {"48982": "3.0.0"}
_VER_RE = re.compile(r"(\d+\.\d+\.\d+)")


@dataclass
class ReleaseAsset:
    component: str  # plugin | server | headless
    version: str
    tag: str
    name: str
    url: str
    size: int = 0
    sha256: str = ""
    published_at: str = ""
    notes: str = ""
    compatible_builds: list[str] | None = None

    @property
    def label(self) -> str:
        return f"{RELEASE_LABELS.get(self.component, self.component)} {self.version} ({self.name})"


def _request_json(url: str, *, timeout: float = 20.0) -> Any:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "SPTDeployStudio",
            "Accept": "application/vnd.github+json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _proxy_opener() -> urllib.request.OpenerDirector:
    """读取环境变量或 git 全局 http.proxy，兼容本机代理配置。"""
    proxies: dict[str, str] = {}
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        val = os.environ.get(key)
        if val:
            scheme = "http" if "http" in key.lower() and "https" not in key.lower() else "https"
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


def _parse_release(repo_component: str, data: dict) -> ReleaseAsset | None:
    tag = str(data.get("tag_name") or "")
    version = _VER_RE.search(tag)
    if not version:
        return None
    ver = version.group(1)
    assets = data.get("assets") or []
    # 期望：plugin=Fika.Release.X.zip, server=Fika.Server.Release.X.zip, headless=Fika.Headless.X.zip
    wanted = {
        "plugin": f"fika.release.{ver}.zip",
        "server": f"fika.server.release.{ver}.zip",
        "headless": f"fika.headless.{ver}.zip",
        "manager": f"fika.headless.manager.{ver}.zip",
    }[repo_component]
    asset = next((a for a in assets if str(a.get("name", "")).lower() == wanted), None)
    if asset is None:
        asset = next((a for a in assets if str(a.get("name", "")).lower().endswith(".zip")), None)
    if asset is None:
        return None
    digest = str(asset.get("digest") or "")
    sha = digest.split(":", 1)[1] if digest.startswith("sha256:") else ""
    body = str(data.get("body") or "")
    builds = sorted(set(re.findall(r"(?<!\d)(\d{5})(?!\d)", body))) if repo_component != "manager" else None
    return ReleaseAsset(
        component=repo_component,
        version=ver,
        tag=tag,
        name=str(asset["name"]),
        url=str(asset["browser_download_url"]),
        size=int(asset.get("size") or 0),
        sha256=sha,
        published_at=str(data.get("published_at") or ""),
        notes=body.splitlines()[0] if body else "",
        compatible_builds=builds,
    )


def fetch_available_releases(*, timeout: float = 20.0) -> tuple[list[ReleaseAsset], str]:
    """从 GitHub 官方 Release 拉取最新可用版本清单。返回 (资产列表, 错误说明)。"""
    opener = _proxy_opener()
    assets: list[ReleaseAsset] = []
    errors: list[str] = []
    for component, repo in RELEASE_REPOS.items():
        try:
            req = urllib.request.Request(
                f"{GITHUB_API}/repos/{repo}/releases/latest",
                headers={"User-Agent": "SPTDeployStudio", "Accept": "application/vnd.github+json"},
            )
            with opener.open(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            asset = _parse_release(component, data)
            if asset:
                assets.append(asset)
            else:
                errors.append(f"{RELEASE_LABELS[component]}：未找到匹配的 zip")
        except (urllib.error.URLError, ValueError, OSError) as exc:
            errors.append(f"{RELEASE_LABELS[component]}：{exc}")
    return assets, "; ".join(errors)


def pick_compatible(assets: list[ReleaseAsset], build: str = "") -> list[ReleaseAsset]:
    """按 EFT build 过滤匹配的资产；无 build 信息时按 Plugin/Server 版本一致性筛选。"""
    if build and build in BUILD_COMPATIBILITY:
        want = BUILD_COMPATIBILITY[build]
        # Headless 自己的版本号与 Plugin/Server 不同（如 2.0.0 对应 Fika 3.0.0），
        # 因此按「非 headless 版本 == want」选出全套匹配的资产。
        matched = [a for a in assets if a.version == want or a.component == "headless"]
        if not any(a.component == "headless" for a in matched) and assets:
            headless = max((a for a in assets if a.component == "headless"), key=lambda a: a.published_at, default=None)
            if headless:
                matched.append(headless)
        manager = [a for a in assets if a.component == "manager"]
        if manager and not any(a.component == "manager" for a in matched):
            matched.append(max(manager, key=lambda a: a.published_at))
        if matched:
            return matched
    # 选 Plugin 与 Server 版本一致的那一组
    plugins = [a for a in assets if a.component == "plugin"]
    servers = [a for a in assets if a.component == "server"]
    common = {p.version for p in plugins} & {s.version for s in servers}
    if common:
        latest = max(common, key=lambda v: tuple(int(x) for x in v.split(".")))
        return [a for a in assets if a.version == latest]
    return assets


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def download_asset(
    asset: ReleaseAsset,
    dest_dir: Path,
    *,
    on_progress: ProgressFn | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> Path:
    """下载资产到缓存目录，校验 SHA256 与包类型；已下载且校验通过则直接复用。"""
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / asset.name
    if dest.is_file() and asset.sha256 and _sha256(dest).lower() == asset.sha256.lower():
        if on_progress:
            on_progress(100, f"已缓存：{asset.name}")
        return dest

    tmp = dest.with_suffix(dest.suffix + ".part")
    opener = _proxy_opener()
    req = urllib.request.Request(asset.url, headers={"User-Agent": "SPTDeployStudio"})
    try:
        with opener.open(req, timeout=60) as resp, tmp.open("wb") as out:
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

    # inspect_fika_archive 按 .zip 后缀解析，这里先落位再校验，失败则删除
    tmp.replace(dest)
    if asset.component == "manager":
        import zipfile

        with zipfile.ZipFile(dest) as zf:
            has_manager = any(n.lower().endswith("fikaheadlessmanager.exe") for n in zf.namelist())
        if not has_manager:
            dest.unlink(missing_ok=True)
            raise ValueError(f"下载内容不含 FikaHeadlessManager.exe：{asset.name}")
    else:
        info = inspect_fika_archive(dest)
        expected_kind = {"plugin": "plug", "server": "server", "headless": "headless"}[asset.component]
        if info.kind not in (expected_kind, "combined"):
            dest.unlink(missing_ok=True)
            raise ValueError(f"下载内容类型不符：期望 {RELEASE_LABELS[asset.component]}，实际 {info.label}")

    if on_progress:
        on_progress(100, f"下载并校验完成：{asset.name}")
    return dest


def download_fika_set(
    build: str = "",
    *,
    dest_dir: Path,
    on_progress: ProgressFn | None = None,
    cancel_check: Callable[[], bool] | None = None,
    components: tuple[str, ...] = ("plugin", "server", "headless"),
) -> tuple[dict[str, Path], str]:
    """下载并校验一整套匹配的 Fika 官方三包。返回 ({component: path}, 错误说明)。"""
    assets, err = fetch_available_releases()
    if err:
        return {}, err
    compatible = pick_compatible(assets, build)
    selected = [a for a in compatible if a.component in components]
    if "manager" in components and not any(a.component == "manager" for a in selected):
        managers, merr = fetch_available_releases()
        extra = [a for a in managers if a.component == "manager"]
        if extra:
            selected.append(max(extra, key=lambda a: a.published_at))
    if not selected:
        return {}, "未找到匹配的 Fika 官方 Release"
    pair = [a for a in selected if a.component in ("plugin", "server")]
    if len(pair) == 2:
        ok, detail = (pair[0].version == pair[1].version, f"版本对应：{pair[0].version}") if pair[0].version == pair[1].version else (
            False,
            f"版本不一致：Plugin {pair[0].version} ≠ Server {pair[1].version}，必须更换为同一版本",
        )
        if not ok:
            return {}, detail
    result: dict[str, Path] = {}
    for idx, asset in enumerate(selected):
        if cancel_check and cancel_check():
            raise InterruptedError("用户取消了下载")
        base = idx / len(selected) * 100
        path = download_asset(
            asset,
            dest_dir / asset.version,
            on_progress=lambda p, s, b=base: on_progress(b + p / len(selected), s) if on_progress else None,
            cancel_check=cancel_check,
        )
        result[asset.component] = path
    return result, ""
