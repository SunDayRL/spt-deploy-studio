"""Fika 三分包（plug / server / headless）识别、版本校验与定向安装测试。"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from spt_deploy_studio.core.deployer import DeployCallbacks, Deployer
from spt_deploy_studio.core.fika_packages import (
    check_pair_compatibility,
    inspect_fika_archive,
    install_fika_component,
)
from spt_deploy_studio.core.config_patch import load_jsonc
from spt_deploy_studio.models import DeployConfig, DeployReport, Mode


def _zip(path: Path, files: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return path


def _plug(path: Path, version: str = "2.2.6") -> Path:
    return _zip(
        path,
        {
            "BepInEx/plugins/fika/Fika.Core.dll": "MZ-PLUG",
            f"BepInEx/plugins/fika/version_{version}.txt": version,
        },
    )


def _server(path: Path, version: str = "2.2.6") -> Path:
    return _zip(
        path,
        {
            "SPT/user/mods/fika-server/package.json": json.dumps(
                {"name": "Fika", "version": version, "guid": "Fika"}
            ),
        },
    )


def _headless(path: Path) -> Path:
    return _zip(
        path,
        {
            "BepInEx/plugins/fika/Fika.Headless.dll": "MZ-HEADLESS",
            "FikaHeadlessManager.exe": "MZ-MANAGER",
        },
    )


def test_inspect_kinds_and_versions(tmp_path: Path) -> None:
    plug = inspect_fika_archive(_plug(tmp_path / "Fika.Release.2.2.6.zip", "2.2.6"))
    assert plug.kind == "plug"
    assert plug.has_bepinex and not plug.has_user_mods
    assert plug.version == "2.2.6"

    server = inspect_fika_archive(_server(tmp_path / "Fika.Server.Release.2.2.6.zip", "2.2.6"))
    assert server.kind == "server"
    assert server.has_user_mods and server.package_name == "Fika"
    assert server.version == "2.2.6"

    headless = inspect_fika_archive(_headless(tmp_path / "Fika.Headless.2.2.6.zip"))
    assert headless.kind == "headless"
    assert headless.has_headless_dll and headless.has_manager_exe
    assert headless.version == "2.2.6"


def test_pair_compatibility(tmp_path: Path) -> None:
    p = _plug(tmp_path / "Fika.Release.2.2.6.zip", "2.2.6")
    s = _server(tmp_path / "Fika.Server.Release.2.2.6.zip", "2.2.6")
    bad = _server(tmp_path / "Fika.Server.Release.2.1.0.zip", "2.1.0")
    assert check_pair_compatibility(p, s)[0] is True
    ok, msg = check_pair_compatibility(p, bad)
    assert ok is False
    assert "版本不一致" in msg

    # 包类型选错也要提示
    wrong = _zip(tmp_path / "wrong.zip", {"BepInEx/plugins/fika/Fika.Core.dll": "x"})
    assert check_pair_compatibility(wrong, s)[0] is False


def test_directed_install(tmp_path: Path) -> None:
    logs: list[str] = []
    log = lambda msg, level="info": logs.append(msg)

    root = tmp_path / "EFT"
    headless_dir = tmp_path / "EFT-Headless"
    install_fika_component(_plug(tmp_path / "plug.zip"), root, log, component="plug")
    install_fika_component(_server(tmp_path / "server.zip"), root, log, component="server")
    install_fika_component(_headless(tmp_path / "headless.zip"), headless_dir, log, component="headless")

    assert (root / "BepInEx/plugins/fika/Fika.Core.dll").is_file()
    assert (root / "SPT/user/mods/fika-server/package.json").is_file()
    assert not (root / "BepInEx/plugins/fika/Fika.Headless.dll").exists()
    assert (headless_dir / "BepInEx/plugins/fika/Fika.Headless.dll").is_file()
    assert (headless_dir / "FikaHeadlessManager.exe").is_file()


def test_three_package_deployer(tmp_path: Path) -> None:
    client = _zip(tmp_path / "1.3.5.1.48982.zip", {"EscapeFromTarkov.exe": "MZ"})
    server = _zip(
        tmp_path / "SPT-BLEEDINGEDGEMODS-5.0.0-48982.zip",
        {
            "SPT_Runtime/SPT.Server.exe": "MZ",
            "SPT_Runtime/SPT.Launcher.exe": "MZ",
            "SPT_Runtime/SPT_Data/Server/configs/http.json": json.dumps(
                {"ip": "127.0.0.1", "port": 6969, "backendIp": "127.0.0.1", "backendPort": 6969}
            ),
            "SPT/user/mods/fika-server/assets/configs/fika.jsonc": '{\n  "headless": {"profiles": {"amount": 0}, "scripts": {"generate": false, "forceIp": "https://127.0.0.1:6969"}}\n}',
        },
    )
    plug = _plug(tmp_path / "Fika.Release.2.2.6.zip", "2.2.6")
    srv = _server(tmp_path / "Fika.Server.Release.2.2.6.zip", "2.2.6")
    hd = _headless(tmp_path / "Fika.Headless.2.2.6.zip")

    cfg = DeployConfig(
        mode=Mode.FIKA_HOST,
        client_archive=client,
        server_archive=server,
        target_dir=tmp_path / "EFT",
        lan_ip="192.168.1.45",
        fika_plug=plug,
        fika_server=srv,
        fika_headless=hd,
        bootstrap_server=False,
        configure_firewall=False,
    )
    result = Deployer(
        cfg,
        DeployCallbacks(
            log=lambda m, l="info": None,
            progress=lambda p, s: None,
            step=lambda i, s: None,
        ),
    ).run()
    assert result.error is None
    report: DeployReport = result.report
    assert report is not None
    root = report.target_dir
    hd_dir = report.headless_dir
    assert hd_dir == root.parent / (root.name + "-Headless")
    assert (root / "BepInEx/plugins/fika/Fika.Core.dll").is_file()
    assert (root / "SPT/user/mods/fika-server/package.json").is_file()
    # 三分包模型：headless DLL 从不进入主客户端
    assert not (root / "BepInEx/plugins/fika/Fika.Headless.dll.disabled").exists()
    assert not (root / "BepInEx/plugins/fika/Fika.Headless.dll").exists()
    assert (hd_dir / "BepInEx/plugins/fika/Fika.Headless.dll").is_file()
    assert (hd_dir / "BepInEx/plugins/fika/Fika.Core.dll").is_file()
    assert (hd_dir / "SPT/user/mods/fika-server/package.json").is_file()
    assert (hd_dir / "FikaHeadlessManager.exe").is_file()
    assert (hd_dir / "Start_Headless.bat").is_file()
    assert not any("版本不一致" in w for w in report.warnings)


def test_three_package_deployer_version_mismatch_warns(tmp_path: Path) -> None:
    client = _zip(tmp_path / "1.3.5.1.48982.zip", {"EscapeFromTarkov.exe": "MZ"})
    server = _zip(tmp_path / "SPT-5.0.0.zip", {"SPT_Runtime/SPT.Server.exe": "MZ"})
    plug = _plug(tmp_path / "Fika.Release.2.2.6.zip", "2.2.6")
    srv = _server(tmp_path / "Fika.Server.Release.2.1.0.zip", "2.1.0")
    result = Deployer(
        DeployConfig(
            mode=Mode.FIKA_CLIENT,
            client_archive=client,
            target_dir=tmp_path / "EFT-Client",
            lan_ip="192.168.1.45",
            fika_plug=plug,
            fika_server=srv,
        ),
        DeployCallbacks(log=lambda m, l="info": None, progress=lambda p, s: None, step=lambda i, s: None),
    ).run()
    assert result.error is None
    assert result.report is not None
    assert any("版本不一致" in w for w in result.report.warnings)


def test_fresh_install_pregenerates_fika_jsonc(tmp_path: Path) -> None:
    """服务端 zip 不含 fika.jsonc 时，也应自动写入 forceIp / amount / generate。"""
    client = _zip(tmp_path / "1.3.5.1.48982.zip", {"EscapeFromTarkov.exe": "MZ"})
    server = _zip(
        tmp_path / "SPT-5.0.0.zip",
        {
            "SPT_Runtime/SPT.Server.exe": "MZ",
            "SPT_Runtime/SPT_Data/Server/configs/http.json": json.dumps(
                {"ip": "127.0.0.1", "port": 6969, "backendIp": "127.0.0.1", "backendPort": 6969}
            ),
        },
    )
    plug = _plug(tmp_path / "Fika.Release.2.2.6.zip", "2.2.6")
    srv = _server(tmp_path / "Fika.Server.Release.2.2.6.zip", "2.2.6")
    result = Deployer(
        DeployConfig(
            mode=Mode.FIKA_HOST,
            client_archive=client,
            server_archive=server,
            target_dir=tmp_path / "EFT",
            lan_ip="192.168.1.45",
            fika_plug=plug,
            fika_server=srv,
            bootstrap_server=False,
            configure_firewall=False,
        ),
        DeployCallbacks(log=lambda m, l="info": None, progress=lambda p, s: None, step=lambda i, s: None),
    ).run()
    assert result.error is None
    assert result.report is not None
    root = result.report.target_dir
    cfg = load_jsonc(root / "SPT" / "user" / "mods" / "fika-server" / "assets" / "configs" / "fika.jsonc")
    assert cfg["server"]["SPT"]["http"]["backendIp"] == "192.168.1.45"
    assert cfg["headless"]["profiles"]["amount"] == 1
    assert cfg["headless"]["scripts"]["generate"] is True
    assert cfg["headless"]["scripts"]["forceIp"] == "https://192.168.1.45:6969"
    assert any("首次运行提醒" in w for w in result.report.warnings)
