"""版本识别测试。"""

from __future__ import annotations

import json
from pathlib import Path

from spt_deploy_studio.core import version_detect as vd
from spt_deploy_studio.core.version_detect import (
    detect_from_deployment,
    detect_from_filename,
    merge_versions,
)


def test_detect_from_client_archive_name() -> None:
    info = detect_from_filename(Path(r"D:\dl\1.3.5.1.48982.zip"))
    assert info.game == "1.3.5.1.48982"
    assert info.build == "48982"


def test_detect_from_server_archive_name() -> None:
    info = detect_from_filename(
        Path(r"D:\dl\SPT-BLEEDINGEDGEMODS-5.0.0-48982-64eb88e-20261215.zip")
    )
    assert info.spt == "5.0.0"
    assert info.build == "48982"


def test_detect_from_fika_pack_name() -> None:
    info = detect_from_filename(Path(r"D:\dl\Fika.3.0.0-spt5.0.48982-demo.zip"))
    assert info.fika == "3.0.0"


def test_detect_from_deployment_config_fallback(tmp_path: Path) -> None:
    (tmp_path / "EscapeFromTarkov.exe").write_text("MZ-demo", encoding="utf-8")
    cfg_dir = tmp_path / "SPT_Runtime" / "SPT_Data" / "Server" / "configs"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "core.json").write_text(json.dumps({"sptVersion": "5.0.0", "version": "5.0.0"}), encoding="utf-8")
    (tmp_path / "SPT.Server.exe").write_text("MZ-demo", encoding="utf-8")
    info = detect_from_deployment(tmp_path)
    assert info.spt == "5.0.0"
    assert info.source == "已部署文件"


def test_merge_versions_prioritizes_later() -> None:
    a = detect_from_filename(Path(r"D:\dl\1.3.5.1.48982.zip"))
    b = detect_from_filename(Path(r"D:\dl\SPT-BLEEDINGEDGEMODS-5.0.0-48982.zip"))
    c = detect_from_filename(Path(r"D:\dl\Fika.3.0.0-spt5.0.48982-demo.zip"))
    merged = merge_versions(a, b, c)
    assert merged.game == "1.3.5.1.48982"
    assert merged.spt == "5.0.0"
    assert merged.fika == "3.0.0"
    assert merged.build == "48982"


def test_detect_from_deployment_uses_known_paths_without_deep_scan(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "EscapeFromTarkov.exe").write_bytes(b"MZ")
    (tmp_path / "SPT_Runtime").mkdir()
    (tmp_path / "SPT_Runtime" / "SPT.Server.exe").write_bytes(b"MZ")
    cfg_dir = tmp_path / "SPT_Runtime" / "SPT_Data" / "Server" / "configs"
    cfg_dir.mkdir(parents=True)
    (cfg_dir / "core.json").write_text(json.dumps({"sptVersion": "5.0.0"}), encoding="utf-8")
    # 一个很深的无关目录；优化后的识别不应遍历它
    deep = tmp_path / "bulk"
    (deep / "a" / "b" / "c" / "d").mkdir(parents=True)
    (deep / "a" / "b" / "c" / "d" / "core.json").write_text('{"version": "9.9.9"}', encoding="utf-8")

    calls: list[int] = []
    original = vd.find_in_tree

    def guarded_find_in_tree(root, filename, max_depth=5):
        calls.append(max_depth)
        assert max_depth <= 3, "detect_from_deployment 不应深度递归扫描游戏目录"
        return original(root, filename, max_depth)

    monkeypatch.setattr(vd, "find_in_tree", guarded_find_in_tree)
    info = vd.detect_from_deployment(tmp_path)
    assert info.spt == "5.0.0"
    assert info.source == "已部署文件"
    assert all(depth <= 3 for depth in calls)
