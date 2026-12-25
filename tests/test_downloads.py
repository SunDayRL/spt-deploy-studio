"""官方 Fika Release 清单解析与版本匹配测试（不依赖网络）。"""

from __future__ import annotations

from spt_deploy_studio.core.downloads import _parse_release, pick_compatible


def _release(component: str, version: str, body: str = "") -> dict:
    names = {
        "plugin": f"Fika.Release.{version}.zip",
        "server": f"Fika.Server.Release.{version}.zip",
        "headless": f"Fika.Headless.{version}.zip",
    }
    return {
        "tag_name": f"v{version}",
        "body": body,
        "published_at": "2026-12-22T12:42:16Z",
        "assets": [
            {
                "name": names[component],
                "browser_download_url": f"https://github.com/example/{names[component]}",
                "size": 12345,
                "digest": "sha256:" + "0" * 64,
            }
        ],
    }


def test_parse_release_and_digest() -> None:
    asset = _parse_release("plugin", _release("plugin", "3.0.0", "# Compatible with EFT 1.3.5.48982"))
    assert asset is not None
    assert asset.component == "plugin"
    assert asset.version == "3.0.0"
    assert asset.name == "Fika.Release.3.0.0.zip"
    assert asset.sha256 == "0" * 64
    assert asset.compatible_builds == ["48982"]


def test_pick_compatible_for_48982() -> None:
    assets = [
        _parse_release("plugin", _release("plugin", "3.0.0", "EFT 1.3.5.48982")),
        _parse_release("server", _release("server", "3.0.0", "SPT 5.0.0")),
        _parse_release("headless", _release("headless", "2.0.0", "SPT 5.0.0")),
        _parse_release("plugin", _release("plugin", "2.4.6", "EFT 0.16.9")),
    ]
    picked = pick_compatible([a for a in assets if a], "48982")
    assert len(picked) == 3
    assert {a.component: a.version for a in picked} == {
        "plugin": "3.0.0",
        "server": "3.0.0",
        "headless": "2.0.0",
    }


def test_pick_compatible_by_version_alignment() -> None:
    assets = [
        _parse_release("plugin", _release("plugin", "3.0.0")),
        _parse_release("server", _release("server", "3.0.0")),
        _parse_release("plugin", _release("plugin", "2.4.6")),
        _parse_release("server", _release("server", "2.4.5")),
    ]
    picked = pick_compatible([a for a in assets if a], "")
    assert {a.component for a in picked} == {"plugin", "server"}
    assert all(a.version == "3.0.0" for a in picked)
