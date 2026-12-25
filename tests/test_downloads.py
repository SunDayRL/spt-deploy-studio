"""官方 Fika Release 目录解析与版本匹配测试（不依赖网络）。"""

from __future__ import annotations

import urllib.error
from pathlib import Path

import pytest

from spt_deploy_studio.core import downloads
from spt_deploy_studio.core.downloads import (
    _REQUIRES_FIKA_RE,
    ReleaseAsset,
    build_compatibility_groups,
    detect_game_identity,
    match_groups,
)


def _asset(
    component: str,
    version: str,
    *,
    eft: str = "",
    spt: str = "",
    requires: str = "",
    body: str = "",
    published: str = "2026-12-22T12:00:00Z",
) -> ReleaseAsset:
    names = {
        "plugin": f"Fika.Release.{version}.zip",
        "server": f"Fika.Server.Release.{version}.zip",
        "headless": f"Fika.Headless.{version}.zip",
        "manager": f"Fika.Headless.Manager.{version}.zip",
    }
    req_match = _REQUIRES_FIKA_RE.search(body)
    return ReleaseAsset(
        component=component,
        version=version,
        tag=f"v{version}",
        name=names[component],
        url=f"https://github.com/project-fika/{names[component]}",
        published_at=published,
        compatible_eft=eft,
        compatible_spt=spt,
        requires_fika=requires or (req_match.group(1) if req_match else ""),
        notes=body,
    )


def test_build_groups_from_official_notes() -> None:
    catalog = [
        _asset("plugin", "3.0.0", eft="1.3.5.48982", spt="5.0.0", body="# Compatible with EFT 1.3.5.48982", published="2026-12-22T12:00:00Z"),
        _asset("server", "3.0.0", spt="5.0.0", body="- Requires Fika 3.0.0"),
        _asset("headless", "2.0.0", spt="5.0.0", body="- Requires Fika 3.0.0 and Fika Server 3.0.0"),
        _asset("plugin", "2.4.7", eft="0.16.9.40743", spt="4.1.X", body="# Compatible with EFT 0.16.9.40743", published="2026-12-01T12:00:00Z"),
        _asset("server", "2.4.3", spt="4.1.X", body="- Requires Fika 2.4.0"),
        _asset("headless", "1.5.4", spt="4.1.X", body="- Requires Fika 2.4.0"),
        _asset("manager", "1.5.1", body="- Updated for SPT 4.1.3"),
    ]
    groups = build_compatibility_groups(catalog)
    assert len(groups) == 2
    g3 = groups[0]
    assert g3.eft == "1.3.5.48982"
    assert g3.spt == "5.0.0"
    assert g3.build == "48982"
    assert g3.assets["plugin"].version == "3.0.0"
    assert g3.assets["server"].version == "3.0.0"
    assert g3.assets["headless"].version == "2.0.0"
    assert g3.assets["manager"].version == "1.5.1"

    # 2.4.x 分组的 server/headless 通过 "Requires Fika 2.4.0" 关联
    g24 = groups[1]
    assert g24.eft == "0.16.9.40743"
    assert g24.assets["headless"].version == "1.5.4"


def test_detect_game_identity() -> None:
    eft, build, spt = detect_game_identity(
        Path(r"D:\dl\1.3.5.1.48982.zip"),
        Path(r"D:\dl\SPT-BLEEDINGEDGEMODS-5.0.0-48982.zip"),
    )
    assert eft == "1.3.5.1.48982"
    assert build == "48982"
    assert spt == "5.0.0"


def test_match_groups_requires_version() -> None:
    groups = build_compatibility_groups(
        [
            _asset("plugin", "3.0.0", eft="1.3.5.48982", spt="5.0.0", body="# Compatible with EFT 1.3.5.48982"),
            _asset("plugin", "2.4.7", eft="0.16.9.40743", spt="4.1.X", body="# Compatible with EFT 0.16.9.40743"),
        ]
    )
    # 没有游戏版本 → 绝不自动匹配下载
    assert match_groups(groups) == []
    assert match_groups(groups, build="48982")[0].eft == "1.3.5.48982"
    assert match_groups(groups, build="40743")[0].eft == "0.16.9.40743"
    assert match_groups(groups, spt="4.1.6")[0].eft == "0.16.9.40743"


# ---------------------------------------------------------------- GitHub 限流回退

_ATOM_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xml:lang="en-US">
  <title>Release notes</title>
  <entry>
    <updated>{published}</updated>
    <link rel="alternate" type="text/html" href="https://github.com/{repo}/releases/tag/v{version}"/>
    <title>Release {version}</title>
    <content type="html">{escaped_body}</content>
  </entry>
</feed>
"""


def _atom(repo: str, version: str, body_html: str, published: str = "2026-12-22T12:00:00Z") -> str:
    from html import escape

    return _ATOM_TEMPLATE.format(
        repo=repo, version=version, escaped_body=escape(body_html), published=published
    )


def _expanded(repo: str, version: str, filename: str, sha256: str) -> str:
    return (
        '<ul><li data-view-component="true" class="Box-row">'
        f'<a href="/{repo}/releases/download/v{version}/{filename}">{filename}</a>'
        f'<span class="Truncate-text">sha256:{sha256}</span>'
        "<span>1.56 MB</span></li></ul>"
    )


_SHA_PLUGIN = "9f46454e5eb3250c13c18c9c30877584fb1e5b2f822612e152493b75794b5ac4"
_SHA_SERVER = "780a1f04db84cd141f4e5d8f26c64d3cee7e4fe58b477888e122ea7c95431941"
_SHA_HEADLESS = "28ed86e5f8b92c4397d54457889038efc4fa799371c20c7be09545b086a4051d"
_SHA_MANAGER = "5bd2e47fc356e133a8a59f853ff702ea910fe523d25d7a73b40a2b772cac1de3"


def _html_fixtures() -> tuple[dict[str, str], dict[str, str]]:
    bodies = {
        "plugin": "<h1>Compatible with EFT 1.3.5.48982</h1><ul><li>Updated to SPT 5.0.0</li></ul>",
        "server": "<h1>Compatible with EFT 1.3.5.48982</h1><ul><li>Updated to SPT 5.0.0</li><li>Requires Fika 3.0.0</li></ul>",
        "headless": "<ul><li>Updated to SPT 5.0.0</li><li>Requires Fika 3.0.0 and Fika Server 3.0.0</li></ul>",
        "manager": "<ul><li>Updated for SPT 4.1.3</li></ul>",
    }
    versions = {"plugin": "3.0.0", "server": "3.0.0", "headless": "2.0.0", "manager": "1.5.1"}
    names = {
        "plugin": "Fika.Release.3.0.0.zip",
        "server": "Fika.Server.Release.3.0.0.zip",
        "headless": "Fika.Headless.2.0.0.zip",
        "manager": "Fika.Headless.Manager.1.5.1.zip",
    }
    shas = {"plugin": _SHA_PLUGIN, "server": _SHA_SERVER, "headless": _SHA_HEADLESS, "manager": _SHA_MANAGER}
    atom_by_url: dict[str, str] = {}
    expanded_by_url: dict[str, str] = {}
    for comp, repo in downloads.RELEASE_REPOS.items():
        ver = versions[comp]
        atom_by_url[f"https://github.com/{repo}/releases.atom"] = _atom(repo, ver, bodies[comp])
        expanded_by_url[
            f"https://github.com/{repo}/releases/expanded_assets/v{ver}"
        ] = _expanded(repo, ver, names[comp], shas[comp])
    return atom_by_url, expanded_by_url


def _rate_limited(*_args, **_kwargs):
    raise urllib.error.HTTPError("https://api.github.com", 403, "rate limit exceeded", {}, None)


def test_html_fallback_parses_atom_and_expanded_assets() -> None:
    atom_by_url, expanded_by_url = _html_fixtures()
    entries = downloads._parse_atom_entries(atom_by_url["https://github.com/project-fika/Fika-Plugin/releases.atom"])
    assert len(entries) == 1
    tag, published, text = entries[0]
    assert tag == "v3.0.0"
    assert "Compatible with EFT 1.3.5.48982" in text
    assert "Updated to SPT 5.0.0" in text

    asset = downloads._parse_expanded_assets(
        "plugin",
        "v3.0.0",
        "3.0.0",
        expanded_by_url["https://github.com/project-fika/Fika-Plugin/releases/expanded_assets/v3.0.0"],
        text,
        published,
    )
    assert asset is not None
    assert asset.name == "Fika.Release.3.0.0.zip"
    assert asset.url == "https://github.com/project-fika/Fika-Plugin/releases/download/v3.0.0/Fika.Release.3.0.0.zip"
    assert asset.sha256 == _SHA_PLUGIN
    assert asset.compatible_eft == "1.3.5.48982"
    assert asset.compatible_spt == "5.0.0"
    assert asset.size == 0  # 近似大小不用于校验，下载时用 Content-Length


def test_parse_expanded_assets_ignores_other_assets() -> None:
    html = (
        '<li class="Box-row"><a href="/project-fika/Fika-Plugin/releases/download/v3.0.0/Other.zip">Other.zip</a>'
        '<span>sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa</span></li>'
    )
    assert downloads._parse_expanded_assets("plugin", "v3.0.0", "3.0.0", html, "", "") is None


def test_fetch_catalog_falls_back_to_html_on_rate_limit(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(downloads, "_CATALOG_CACHE", None)
    atom_by_url, expanded_by_url = _html_fixtures()
    calls = {"api": 0, "text": 0}

    def failing_json(url, **kw):
        calls["api"] += 1
        raise urllib.error.HTTPError(url, 403, "rate limit exceeded", {}, None)

    def fake_text(url, **kw):
        calls["text"] += 1
        return atom_by_url[url] if url in atom_by_url else expanded_by_url[url]

    monkeypatch.setattr(downloads, "_request_json", failing_json)
    monkeypatch.setattr(downloads, "_request_text", fake_text)

    catalog, err = downloads.fetch_catalog(force_refresh=True)
    assert err == ""
    assert calls["api"] == 4
    assert calls["text"] == 8  # 4 atom + 4 expanded_assets
    assert {a.component for a in catalog} == {"plugin", "server", "headless", "manager"}
    groups = build_compatibility_groups(catalog)
    assert groups[0].build == "48982"
    assert groups[0].assets["headless"].version == "2.0.0"
    assert downloads.catalog_cache_file().is_file()

    # 30 分钟内存缓存命中，不再请求
    catalog2, err2 = downloads.fetch_catalog()
    assert err2 == "" and calls["api"] == 4 and calls["text"] == 8
    assert len(catalog2) == len(catalog)

    # 模拟重启进程：内存清空后应直接复用 6 小时内的磁盘缓存，完全不打网络
    monkeypatch.setattr(downloads, "_CATALOG_CACHE", None)
    disk_catalog, disk_err = downloads.fetch_catalog()
    assert disk_err == ""
    assert len(disk_catalog) == len(catalog)
    assert calls["api"] == 4 and calls["text"] == 8
    assert disk_catalog[0].sha256 in {
        _SHA_PLUGIN, _SHA_SERVER, _SHA_HEADLESS, _SHA_MANAGER
    }


def test_fetch_catalog_uses_stale_disk_cache_when_offline(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(downloads, "_CATALOG_CACHE", None)
    atom_by_url, expanded_by_url = _html_fixtures()

    def fake_text(url, **kw):
        return atom_by_url[url] if url in atom_by_url else expanded_by_url[url]

    monkeypatch.setattr(downloads, "_request_json", lambda *a, **k: [])  # 触发 HTML 回退并写入磁盘
    monkeypatch.setattr(downloads, "_request_text", fake_text)
    catalog, err = downloads.fetch_catalog(force_refresh=True)
    assert err == "" and len(catalog) == 4

    # 磁盘缓存过期 + 网络全断：仍返回上次成功的官方目录，而不是报错
    monkeypatch.setattr(downloads, "DISK_CACHE_TTL_SECONDS", 0)
    monkeypatch.setattr(downloads, "_CATALOG_CACHE", None)

    def offline(*a, **k):
        raise urllib.error.URLError("network down")

    monkeypatch.setattr(downloads, "_request_json", offline)
    monkeypatch.setattr(downloads, "_request_text", offline)
    stale, stale_err = downloads.fetch_catalog()
    assert stale_err == ""
    assert len(stale) == len(catalog)
