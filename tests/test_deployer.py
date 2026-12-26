"""端到端部署流程测试（合成小型归档）。"""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from spt_deploy_studio.core.deployer import DeployCallbacks, Deployer
from spt_deploy_studio.models import DeployConfig, DeployReport, Mode


def _make_zip(path: Path, files: dict[str, str]) -> Path:
    with zipfile.ZipFile(path, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return path


def _fixtures(tmp_path: Path) -> tuple[Path, Path]:
    client = _make_zip(
        tmp_path / "1.3.5.1.48982.zip",
        {
            "EscapeFromTarkov.exe": "MZ",
            "BepInEx/plugins/fika/Fika.Core.dll": "old-dll",
        },
    )
    server = _make_zip(
        tmp_path / "SPT-BLEEDINGEDGEMODS-5.0.0-48982.zip",
        {
            "SPT_Runtime/SPT.Server.exe": "MZ",
            "SPT_Runtime/SPT.Launcher.exe": "MZ",
            "SPT_Runtime/SPT_Data/Server/configs/http.json": json.dumps(
                {"ip": "127.0.0.1", "port": 6969, "backendIp": "127.0.0.1", "backendPort": 6969}
            ),
            "SPT_Runtime/SPT_Data/Server/database/server.json": '{"url": "https://127.0.0.1:6969"}',
            "SPT/user/mods/fika-server/assets/configs/fika.jsonc": '{\n  // config\n  "headless": {"profiles": {"amount": 0}, "scripts": {"generate": false, "forceIp": "https://127.0.0.1:6969"}}\n}',
            "SPT/user/mods/fika-server/assets/scripts/uid123/HeadlessConfig.json": '{"profileId": "uid123"}',
            "SPT/user/mods/fika-server/assets/scripts/uid123/Start_headless_uid123.ps1": '$BackendUrl = "https://127.0.0.1:6969"\n',
            "SPT/user/launcher/config.json": '{"backendUrl": "https://127.0.0.1:6969"}',
        },
    )
    return client, server


def _run(cfg: DeployConfig) -> tuple[DeployReport | None, str | None, list[str]]:
    logs: list[str] = []
    cb = DeployCallbacks(
        log=lambda msg, level="info": logs.append(msg),
        progress=lambda _p, _s: None,
        step=lambda _i, _s: None,
    )
    result = Deployer(cfg, cb).run()
    return result.report, result.error, logs


def test_standalone_deploy_uses_version_subdir(tmp_path: Path) -> None:
    client, server = _fixtures(tmp_path)
    base = tmp_path / "EFT"
    report, err, _logs = _run(
        DeployConfig(
            mode=Mode.STANDALONE,
            client_archive=client,
            server_archive=server,
            target_dir=base,
        )
    )
    assert err is None
    assert report is not None
    deployed = base / "1.3.5.1.48982"
    assert report.target_dir == deployed
    assert report.client_exe == deployed / "EscapeFromTarkov.exe"
    assert report.server_exe == deployed / "SPT_Runtime" / "SPT.Server.exe"
    assert (deployed / "SPT部署说明.txt").is_file()


def test_fika_host_deploy(tmp_path: Path) -> None:
    client, server = _fixtures(tmp_path)
    target = tmp_path / "EFT-Headless" / "1.3.5.1.48982"
    fix = tmp_path / "Fika.Core.dll"
    fix.write_bytes(b"fixed-dll")
    fika_pack = _make_zip(
        tmp_path / "Fika.3.0.0.zip",
        {
            "BepInEx/plugins/fika/Fika.Core.dll": "fika-core",
            "BepInEx/plugins/fika/Fika.Headless.dll": "fika-headless",
            "FikaHeadlessManager.exe": "MZ",
        },
    )
    report, err, _logs = _run(
        DeployConfig(
            mode=Mode.FIKA_HOST,
            client_archive=client,
            server_archive=server,
            target_dir=target.parent,
            lan_ip="192.168.1.45",
            port=6969,
            fika_pack=fika_pack,
            headless=True,
            bootstrap_server=False,
            configure_firewall=False,
        )
    )
    assert err is None
    assert report is not None
    assert report.target_dir == target
    assert (target / "BepInEx" / "plugins" / "fika" / "Fika.Core.dll").is_file()
    assert (target / "HeadlessConfig.json").is_file()
    http = target / "SPT_Runtime" / "SPT_Data" / "Server" / "configs" / "http.json"
    assert json.loads(http.read_text(encoding="utf-8"))["backendIp"] == "127.0.0.1"
    assert "192.168.1.45" in (target / "SPT部署说明.txt").read_text(encoding="utf-8")

    # Remote Headless（官方 PC A 方式）：Headless 直接装入当前 SPT 目录，不再创建 -Headless 副本
    assert report.headless_dir == target
    assert report.headless_ready is True
    sibling = target.parent / (target.name + "-Headless")
    assert not sibling.exists()
    assert (target / "BepInEx" / "plugins" / "fika" / "Fika.Headless.dll").is_file()
    assert not (target / "BepInEx" / "plugins" / "fika" / "Fika.Headless.dll.disabled").exists()
    assert (target / "FikaHeadlessManager.exe").is_file()
    assert (target / "Start_Fika_Server.bat").is_file()
    assert (target / "HeadlessConfig.json").is_file()
    fika_cfg = target / "SPT" / "user" / "mods" / "fika-server" / "assets" / "configs" / "fika.jsonc"
    from spt_deploy_studio.core.config_patch import load_jsonc
    fika_data = load_jsonc(fika_cfg)
    assert fika_data["headless"]["scripts"]["forceIp"] == "https://192.168.1.45:6969"
    assert fika_data["headless"]["profiles"]["amount"] == 1
    assert fika_data["headless"]["profiles"]["aliases"].get("uid123") == "Headless-1"
    ps1 = target / "SPT" / "user" / "mods" / "fika-server" / "assets" / "scripts" / "uid123" / "Start_headless_uid123.ps1"
    assert "https://192.168.1.45:6969" in ps1.read_text(encoding="utf-8")


def test_standalone_local_fika_headless(tmp_path: Path) -> None:
    client, server = _fixtures(tmp_path)
    fika_pack = _make_zip(
        tmp_path / "Fika.3.0.0.zip",
        {
            "BepInEx/plugins/fika/Fika.Core.dll": "fika-core",
            "BepInEx/plugins/fika/Fika.Headless.dll": "fika-headless",
            "FikaHeadlessManager.exe": "MZ",
        },
    )
    report, err, _logs = _run(
        DeployConfig(
            mode=Mode.STANDALONE,
            client_archive=client,
            server_archive=server,
            target_dir=tmp_path / "EFT",
            fika_local=True,
            local_headless=True,
            fika_pack=fika_pack,
            headless_copy=True,
        )
    )
    assert err is None
    assert report is not None
    assert report.headless_dir is not None
    fika_cfg = report.target_dir / "SPT" / "user" / "mods" / "fika-server" / "assets" / "configs" / "fika.jsonc"
    from spt_deploy_studio.core.config_patch import load_jsonc
    assert load_jsonc(fika_cfg)["headless"]["scripts"]["forceIp"].startswith("https://")
    assert load_jsonc(fika_cfg)["headless"]["scripts"]["forceIp"].endswith(":6969")


def test_fika_client_without_pack_warns(tmp_path: Path) -> None:
    client = _make_zip(tmp_path / "1.3.5.1.48982.zip", {"EscapeFromTarkov.exe": "MZ"})
    report, err, _logs = _run(
        DeployConfig(
            mode=Mode.FIKA_CLIENT,
            client_archive=client,
            target_dir=tmp_path / "EFT-Client",
            lan_ip="192.168.1.45",
        )
    )
    assert err is None
    assert report is not None
    assert any("Fika.Core.dll" in w for w in report.warnings)


def test_fika_client_deploy(tmp_path: Path) -> None:
    client, server = _fixtures(tmp_path)
    target = tmp_path / "EFT-Client" / "1.3.5.1.48982"
    report, err, _logs = _run(
        DeployConfig(
            mode=Mode.FIKA_CLIENT,
            client_archive=client,
            server_archive=server,
            target_dir=target.parent,
            lan_ip="192.168.1.45",
        )
    )
    assert err is None
    assert report is not None
    assert report.target_dir == target
    assert "127.0.0.1" in (target / "SPT" / "user" / "launcher" / "config.json").read_text(encoding="utf-8")  # 客户端不再设置 IP


def test_fika_client_auto_registers_launcher_server(tmp_path: Path) -> None:
    client, server = _fixtures(tmp_path)
    target = tmp_path / "EFT-Client" / "1.3.5.1.48982"
    launcher_settings = target / "SPT_Runtime" / "user" / "Launcher" / "LauncherSettings.json"
    launcher_settings.parent.mkdir(parents=True, exist_ok=True)
    launcher_settings.write_text(json.dumps({"Servers": [], "FirstRun": False}), encoding="utf-8")

    report, err, logs = _run(
        DeployConfig(
            mode=Mode.FIKA_CLIENT,
            client_archive=client,
            server_archive=server,
            target_dir=target.parent,
            lan_ip="192.168.1.45",
        )
    )
    assert err is None
    assert report is not None
    data = json.loads(launcher_settings.read_text(encoding="utf-8"))
    assert data["FirstRun"] is False
    assert len(data["Servers"]) == 1
    assert data["Servers"][0]["IpAddress"] == "192.168.1.45:6969"
    assert data["Servers"][0]["Name"] == "Fika Server"
    assert data["Servers"][0]["Locked"] is False
    assert any("Fika Server" in line for line in logs)

    # 幂等：重复部署不会重复添加
    report2, err2, _ = _run(
        DeployConfig(
            mode=Mode.FIKA_CLIENT,
            client_archive=client,
            server_archive=server,
            target_dir=target.parent,
            lan_ip="192.168.1.45",
        )
    )
    assert err2 is None
    assert len(json.loads(launcher_settings.read_text(encoding="utf-8"))["Servers"]) == 1


def test_fika_client_without_server_ip_is_rejected(tmp_path: Path) -> None:
    client, server = _fixtures(tmp_path)
    _report, err, _logs = _run(
        DeployConfig(
            mode=Mode.FIKA_CLIENT,
            client_archive=client,
            server_archive=server,
            target_dir=tmp_path / "EFT-Client",
        )
    )
    assert err is not None and "服务端 IP" in err
