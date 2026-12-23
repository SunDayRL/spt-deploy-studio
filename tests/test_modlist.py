"""Mod 清单扫描、比对与导入导出测试。"""

from __future__ import annotations

import json
from pathlib import Path

from spt_deploy_studio.core.modlist import (
    CheckResult,
    InstalledMod,
    ModListDocument,
    ModRequirement,
    build_document,
    check_requirements,
    format_mod_list_text,
    load_mod_list,
    normalize_side,
    requirements_from_installed,
    save_mod_list,
    scan_installed_mods,
    summarize_results,
)


def _fixture_install(root: Path) -> None:
    client = root / "BepInEx" / "plugins" / "fika"
    client.mkdir(parents=True)
    (client / "Fika.Core.dll").write_text("demo-dll", encoding="utf-8")
    (client / "Fika.Headless.dll").write_text("demo-dll", encoding="utf-8")
    sain = root / "BepInEx" / "plugins" / "SAIN"
    sain.mkdir(parents=True)
    (sain / "SAIN.dll").write_text("demo-dll", encoding="utf-8")

    server = root / "SPT" / "user" / "mods" / "SomeMod"
    server.mkdir(parents=True)
    (server / "package.json").write_text(
        json.dumps({"name": "SomeMod", "version": "1.2.3"}), encoding="utf-8"
    )
    server2 = root / "SPT" / "user" / "mods" / "Fika-server"
    server2.mkdir(parents=True)
    (server2 / "package.json").write_text(
        json.dumps({"name": "Fika", "version": "2.4.1"}), encoding="utf-8"
    )


def test_scan_installed_mods(tmp_path: Path) -> None:
    _fixture_install(tmp_path)
    mods = scan_installed_mods(tmp_path)
    by_key = {(m.name, m.side): m for m in mods}
    assert ("Fika.Core", "client") in by_key
    assert ("Fika.Headless", "client") in by_key
    assert ("SAIN", "client") in by_key
    assert by_key[("SomeMod", "server")].version == "1.2.3"
    assert by_key[("Fika", "server")].version == "2.4.1"
    assert by_key[("Fika", "server")].aliases == ["Fika-server"]
    assert scan_installed_mods(tmp_path / "missing") == []


def test_scan_server_mods_in_runtime_layout(tmp_path: Path) -> None:
    mods_dir = tmp_path / "SPT_Runtime" / "SPT" / "user" / "mods" / "Pacing"
    mods_dir.mkdir(parents=True)
    (mods_dir / "package.json").write_text(json.dumps({"name": "Pacing", "version": "2.0.0"}), encoding="utf-8")
    mods = scan_installed_mods(tmp_path)
    assert [(m.name, m.side, m.version) for m in mods] == [("Pacing", "server", "2.0.0")]


def test_check_requirements_statuses(tmp_path: Path) -> None:
    _fixture_install(tmp_path)
    installed = scan_installed_mods(tmp_path)
    reqs = [
        ModRequirement("Fika.Core", "client"),
        ModRequirement("Fika", "both"),  # 客户端 Fika.Core 前缀匹配 + 服务端 Fika
        ModRequirement("SAIN", "client"),
        ModRequirement("SAIN", "server"),  # 端不对
        ModRequirement("NotInstalledMod", "any"),
        ModRequirement("SomeMod", "both"),  # 只有服务端
        ModRequirement("SomeMod", "server", "9.9.9"),  # 版本不符
        ModRequirement("SomeMod", "server", "1.2.3"),
        ModRequirement("fika-core.dll", "client"),  # 大小写/后缀容错
    ]
    results = check_requirements(reqs, installed)
    statuses = [r.status for r in results]
    assert statuses == [
        "installed",
        "installed",
        "installed",
        "missing",
        "missing",
        "partial",
        "version_mismatch",
        "installed",
        "installed",
    ]
    # 版本不符时应给出已装版本
    mismatch = results[6]
    assert "1.2.3" in mismatch.message and "9.9.9" in mismatch.message
    summary = summarize_results(results)
    assert summary["total"] == 9
    assert summary["installed"] == 5
    assert summary["missing"] == 2
    assert summary["partial"] == 1
    assert summary["version_mismatch"] == 1


def test_fika_prefix_and_version_any_candidate(tmp_path: Path) -> None:
    installed = [
        InstalledMod("Fika.Core", "client", "3.0.0"),
        InstalledMod("Fika.Headless", "client", "1.5.3"),
    ]
    reqs = [ModRequirement("Fika", "client", "3.0.0")]
    result = check_requirements(reqs, installed)[0]
    assert result.status == "installed"


def test_unknown_version_is_not_mismatch(tmp_path: Path) -> None:
    installed = [InstalledMod("Fika.Core", "client", "")]
    result = check_requirements([ModRequirement("Fika.Core", "client", "3.0.0")], installed)[0]
    assert result.status == "installed"
    assert "无法校验" in result.message


def test_requirements_from_installed_roundtrip(tmp_path: Path) -> None:
    _fixture_install(tmp_path)
    installed = scan_installed_mods(tmp_path)
    reqs = requirements_from_installed(installed)
    assert {r.side for r in reqs} == {"client", "server"}
    assert any(r.name == "SomeMod" and r.version == "1.2.3" and r.note for r in reqs)

    doc = build_document(reqs, game_version="1.3.5.1.48982", spt_version="5.0.0")
    json_path = tmp_path / "mod_list.json"
    save_mod_list(json_path, doc)
    loaded = load_mod_list(json_path)
    assert isinstance(loaded, ModListDocument)
    assert loaded.game_version == "1.3.5.1.48982"
    assert loaded.spt_version == "5.0.0"
    assert loaded.mods == reqs


def test_load_mod_list_compat(tmp_path: Path) -> None:
    path = tmp_path / "simple.json"
    path.write_text(json.dumps(["SAIN", {"name": "Fika.Core", "side": "客户端"}]), encoding="utf-8")
    doc = load_mod_list(path)
    assert [m.name for m in doc.mods] == ["SAIN", "Fika.Core"]
    assert doc.mods[0].side == "any"
    assert doc.mods[1].side == "client"

    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    try:
        load_mod_list(bad)
    except ValueError:
        pass
    else:
        raise AssertionError("坏 JSON 应抛出 ValueError")


def test_format_mod_list_text(tmp_path: Path) -> None:
    reqs = [
        ModRequirement("Fika.Core", "client", "3.0.0", "必备联机插件"),
        ModRequirement("SomeMod", "server", "", ""),
    ]
    doc = build_document(reqs, game_version="1.3.5.1.48982", spt_version="5.0.0")
    text = format_mod_list_text(doc)
    assert "# SPT Mod 清单" in text
    assert "游戏版本：1.3.5.1.48982" in text
    assert "## 客户端" in text and "## 服务端" in text
    assert "- [ ] Fika.Core — 期望版本：3.0.0 — 备注：必备联机插件" in text
    assert "- [ ] SomeMod" in text


def test_normalize_side() -> None:
    assert normalize_side("客户端") == "client"
    assert normalize_side("SERVER") == "server"
    assert normalize_side("unknown") == "any"
