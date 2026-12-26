"""配置补丁与路径安全测试。"""

from __future__ import annotations

import json
from pathlib import Path

from spt_deploy_studio.core.archive import _safe_target
from spt_deploy_studio.core.config_patch import (
    effective_backend_ip,
    build_headless_start_script,
    configure_headless,
    load_jsonc,
    patch_fika_core_cfg,
    patch_server_for_lan,
    strip_jsonc_comments,
)
from spt_deploy_studio.core.environment import is_ascii_path, is_valid_ipv4
from spt_deploy_studio.core.paths import is_network_path, resolve_target_dir, unc_host


def test_strip_jsonc_comments_keeps_string_content() -> None:
    text = '''
    {
        // 注释 "不是字符串"
        "url": "https://127.0.0.1:6969", /* 行内注释 */
        "enable": true,
    }
    '''
    data = json.loads(strip_jsonc_comments(text))
    assert data == {"url": "https://127.0.0.1:6969", "enable": True}


def test_patch_server_for_lan(tmp_path: Path) -> None:
    http = tmp_path / "SPT_Data" / "Server" / "configs" / "http.json"
    http.parent.mkdir(parents=True)
    http.write_text(json.dumps({"ip": "127.0.0.1", "port": 6969, "backendIp": "127.0.0.1", "backendPort": 6969}), encoding="utf-8")

    db = tmp_path / "SPT_Data" / "Server" / "database" / "server.json"
    db.parent.mkdir(parents=True)
    db.write_text('{"backend": "https://127.0.0.1:6969"}', encoding="utf-8")

    fika = tmp_path / "SPT" / "user" / "mods" / "fika-server" / "assets" / "configs" / "fika.jsonc"
    fika.parent.mkdir(parents=True)
    fika.write_text('{\n  // Fika 配置\n  "headless": {"profiles": {"amount": 0}, "scripts": {"generate": false, "forceIp": "https://127.0.0.1:6969"}}\n}', encoding="utf-8")

    logs: list[str] = []
    patched = patch_server_for_lan(tmp_path, "192.168.1.45", 6969, lambda msg, level="info": logs.append(msg))
    assert len(patched) == 1
    assert load_jsonc(http)["backendIp"] == "127.0.0.1"  # SPT 官方 http.json 一概不涉及
    assert load_jsonc(http)["ip"] == "127.0.0.1"
    # SPT 5.x 会校验 database/server.json 哈希，绝不能改写它
    assert db.read_text(encoding="utf-8") == '{"backend": "https://127.0.0.1:6969"}'
    assert not db.with_name(db.name + ".spt_deploy_bak").exists()
    fika_data = load_jsonc(fika)
    assert fika_data["headless"]["scripts"]["forceIp"] == "https://192.168.1.45:6969"
    assert fika_data["server"]["SPT"]["http"]["ip"] == "192.168.1.45"
    assert fika_data["server"]["SPT"]["http"]["backendIp"] == "192.168.1.45"
    assert fika_data["headless"]["profiles"]["amount"] == 1
    assert not (http.with_name(http.name + ".spt_deploy_bak")).exists()
    assert (fika.with_name(fika.name + ".spt_deploy_bak")).is_file()


def test_patch_server_for_lan_restores_old_modified_database_server_json(tmp_path: Path) -> None:
    """旧版本误改 database/server.json 时，重新部署应自动从 .spt_deploy_bak 还原。"""
    original = '{"backend": "https://127.0.0.1:6969"}'
    db = tmp_path / "SPT_Runtime" / "SPT_Data" / "Server" / "database" / "server.json"
    db.parent.mkdir(parents=True)
    db.write_text(original, encoding="utf-8")
    backup = db.with_name(db.name + ".spt_deploy_bak")
    backup.write_text(original, encoding="utf-8")
    db.write_text('{"backend": "https://192.168.1.45:6969"}', encoding="utf-8")

    logs: list[str] = []
    patched = patch_server_for_lan(tmp_path, "192.168.1.45", 6969, lambda msg, level="info": logs.append(msg))
    assert db in patched
    assert db.read_text(encoding="utf-8") == original
    assert any("已还原" in line for line in logs)


def test_patch_fika_core_cfg_force_ip(tmp_path: Path) -> None:
    cfg = tmp_path / "BepInEx" / "config" / "com.fika.core.cfg"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("[Network]\nForceIP = \nPort = 25565\n", encoding="utf-8")
    patched = patch_fika_core_cfg(tmp_path, "192.168.1.45", lambda _m, _l="info": None)
    assert patched == [cfg]
    assert "ForceIP = 192.168.1.45" in cfg.read_text(encoding="utf-8")

    # 没有 ForceIP 项时追加到 [Network] 段
    cfg.write_text("[Network]\nPort = 25565\n", encoding="utf-8")
    patch_fika_core_cfg(tmp_path, "192.168.1.45", lambda _m, _l="info": None)
    assert "ForceIP = 192.168.1.45" in cfg.read_text(encoding="utf-8")


def test_safe_target_rejects_traversal() -> None:
    dest = Path("E:/EFT")
    assert _safe_target(dest, "BepInEx/plugins/fika/Fika.Core.dll") == dest / "BepInEx/plugins/fika/Fika.Core.dll"
    for bad in ("../evil.txt", "/etc/passwd", "C:/Windows/win.ini"):
        try:
            _safe_target(dest, bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"应拒绝非法路径：{bad}")


def test_resolve_target_dir_uses_client_archive_stem() -> None:
    assert resolve_target_dir(Path(r"C:\EFT"), Path(r"D:\dl\1.3.5.1.48982.zip")) == Path(
        r"C:\EFT\1.3.5.1.48982"
    )
    assert resolve_target_dir(Path(r"C:\EFT"), Path(r"D:\dl\client:beta.7z")) == Path(
        r"C:\EFT\client_beta"
    )
    assert resolve_target_dir(Path(r"C:\EFT"), None) == Path(r"C:\EFT")


def test_path_and_ip_validation() -> None:
    assert is_ascii_path(r"E:\EFT")
    assert not is_ascii_path(r"E:\逃离塔科夫")
    assert is_valid_ipv4("192.168.1.45")
    assert not is_valid_ipv4("127.0.0.1")
    assert not is_valid_ipv4("999.1.1.1")


def test_is_network_path_detects_unc_paths() -> None:
    assert is_network_path(r"\\192.168.0.106\eft_server\Client.1.3.5.1.48982")
    assert is_network_path("//server/share/Client")
    assert not is_network_path(r"C:\EFT\Client")
    assert not is_network_path("relative/path")
    assert not is_network_path(None)


def test_unc_host_extracts_server_address() -> None:
    assert unc_host(r"\\192.168.0.106\eft_server\Client.1.3.5.1.48982") == "192.168.0.106"
    assert unc_host("//RL-NAS/eft_server/Client") == "RL-NAS"
    assert unc_host(r"C:\EFT\Client") is None
    assert unc_host(None) is None


def test_patch_server_for_lan_never_writes_local_ip_for_network_target(tmp_path: Path, monkeypatch) -> None:
    """网络共享目标即使传入客户端本机 IP，也必须强制换算成 UNC 服务端 IP。"""
    from spt_deploy_studio.core import config_patch as cp

    monkeypatch.setattr(cp, "is_network_path", lambda _path: True)
    monkeypatch.setattr(cp, "unc_host", lambda _path: "192.168.0.106")
    assert effective_backend_ip(r"\\192.168.0.106\eft_server", "192.168.0.101") == "192.168.0.106"

    http = tmp_path / "SPT_Runtime" / "SPT_Data" / "configs" / "http.json"
    http.parent.mkdir(parents=True)
    http.write_text(json.dumps({"ip": "127.0.0.1", "backendIp": "192.168.0.101"}), encoding="utf-8")
    fika = tmp_path / "SPT_Runtime" / "user" / "mods" / "fika-server" / "assets" / "configs" / "fika.jsonc"
    fika.parent.mkdir(parents=True)
    fika.write_text(
        json.dumps(
            {
                "server": {"SPT": {"http": {"backendIp": "192.168.0.101"}}},
                "headless": {"scripts": {"forceIp": "https://192.168.0.101:6969"}},
            }
        ),
        encoding="utf-8",
    )

    logs: list[str] = []
    cp.patch_server_for_lan(tmp_path, "192.168.0.101", 6969, lambda msg, level="info": logs.append(msg))
    assert load_jsonc(http)["backendIp"] == "192.168.0.101"  # http.json 一概不涉及
    fika_data = load_jsonc(fika)
    assert fika_data["server"]["SPT"]["http"]["backendIp"] == "192.168.0.106"
    assert fika_data["headless"]["scripts"]["forceIp"] == "https://192.168.0.106:6969"


def test_build_headless_start_script_uses_relative_paths_and_full_startup_order(tmp_path: Path) -> None:
    for server_rel, server_dir_rel, expected_dir in (
        ("SPT/SPT.Server.exe", "SPT", "%GAME_DIR%\\SPT"),
        ("SPT_Runtime/SPT.Server.exe", "SPT_Runtime", "%GAME_DIR%\\SPT_Runtime"),
    ):
        server_exe = tmp_path / server_rel
        server_exe.parent.mkdir(parents=True, exist_ok=True)
        server_exe.write_bytes(b"MZ")
        manager = tmp_path / "FikaHeadlessManager.exe"
        manager.write_bytes(b"MZ")
        (tmp_path / "HeadlessConfig.json").write_text("{}", encoding="utf-8")

        script = build_headless_start_script(
            tmp_path, manager, server_exe=server_exe, ip="192.168.0.101", port=6969
        )
        assert '@echo off' in script
        assert 'set "GAME_DIR=%~dp0"' in script
        assert "y.vbs" not in script
        assert "C:\\EFT_SERVER" not in script
        assert "taskkill /f /im SPT.Server.exe" in script
        assert "taskkill /f /im FikaHeadlessManager.exe" in script
        assert "taskkill /f /im EscapeFromTarkov.exe" in script
        assert f'set "SERVER_DIR={expected_dir}"' in script
        assert f'set "SERVER_EXE=%GAME_DIR%\\{server_dir_rel}\\SPT.Server.exe"' in script
        assert 'start "SPT.Server" /d "%SERVER_DIR%" "%SERVER_EXE%"' in script
        assert "timeout /t %WAIT_SECONDS% /nobreak >nul" in script
        assert 'if not exist "%GAME_DIR%\\HeadlessConfig.json"' in script
        assert 'start "FikaHeadlessManager" /d "%GAME_DIR%" "%MANAGER_EXE%"' in script
        assert 'set "BACKEND=https://192.168.0.101:6969"' in script
        assert script.index("taskkill") < script.index('start "SPT.Server"') < script.index(
            "timeout /t"
        ) < script.index('start "FikaHeadlessManager"')


def test_configure_headless_uses_server_bat_and_removes_legacy_generated_bat(tmp_path: Path) -> None:
    from spt_deploy_studio.constants import FIKA_SERVER_SCRIPT_MARKER

    manager = tmp_path / "FikaHeadlessManager.exe"
    manager.write_bytes(b"MZ")
    (tmp_path / "HeadlessConfig.json").write_text("{}", encoding="utf-8")
    legacy = tmp_path / "Start_Headless.bat"
    legacy.write_text(f"@echo off\r\n:: {FIKA_SERVER_SCRIPT_MARKER}\r\n", encoding="utf-8")

    logs: list[str] = []
    patched = configure_headless(
        tmp_path, "192.168.0.101", 6969, headless_in_root=True,
        log=lambda msg, level="info": logs.append(msg),
    )
    new_bat = tmp_path / "Start_Fika_Server.bat"
    assert new_bat in patched
    assert new_bat.is_file()
    assert FIKA_SERVER_SCRIPT_MARKER in new_bat.read_text(encoding="utf-8")
    assert not legacy.exists()
    assert any("已移除旧版启动脚本" in line for line in logs)


def test_configure_headless_keeps_user_defined_legacy_bat(tmp_path: Path) -> None:
    manager = tmp_path / "FikaHeadlessManager.exe"
    manager.write_bytes(b"MZ")
    (tmp_path / "HeadlessConfig.json").write_text("{}", encoding="utf-8")
    legacy = tmp_path / "Start_Headless.bat"
    legacy.write_text("@echo off\r\necho my custom script\r\n", encoding="utf-8")

    logs: list[str] = []
    configure_headless(
        tmp_path, "192.168.0.101", 6969, headless_in_root=True,
        log=lambda msg, level="info": logs.append(msg),
    )
    assert (tmp_path / "Start_Fika_Server.bat").is_file()
    assert legacy.is_file()
    assert any("非本工具生成" in line for line in logs)
