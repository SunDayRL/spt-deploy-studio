"""官方 Fika Release 目录解析与版本匹配测试（不依赖网络）。"""

from __future__ import annotations

from pathlib import Path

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
