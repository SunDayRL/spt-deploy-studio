"""Fika Headless 部署模型、已有目录与取消后续跑回归测试。"""

from __future__ import annotations

import json
import os
import zipfile
from collections.abc import Callable
from pathlib import Path

from spt_deploy_studio.core.archive import merge_tree
from spt_deploy_studio.core.config_patch import HEADLESS_COPY_MARKER, load_jsonc
from spt_deploy_studio.core.deployer import DeployCallbacks, Deployer
from spt_deploy_studio.models import DeployConfig, Mode


def _zip(path: Path, files: dict[str, str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return path


def _client_archive(tmp_path: Path) -> Path:
    return _zip(
        tmp_path / "1.3.5.1.48982.zip",
        {"EscapeFromTarkov.exe": "MZ", "data/chunk.bin": "A" * 1024},
    )


def _game_server_archive(tmp_path: Path) -> Path:
    return _zip(
        tmp_path / "SPT-BLEEDINGEDGEMODS-5.0.0-48982.zip",
        {
            "SPT_Runtime/SPT.Server.exe": "MZ",
            "SPT_Runtime/SPT.Launcher.exe": "MZ",
            "SPT_Runtime/SPT_Data/Server/configs/http.json": json.dumps(
                {
                    "ip": "127.0.0.1",
                    "port": 6969,
                    "backendIp": "127.0.0.1",
                    "backendPort": 6969,
                }
            ),
            "SPT_Runtime/SPT_Data/Server/database/server.json": '{"url": "https://127.0.0.1:6969"}',
        },
    )


def _plug_zip(tmp_path: Path) -> Path:
    return _zip(
        tmp_path / "Fika.Release.3.0.0.zip",
        {"BepInEx/plugins/Fika/Fika.Core.dll": "MZ-FIKA-CORE"},
    )


def _server_zip(tmp_path: Path) -> Path:
    """与官方 Fika.Server.Release.3.0.0.zip 一致：编译 DLL + assets，没有 package.json。"""
    return _zip(
        tmp_path / "Fika.Server.Release.3.0.0.zip",
        {
            "SPT_Runtime/user/mods/fika-server/FikaServer.dll": "MZ-FIKA-SERVER",
            "SPT_Runtime/user/mods/fika-server/FikaShared.dll": "MZ-FIKA-SHARED",
            "SPT_Runtime/user/mods/fika-server/assets/database/locales/server/en.json": "{}",
            "SPT_Runtime/user/mods/fika-server/LICENSE-Fika.md": "license",
        },
    )


def _headless_zip(tmp_path: Path) -> Path:
    """与官方 Fika-Headless Release 一致：只有 BepInEx 插件，不含 Headless Manager。"""
    return _zip(
        tmp_path / "Fika.Headless.2.0.0.zip",
        {
            "BepInEx/plugins/Fika/Fika.Headless.dll": "MZ-FIKA-HEADLESS",
            "BepInEx/plugins/Fika/LICENSE-HEADLESS.md": "license",
        },
    )


def _manager_zip(tmp_path: Path) -> Path:
    return _zip(
        tmp_path / "Fika.Headless.Manager.1.5.1.zip",
        {"FikaHeadlessManager.exe": "MZ-MANAGER", "FikaHeadlessManager-LICENSE.md": "license"},
    )


def _make_existing_root(tmp_path: Path, name: str = "Existing") -> Path:
    root = tmp_path / name / "1.3.5.1.48982"
    files = {
        "EscapeFromTarkov.exe": "MZ",
        "SPT_Runtime/SPT.Server.exe": "MZ",
        "SPT_Runtime/SPT.Launcher.exe": "MZ",
        "SPT_Runtime/SPT_Data/Server/configs/http.json": json.dumps(
            {"ip": "127.0.0.1", "port": 6969, "backendIp": "127.0.0.1", "backendPort": 6969}
        ),
        "SPT_Runtime/SPT_Data/Server/database/server.json": '{"url": "https://127.0.0.1:6969"}',
    }
    for rel, text in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return root


def _host_config(
    tmp_path: Path,
    *,
    existing_root: Path | None = None,
    headless_dir: Path | None = None,
) -> DeployConfig:
    cfg = DeployConfig(
        mode=Mode.FIKA_HOST,
        target_dir=existing_root if existing_root is not None else tmp_path / "EFT",
        lan_ip="192.168.1.45",
        port=6969,
        fika_plug=_plug_zip(tmp_path),
        fika_server=_server_zip(tmp_path),
        fika_headless=_headless_zip(tmp_path),
        fika_manager=_manager_zip(tmp_path),
        headless=True,
        headless_dir=headless_dir,
        bootstrap_server=False,
        configure_firewall=False,
    )
    if existing_root is not None:
        cfg.existing_install = True
    else:
        cfg.client_archive = _client_archive(tmp_path)
        cfg.server_archive = _game_server_archive(tmp_path)
    return cfg


def _local_headless_config(
    tmp_path: Path,
    *,
    existing_root: Path | None = None,
    headless_dir: Path | None = None,
) -> DeployConfig:
    """单机本地 Headless：官方 Local Headless 才需要独立于日常客户端的副本。"""
    cfg = DeployConfig(
        mode=Mode.STANDALONE,
        target_dir=existing_root if existing_root is not None else tmp_path / "EFT-Local",
        fika_local=True,
        local_headless=True,
        fika_plug=_plug_zip(tmp_path),
        fika_server=_server_zip(tmp_path),
        fika_headless=_headless_zip(tmp_path),
        fika_manager=_manager_zip(tmp_path),
        headless_dir=headless_dir,
        bootstrap_server=False,
        configure_firewall=False,
    )
    if existing_root is not None:
        cfg.existing_install = True
    else:
        cfg.client_archive = _client_archive(tmp_path)
        cfg.server_archive = _game_server_archive(tmp_path)
    return cfg


def _run(
    cfg: DeployConfig,
    *,
    logs: list[tuple[str, str]] | None = None,
    steps: list[tuple[int, str]] | None = None,
    progress: Callable[[float, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    confirm: Callable[[str, str], bool] | None = None,
):
    log_sink = logs if logs is not None else []
    step_sink = steps if steps is not None else []
    cb = DeployCallbacks(
        log=lambda msg, level="info": log_sink.append((level, msg)),
        progress=progress or (lambda _p, _s: None),
        step=lambda idx, status: step_sink.append((idx, status)),
        cancel_check=cancel_check or (lambda: False),
        confirm=confirm,
    )
    return Deployer(cfg, cb).run()


def _final_steps(steps: list[tuple[int, str]]) -> dict[int, str]:
    final: dict[int, str] = {}
    for idx, status in steps:
        final[idx] = status
    return final


def test_host_without_headless_plugin_fails_before_creating_copy(tmp_path: Path) -> None:
    cfg = _host_config(tmp_path)
    cfg.fika_headless = None
    cfg.fika_manager = None
    result = _run(cfg)
    assert result.error is not None
    assert "Fika Headless" in result.error
    assert result.report is None
    target = tmp_path / "EFT" / "1.3.5.1.48982"
    assert not (target.parent / (target.name + "-Headless")).exists()
    assert not list(target.rglob("Fika.Headless.dll*"))
    assert (target / "BepInEx/plugins/Fika/Fika.Core.dll").is_file()


def test_host_with_headless_plugin_but_no_manager_fails_before_creating_copy(tmp_path: Path) -> None:
    cfg = _host_config(tmp_path)
    cfg.fika_manager = None
    result = _run(cfg)
    assert result.error is not None
    assert "Fika Headless Manager" in result.error
    target = tmp_path / "EFT" / "1.3.5.1.48982"
    assert not (target.parent / (target.name + "-Headless")).exists()


def test_wrong_package_in_headless_field_rejected_before_extract(tmp_path: Path) -> None:
    cfg = _host_config(tmp_path)
    cfg.fika_headless = cfg.fika_plug
    result = _run(cfg)
    assert result.error is not None
    assert "Fika Headless 字段选错了包" in result.error
    # 预检阶段就失败，没有创建版本目录或解压任何内容
    assert not (tmp_path / "EFT").exists()


def test_existing_install_deploys_fika_and_real_headless_client(tmp_path: Path) -> None:
    root = _make_existing_root(tmp_path)
    cfg = _host_config(tmp_path, existing_root=root)
    logs: list[tuple[str, str]] = []
    steps: list[tuple[int, str]] = []
    result = _run(cfg, logs=logs, steps=steps)
    assert result.error is None, result.error
    assert result.cancelled is False
    report = result.report
    assert report is not None
    assert report.target_dir == root
    headless_dir = root
    sibling_headless = root.parent / (root.name + "-Headless")
    assert report.headless_dir == root
    assert report.headless_ready is True
    assert report.headless_manager == root / "FikaHeadlessManager.exe"
    assert not sibling_headless.exists()
    assert not (root / HEADLESS_COPY_MARKER).exists()

    # Remote Headless 官方方式：Fika Plugin / Server / Headless / Manager 都直接装入该 SPT 目录
    assert (root / "BepInEx/plugins/Fika/Fika.Core.dll").is_file()
    assert (root / "SPT_Runtime/user/mods/fika-server/FikaServer.dll").is_file()
    assert (root / "SPT_Runtime/user/mods/fika-server/FikaShared.dll").is_file()
    assert not (root / "SPT_Runtime/user/mods/fika-server/package.json").exists()
    assert (root / "BepInEx/plugins/Fika/Fika.Headless.dll").is_file()
    assert not (root / "BepInEx/plugins/Fika/Fika.Headless.dll.disabled").exists()
    assert (root / "FikaHeadlessManager.exe").is_file()
    assert (root / "Start_Fika_Server.bat").is_file()
    assert "@echo off" in (root / "Start_Fika_Server.bat").read_text(encoding="utf-8")

    final = _final_steps(steps)
    assert final[1] == "skipped"
    assert final[2] == "skipped"
    assert final[7] == "done"
    assert any("跳过压缩包解压" in msg for _level, msg in logs)

    fika_cfg = root / "SPT_Runtime/user/mods/fika-server/assets/configs/fika.jsonc"
    fika_data = load_jsonc(fika_cfg)
    assert fika_data["headless"]["scripts"]["forceIp"] == "https://192.168.1.45:6969"
    http_cfg = root / "SPT_Runtime/SPT_Data/Server/configs/http.json"
    assert load_jsonc(http_cfg)["backendIp"] == "127.0.0.1"
    report_text = (root / "SPT部署说明.txt").read_text(encoding="utf-8")
    assert "Start_Fika_Server.bat" in report_text
    assert "以管理员身份运行 Fika-Installer.exe" not in report_text
    assert "没有创建 -Headless 副本" in report_text


def test_existing_headless_dir_is_used_and_reused_without_copy(tmp_path: Path) -> None:
    root = _make_existing_root(tmp_path, "MainGame")
    custom_headless = tmp_path / "MyExistingHeadless"
    custom_headless.mkdir()
    (custom_headless / "EscapeFromTarkov.exe").write_bytes(b"MZ")

    first = _run(_host_config(tmp_path, existing_root=root, headless_dir=custom_headless))
    assert first.error is None, first.error
    report = first.report
    assert report is not None
    assert report.headless_dir == custom_headless
    assert report.headless_ready is True
    assert not (root.parent / (root.name + "-Headless")).exists()
    assert (custom_headless / "BepInEx/plugins/Fika/Fika.Core.dll").is_file()
    assert (custom_headless / "BepInEx/plugins/Fika/Fika.Headless.dll").is_file()
    assert (custom_headless / "FikaHeadlessManager.exe").is_file()
    assert (custom_headless / "Start_Fika_Server.bat").is_file()
    assert not (root / "BepInEx/plugins/Fika/Fika.Headless.dll").exists()

    # 再次部署时可以完全不再提供 Fika 组件包：复用已有目录里已安装的 Fika 与 Headless
    second = _run(
        DeployConfig(
            mode=Mode.FIKA_HOST,
            existing_install=True,
            target_dir=root,
            lan_ip="192.168.1.45",
            headless=True,
            headless_dir=custom_headless,
            bootstrap_server=False,
            configure_firewall=False,
        )
    )
    assert second.error is None, second.error
    assert second.report is not None
    assert second.report.headless_dir == custom_headless
    assert second.report.headless_ready is True


def test_host_headless_dir_inside_main_game_dir_is_rejected(tmp_path: Path) -> None:
    root = _make_existing_root(tmp_path)
    bad_dir = root / "HeadlessInside"
    bad_dir.mkdir()
    (bad_dir / "EscapeFromTarkov.exe").write_bytes(b"MZ")
    result = _run(_host_config(tmp_path, existing_root=root, headless_dir=bad_dir))
    assert result.error is not None
    assert "无头客户端目录" in result.error
    assert not (root / "BepInEx/plugins/Fika/Fika.Headless.dll").exists()


def test_host_explicit_headless_dir_same_as_root_is_allowed_without_copy(tmp_path: Path) -> None:
    root = _make_existing_root(tmp_path)
    result = _run(_host_config(tmp_path, existing_root=root, headless_dir=root))
    assert result.error is None, result.error
    report = result.report
    assert report is not None
    assert report.headless_dir == root
    assert report.headless_ready is True
    assert (root / "BepInEx/plugins/Fika/Fika.Headless.dll").is_file()
    assert not (root.parent / (root.name + "-Headless")).exists()


def test_local_headless_requires_independent_directory_from_daily_client(tmp_path: Path) -> None:
    root = _make_existing_root(tmp_path)
    result = _run(_local_headless_config(tmp_path, existing_root=root, headless_dir=root))
    assert result.error is not None
    assert "本地 Headless" in result.error
    assert not (root / "BepInEx/plugins/Fika/Fika.Headless.dll").exists()


def test_existing_install_rejects_directory_without_game_client(tmp_path: Path) -> None:
    empty = tmp_path / "NotAGame"
    empty.mkdir()
    result = _run(
        DeployConfig(
            mode=Mode.FIKA_HOST,
            existing_install=True,
            target_dir=empty,
            lan_ip="192.168.1.45",
            headless=False,
        )
    )
    assert result.error is not None
    assert "EscapeFromTarkov.exe" in result.error


def test_existing_install_uses_selected_directory_directly_and_does_not_guess_child(tmp_path: Path) -> None:
    root = _make_existing_root(tmp_path)
    base_dir = root.parent  # 版本根目录的上一级；工具不应自动下钻或识别
    result = _run(_host_config(tmp_path, existing_root=base_dir))
    assert result.error is not None
    assert "EscapeFromTarkov.exe" in result.error
    assert "版本根目录" in result.error
    assert not (base_dir / "BepInEx").exists()


def test_headless_components_need_headless_enabled(tmp_path: Path) -> None:
    cfg = _host_config(tmp_path)
    cfg.headless = False
    result = _run(cfg)
    assert result.error is not None
    assert "没有启用 Headless" in result.error


def test_cancel_during_headless_copy_returns_cancelled_and_rerun_completes(tmp_path: Path) -> None:
    # 自动创建/补齐副本只属于官方 Local Headless（同一台电脑既玩游戏又开无头）
    cfg = _local_headless_config(tmp_path)
    state = {"cancel": False}
    steps: list[tuple[int, str]] = []

    def on_progress(_pct: float, label: str) -> None:
        if label.startswith("准备无头客户端"):
            state["cancel"] = True

    first = _run(
        cfg,
        steps=steps,
        progress=on_progress,
        cancel_check=lambda: state["cancel"],
    )
    assert first.cancelled is True
    assert first.error is None
    assert first.report is None
    final = _final_steps(steps)
    assert final.get(7) == "cancelled"

    target = tmp_path / "EFT-Local" / "1.3.5.1.48982"
    headless_dir = target.parent / (target.name + "-Headless")
    assert headless_dir.is_dir()
    # 取消后留下的是“未完成”副本：没有完成标记，下次不会把它当作完整副本直接复用
    assert not (headless_dir / HEADLESS_COPY_MARKER).exists()

    second_logs: list[tuple[str, str]] = []
    second = _run(cfg, logs=second_logs)
    assert second.cancelled is False
    assert second.error is None, second.error
    report = second.report
    assert report is not None
    assert report.headless_ready is True
    assert report.headless_dir == headless_dir
    assert (headless_dir / HEADLESS_COPY_MARKER).is_file()
    assert (headless_dir / "BepInEx/plugins/Fika/Fika.Headless.dll").is_file()
    assert (headless_dir / "FikaHeadlessManager.exe").is_file()
    assert any("复用并补齐" in msg for _level, msg in second_logs)


def test_cancel_during_zip_extraction_is_cancelled_not_error_and_can_restart(tmp_path: Path) -> None:
    client = _client_archive(tmp_path)
    server = _game_server_archive(tmp_path)
    cfg = DeployConfig(
        mode=Mode.STANDALONE,
        client_archive=client,
        server_archive=server,
        target_dir=tmp_path / "EFT",
    )
    state = {"cancel": False}
    steps: list[tuple[int, str]] = []

    def on_progress(pct: float, _label: str) -> None:
        if pct > 0:
            state["cancel"] = True

    first = _run(cfg, steps=steps, progress=on_progress, cancel_check=lambda: state["cancel"])
    assert first.cancelled is True
    assert first.error is None
    final = _final_steps(steps)
    assert final.get(1) == "cancelled"

    second = _run(cfg)
    assert second.cancelled is False
    assert second.error is None, second.error
    assert second.report is not None
    target = second.report.target_dir
    assert (target / "EscapeFromTarkov.exe").is_file()
    assert (target / "SPT_Runtime/SPT.Server.exe").is_file()
    assert (target / "SPT部署说明.txt").is_file()


def test_merge_tree_detaches_hardlinked_target_before_overwrite(tmp_path: Path) -> None:
    src = tmp_path / "new"
    dst = tmp_path / "old"
    (src / "plugins").mkdir(parents=True)
    (dst / "plugins").mkdir(parents=True)
    target = dst / "plugins" / "Fika.Core.dll"
    target.write_bytes(b"old")
    linked_view = tmp_path / "main_client_view.dll"
    os.link(target, linked_view)

    (src / "plugins" / "Fika.Core.dll").write_bytes(b"new-fika-core")
    changed = merge_tree(src, dst)
    assert changed == [target]
    assert target.read_bytes() == b"new-fika-core"
    # 硬链接的另一端（主客户端/无头客户端）不应被覆盖
    assert linked_view.read_bytes() == b"old"
    assert target.stat().st_nlink == 1
    assert (dst / "plugins" / "Fika.Core.dll.spt_deploy_bak").read_bytes() == b"old"


def test_reconfigure_only_updates_ip_with_existing_headless_dir(tmp_path: Path) -> None:
    root = _make_existing_root(tmp_path)
    first = _run(_host_config(tmp_path, existing_root=root))
    assert first.error is None, first.error
    assert first.report is not None and first.report.headless_ready
    headless_dir = first.report.headless_dir
    assert headless_dir is not None

    reconfigure = _run(
        DeployConfig(
            mode=Mode.FIKA_HOST,
            target_dir=root,
            lan_ip="192.168.2.50",
            port=6970,
            reconfigure_only=True,
        )
    )
    assert reconfigure.error is None, reconfigure.error
    report = reconfigure.report
    assert report is not None
    assert report.headless_dir == headless_dir
    assert report.headless_ready is True
    fika_cfg = root / "SPT_Runtime/user/mods/fika-server/assets/configs/fika.jsonc"
    assert load_jsonc(fika_cfg)["headless"]["scripts"]["forceIp"] == "https://192.168.2.50:6970"
    http_cfg = root / "SPT_Runtime/SPT_Data/Server/configs/http.json"
    assert load_jsonc(http_cfg)["backendIp"] == "127.0.0.1"
    # SPT 官方 http.json 完全保持原样，不改写端口与监听地址
    assert load_jsonc(http_cfg)["port"] == 6969


def test_reconfigure_only_without_headless_dir_does_not_fail(tmp_path: Path) -> None:
    root = _make_existing_root(tmp_path)
    fika_cfg = root / "SPT_Runtime/user/mods/fika-server/assets/configs/fika.jsonc"
    fika_cfg.parent.mkdir(parents=True, exist_ok=True)
    fika_cfg.write_text('{"headless": {"profiles": {"amount": 1}, "scripts": {"generate": true}}}', encoding="utf-8")
    result = _run(
        DeployConfig(
            mode=Mode.FIKA_HOST,
            target_dir=root,
            lan_ip="192.168.2.50",
            port=6969,
            reconfigure_only=True,
        )
    )
    assert result.error is None, result.error
    assert result.report is not None
    assert result.report.headless_ready is False
    assert load_jsonc(fika_cfg)["headless"]["scripts"]["forceIp"] == "https://192.168.2.50:6969"


def test_legacy_disabled_headless_plugin_in_existing_dir_is_enabled(tmp_path: Path) -> None:
    """兼容旧版：主客户端里只有 Fika.Headless.dll.disabled，显式指定的旧无头目录可直接启用。"""
    root = _make_existing_root(tmp_path)
    fika_files = {
        "BepInEx/plugins/Fika/Fika.Core.dll": b"MZ-FIKA-CORE",
        "BepInEx/plugins/Fika/Fika.Headless.dll.disabled": b"MZ-FIKA-HEADLESS",
    }
    for rel, data in fika_files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    server_pkg = root / "SPT/user/mods/fika-server/package.json"
    server_pkg.parent.mkdir(parents=True, exist_ok=True)
    server_pkg.write_text(json.dumps({"name": "Fika", "version": "3.0.0"}), encoding="utf-8")

    headless_dir = root.parent / (root.name + "-Headless")
    (headless_dir / "BepInEx/plugins/Fika").mkdir(parents=True)
    (headless_dir / "EscapeFromTarkov.exe").write_bytes(b"MZ")
    for rel, data in fika_files.items():
        (headless_dir / rel).write_bytes(data)
    (headless_dir / "FikaHeadlessManager.exe").write_bytes(b"MZ-MANAGER")
    assert not (headless_dir / HEADLESS_COPY_MARKER).exists()

    result = _run(
        DeployConfig(
            mode=Mode.STANDALONE,
            existing_install=True,
            target_dir=root,
            fika_local=True,
            local_headless=True,
            headless_dir=headless_dir,
            bootstrap_server=False,
            configure_firewall=False,
        )
    )
    assert result.error is None, result.error
    report = result.report
    assert report is not None
    assert report.headless_dir == headless_dir
    assert report.headless_ready is True
    # 显式指定的已有无头客户端目录直接复用，不复制、也不要求完成标记
    assert not (headless_dir / HEADLESS_COPY_MARKER).exists()
    assert (headless_dir / "BepInEx/plugins/Fika/Fika.Headless.dll").is_file()
    assert not (headless_dir / "BepInEx/plugins/Fika/Fika.Headless.dll.disabled").exists()
    assert (headless_dir / "Start_Fika_Server.bat").is_file()
    # 主客户端仍保持禁用，没有被误启用
    assert not (root / "BepInEx/plugins/Fika/Fika.Headless.dll").exists()
    assert (root / "BepInEx/plugins/Fika/Fika.Headless.dll.disabled").is_file()


def test_network_host_pauses_for_manual_headless_config_and_rechecks(tmp_path: Path, monkeypatch) -> None:
    """UNC/另一台电脑：不能启动对方电脑的 SPT.Server.exe；确认→检测→未生成再提示→生成后继续。"""
    from spt_deploy_studio.core import deployer as deployer_mod
    from spt_deploy_studio.core import config_patch as config_patch_mod

    monkeypatch.setattr(deployer_mod, "is_network_path", lambda _path: True)
    monkeypatch.setattr(deployer_mod, "unc_host", lambda _path: "192.168.0.106")
    monkeypatch.setattr(config_patch_mod, "is_network_path", lambda _path: True)
    monkeypatch.setattr(config_patch_mod, "unc_host", lambda _path: "192.168.0.106")
    root = _make_existing_root(tmp_path)
    cfg = _host_config(tmp_path, existing_root=root)
    cfg.configure_firewall = True
    cfg.start_server_after = True

    bootstrap_calls: list[object] = []

    def forbidden_bootstrap(*args, **kwargs):
        bootstrap_calls.append((args, kwargs))
        raise AssertionError("网络共享路径不能尝试启动远端的 SPT.Server.exe")

    firewall_calls: list[int] = []
    monkeypatch.setattr(deployer_mod, "bootstrap_server_configs", forbidden_bootstrap)
    monkeypatch.setattr(deployer_mod, "apply_firewall_rule", lambda port, log: firewall_calls.append(port))

    confirm_calls: list[tuple[str, str]] = []
    logs: list[tuple[str, str]] = []

    def confirm(title: str, message: str) -> bool:
        confirm_calls.append((title, message))
        if len(confirm_calls) == 1:
            # 用户太早点“已生成”：文件实际还没生成，工具不能直接放行，必须再次暂停提示
            return True
        if len(confirm_calls) == 2:
            scripts = root / "SPT_Runtime/user/mods/fika-server/assets/scripts/uid777"
            scripts.mkdir(parents=True, exist_ok=True)
            (scripts / "HeadlessConfig.json").write_text(
                json.dumps(
                    {
                        "ProfileId": "uid777",
                        "BackendUrl": "https://192.168.1.45:6969",
                        "StartMinimized": False,
                    }
                ),
                encoding="utf-8",
            )
            # 官方新版不生成 Start_headless_*.ps1，仅凭 HeadlessConfig.json 就应放行
            return True
        raise AssertionError("检测到生成文件后不应再次提示")

    result = _run(cfg, logs=logs, confirm=confirm)
    assert result.error is None, result.error
    assert result.cancelled is False
    assert len(confirm_calls) == 2
    assert "SPT.Server.exe" in confirm_calls[0][1]
    assert "手动" in confirm_calls[0][1]
    assert "Start_headless_*.ps1" not in confirm_calls[0][1]
    assert "FikaHeadlessManager.exe" in confirm_calls[0][1]
    assert "上次确认后仍未检测到" in confirm_calls[1][1]
    assert bootstrap_calls == []
    assert firewall_calls == []

    report = result.report
    assert report is not None
    assert report.headless_dir == root
    assert report.headless_ready is True
    fika_cfg = root / "SPT_Runtime/user/mods/fika-server/assets/configs/fika.jsonc"
    assert load_jsonc(fika_cfg)["headless"]["scripts"]["forceIp"] == "https://192.168.0.106:6969"
    assert load_jsonc(root / "SPT_Runtime/SPT_Data/Server/configs/http.json")["backendIp"] == "127.0.0.1"
    # HeadlessConfig.json 已复制到游戏根目录，与 FikaHeadlessManager.exe 同目录
    assert (root / "HeadlessConfig.json").is_file()
    expected_headless_cfg = {
        "ProfileId": "uid777",
        "BackendUrl": "https://192.168.0.106:6969",
        "StartMinimized": False,
    }
    assert load_jsonc(root / "HeadlessConfig.json") == expected_headless_cfg
    assert load_jsonc(root / "SPT_Runtime/user/mods/fika-server/assets/scripts/uid777/HeadlessConfig.json") == expected_headless_cfg
    assert report.lan_ip == "192.168.0.106"
    assert 'set "BACKEND=https://192.168.0.106:6969"' in (root / "Start_Fika_Server.bat").read_text(encoding="utf-8")
    assert not list(root.rglob("Start_headless_*.ps1"))
    assert any("网络共享" in msg for _level, msg in logs)
    assert any("已检测到" in msg for _level, msg in logs)
    assert any("手动" in msg and "防火墙" in msg for _level, msg in logs)
    assert any("不自动启动 SPT.Server.exe" in msg for _level, msg in logs)


def test_network_host_declining_manual_generation_returns_cancelled(tmp_path: Path, monkeypatch) -> None:
    from spt_deploy_studio.core import deployer as deployer_mod

    monkeypatch.setattr(deployer_mod, "is_network_path", lambda _path: True)
    root = _make_existing_root(tmp_path)
    cfg = _host_config(tmp_path, existing_root=root)

    def forbidden_bootstrap(*args, **kwargs):
        raise AssertionError("网络共享路径不能尝试启动远端的 SPT.Server.exe")

    monkeypatch.setattr(deployer_mod, "bootstrap_server_configs", forbidden_bootstrap)
    confirm_calls: list[str] = []
    result = _run(cfg, confirm=lambda _title, message: confirm_calls.append(message) or False)
    assert result.cancelled is True
    assert result.error is None
    assert result.report is None
    assert len(confirm_calls) == 1


def test_server_bootstrap_refuses_network_path(tmp_path: Path, monkeypatch) -> None:
    from spt_deploy_studio.core import server_bootstrap as sb

    monkeypatch.setattr(sb, "is_network_path", lambda _path: True)
    monkeypatch.setattr(
        sb.subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(AssertionError("不应启动进程"))
    )
    result = sb.bootstrap_server_configs(tmp_path, log=lambda *_args: None)
    assert result.ok is False
    assert "网络共享" in result.message


def test_repeat_existing_install_skips_fika_components_but_still_fixes_configs(
    tmp_path: Path, monkeypatch
) -> None:
    from spt_deploy_studio.core import deployer as deployer_mod
    from spt_deploy_studio.core.deploy_state import STATE_FILENAME

    root = _make_existing_root(tmp_path)
    cfg = _host_config(tmp_path, existing_root=root)
    first = _run(cfg)
    assert first.error is None, first.error
    state_file = root / STATE_FILENAME
    assert state_file.is_file()
    state = json.loads(state_file.read_text(encoding="utf-8"))
    assert {"plug", "server", "headless", "manager"} <= set(state["components"])

    # 模拟用户上次改坏配置：强制 forceIp / backendIp 出错
    fika_cfg = root / "SPT_Runtime/user/mods/fika-server/assets/configs/fika.jsonc"
    broken = load_jsonc(fika_cfg)
    broken["headless"]["scripts"]["forceIp"] = "https://broken:9999"
    fika_cfg.write_text(json.dumps(broken), encoding="utf-8")
    http_cfg = root / "SPT_Runtime/SPT_Data/Server/configs/http.json"
    broken_http = load_jsonc(http_cfg)
    broken_http["backendIp"] = "127.0.0.1"
    http_cfg.write_text(json.dumps(broken_http), encoding="utf-8")

    install_calls: list[object] = []

    def forbidden_install(*args, **kwargs):
        install_calls.append((args, kwargs))
        raise AssertionError("压缩包与目标文件均未变化的 Fika 组件不应重新解压/安装")

    monkeypatch.setattr(deployer_mod, "install_fika_component", forbidden_install)
    logs: list[tuple[str, str]] = []
    second = _run(cfg, logs=logs)
    assert second.error is None, second.error
    assert install_calls == []
    skip_logs = [msg for _level, msg in logs if "跳过重新解压/覆盖" in msg]
    assert len(skip_logs) == 4  # plug + server + headless + manager
    assert load_jsonc(fika_cfg)["headless"]["scripts"]["forceIp"] == "https://192.168.1.45:6969"
    assert load_jsonc(http_cfg)["backendIp"] == "127.0.0.1"
    assert second.report is not None and second.report.headless_ready is True


def test_repeat_archive_deploy_skips_extraction_and_fika_reinstall(tmp_path: Path, monkeypatch) -> None:
    from spt_deploy_studio.core import deployer as deployer_mod
    from spt_deploy_studio.core.deploy_state import STATE_FILENAME

    cfg = _host_config(tmp_path)
    first = _run(cfg)
    assert first.error is None, first.error
    assert first.report is not None
    target = first.report.target_dir
    state = json.loads((target / STATE_FILENAME).read_text(encoding="utf-8"))
    assert {"client", "server"} <= set(state["archives"])
    assert {"plug", "server", "headless", "manager"} <= set(state["components"])

    def forbidden(*args, **kwargs):
        raise AssertionError("已成功解压/安装且校验通过的内容不应重新解压或覆盖")

    monkeypatch.setattr(deployer_mod, "extract_archive", forbidden)
    monkeypatch.setattr(deployer_mod, "install_fika_component", forbidden)
    logs: list[tuple[str, str]] = []
    steps: list[tuple[int, str]] = []
    second = _run(cfg, logs=logs, steps=steps)
    assert second.error is None, second.error
    assert second.report is not None and second.report.headless_ready is True
    final = _final_steps(steps)
    assert final[1] == "skipped"
    assert final[2] == "skipped"
    messages = [msg for _level, msg in logs]
    assert sum("跳过重复解压" in msg for msg in messages) == 2
    assert sum("跳过重新解压/覆盖" in msg for msg in messages) == 4


def test_deploy_state_cache_invalidates_when_archive_or_installed_file_changes(tmp_path: Path) -> None:
    from spt_deploy_studio.core.deploy_state import (
        STATE_FILENAME,
        is_component_installed,
        record_component_installed,
    )

    archive = _zip(
        tmp_path / "Fika.Release.3.0.0.zip",
        {"BepInEx/plugins/Fika/Fika.Core.dll": "core-v1"},
    )
    target = tmp_path / "target"
    plugin = target / "BepInEx/plugins/Fika/Fika.Core.dll"
    plugin.parent.mkdir(parents=True)
    plugin.write_bytes(b"core-v1")
    assert is_component_installed(target, "plug", archive) is False

    record_component_installed(target, "plug", archive, [plugin])
    assert (target / STATE_FILENAME).is_file()
    assert is_component_installed(target, "plug", archive) is True

    # 目标文件被删除/改坏 -> 缓存失效
    plugin.write_bytes(b"core-v1-changed")
    assert is_component_installed(target, "plug", archive) is False
    plugin.write_bytes(b"core-v1")
    assert is_component_installed(target, "plug", archive) is True
    plugin.unlink()
    assert is_component_installed(target, "plug", archive) is False
    plugin.write_bytes(b"core-v1")

    # 换了压缩包内容（同名同路径但内容不同）-> 缓存失效
    _zip(archive, {"BepInEx/plugins/Fika/Fika.Core.dll": "core-v2-new-content"})
    assert is_component_installed(target, "plug", archive) is False
