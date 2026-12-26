"""主窗口离屏回归：取消二次确认、取消后恢复、已有目录模式收集配置。"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QSettings  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication, QCheckBox  # noqa: E402

from spt_deploy_studio.models import DeployConfig  # noqa: E402

RECONFIRM_TEXT = "确认取消部署"


class _FakeWorker:
    def __init__(self) -> None:
        self.running = True
        self.cancelled = False
        self.deleted = False

    def isRunning(self) -> bool:
        return self.running

    def cancel(self) -> None:
        self.cancelled = True

    def deleteLater(self) -> None:
        self.deleted = True


class _FakeCloseEvent:
    def __init__(self) -> None:
        self.ignored = False

    def ignore(self) -> None:
        self.ignored = True


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _make_window(qapp, tmp_path: Path, monkeypatch):
    import spt_deploy_studio.ui.main_window as mw

    settings_file = tmp_path / "test_settings.ini"
    monkeypatch.setattr(
        mw,
        "QSettings",
        lambda *_args, **_kwargs: QSettings(str(settings_file), QSettings.Format.IniFormat),
    )
    window = mw.MainWindow()
    return window


def test_cancel_needs_confirmation_then_retry_button_recovers(qapp, tmp_path: Path, monkeypatch) -> None:
    window = _make_window(qapp, tmp_path, monkeypatch)
    try:
        window.pages.setCurrentIndex(0)
        window._refresh_action_controls()
        worker = _FakeWorker()
        window.worker = worker  # type: ignore[assignment]
        window.start_btn.setEnabled(False)
        window.cancel_btn.setEnabled(True)

        # 第一次点取消，用户选“否”：部署继续，取消按钮仍可用
        window._confirm_cancel = lambda: False  # type: ignore[method-assign]
        window._on_cancel()
        assert worker.cancelled is False
        assert window.worker is worker
        assert window.cancel_btn.isEnabled()
        assert window.start_btn.isEnabled() is False

        # 第二次点取消，用户选“是”：真正取消，但线程未结束前开始按钮保持禁用
        window._confirm_cancel = lambda: True  # type: ignore[method-assign]
        window._on_cancel()
        assert worker.cancelled is True
        assert window.cancel_btn.isEnabled() is False
        assert window.start_btn.isEnabled() is False
        assert window.worker is worker

        # 线程真正退出后：worker 清空、开始按钮恢复，可以再次部署继续
        worker.running = False
        window._on_worker_thread_finished(worker)  # type: ignore[arg-type]
        assert window.worker is None
        assert window.start_btn.isEnabled() is True
        assert worker.deleted is True
    finally:
        window.worker = None
        window.close()


def test_cancelled_result_keeps_worker_until_thread_finishes(qapp, tmp_path: Path, monkeypatch) -> None:
    from spt_deploy_studio.core.deployer import DeployResult

    window = _make_window(qapp, tmp_path, monkeypatch)
    try:
        window.pages.setCurrentIndex(0)
        worker = _FakeWorker()
        window.worker = worker  # type: ignore[assignment]
        window.start_btn.setEnabled(False)
        window.cancel_btn.setEnabled(True)
        window._on_finished(DeployResult(cancelled=True))
        assert "已取消" in window.progress_label.text()
        assert "开始部署" in window.progress_label.text()
        assert window.worker is worker
        assert window.start_btn.isEnabled() is False
        assert window.cancel_btn.isEnabled() is False
        worker.running = False
        window._on_worker_thread_finished(worker)  # type: ignore[arg-type]
        assert window.worker is None
        assert window.start_btn.isEnabled() is True
    finally:
        window.worker = None
        window.close()


def test_existing_directory_mode_collects_config_and_hides_archive_fields(
    qapp, tmp_path: Path, monkeypatch
) -> None:
    window = _make_window(qapp, tmp_path, monkeypatch)
    try:
        window.pages.setCurrentIndex(1)
        window.role_headless_btn.setChecked(True)
        window.role_host_btn.setChecked(True)
        window._on_fika_role_changed(1)
        game_root = tmp_path / "1.3.5.1.48982"
        game_root.mkdir()
        (game_root / "EscapeFromTarkov.exe").write_bytes(b"MZ")
        headless_dir = tmp_path / "ExistingHeadless"
        headless_dir.mkdir()
        (headless_dir / "EscapeFromTarkov.exe").write_bytes(b"MZ")
        fake_archive = tmp_path / "stale-client.zip"
        fake_archive.write_bytes(b"not a zip")

        window.c_host.set_value(fake_archive)
        window.existing_checkboxes["host"].setChecked(True)
        window.t_host.set_value(game_root)
        window.ip_host.setEditText("192.168.1.45")
        window.opt_host.findChild(QCheckBox, "headless_host").setChecked(True)
        window.headless_dir_host.set_value(headless_dir)

        assert window.c_host.isHidden() is True
        assert window.s_host.isHidden() is True
        assert "已有 SPT 游戏目录" in window.t_host.title_label.text()
        cfg = window._collect_config()
        assert cfg.mode == "fika_host"
        assert cfg.existing_install is True
        assert cfg.client_archive is None
        assert cfg.server_archive is None
        assert cfg.target_dir == game_root
        assert cfg.headless is True
        assert cfg.headless_dir == headless_dir

        # 切回压缩包模式后归档字段恢复可用
        window.existing_checkboxes["host"].setChecked(False)
        assert window.c_host.isHidden() is False
        cfg2 = window._collect_config()
        assert cfg2.existing_install is False
        assert cfg2.client_archive == fake_archive
        assert cfg2.target_dir == game_root
    finally:
        window.close()


def test_headless_dir_field_visibility_follows_headless_toggles(qapp, tmp_path: Path, monkeypatch) -> None:
    window = _make_window(qapp, tmp_path, monkeypatch)
    try:
        host_headless = window.opt_host.findChild(QCheckBox, "headless_host")
        host_headless.setChecked(False)
        assert window.headless_dir_host.isHidden() is True
        host_headless.setChecked(True)
        assert window.headless_dir_host.isHidden() is False

        assert not hasattr(window, "opt_fika_standalone")
        assert not hasattr(window, "headless_standalone")
        assert not hasattr(window, "headless_dir_standalone")
    finally:
        window.close()


def test_existing_mode_never_scans_directory_for_version_detection(qapp, tmp_path: Path, monkeypatch) -> None:
    import spt_deploy_studio.ui.main_window as mw

    window = _make_window(qapp, tmp_path, monkeypatch)
    try:
        calls: list[Path] = []

        def forbidden(path):
            calls.append(path)
            raise AssertionError("已有目录模式不应识别版本或扫描游戏目录")

        monkeypatch.setattr(mw, "detect_from_deployment", forbidden)
        window.pages.setCurrentIndex(1)
        window.role_headless_btn.setChecked(True)
        window.role_host_btn.setChecked(True)
        window._on_fika_role_changed(1)
        game_root = tmp_path / "1.3.5.1.48982"
        game_root.mkdir()
        (game_root / "EscapeFromTarkov.exe").write_bytes(b"MZ")
        window.t_host.set_value(game_root)
        window._update_sidebar_versions()
        window.existing_checkboxes["host"].setChecked(True)
        window._update_sidebar_versions()
        window._update_resolved_labels()
        assert calls == []
        assert "未识别" not in window.t_host.title_label.text()
    finally:
        window.close()


def test_close_during_deploy_is_non_blocking_and_closes_after_thread_ends(
    qapp, tmp_path: Path, monkeypatch
) -> None:
    window = _make_window(qapp, tmp_path, monkeypatch)
    try:
        window.pages.setCurrentIndex(0)
        worker = _FakeWorker()
        window.worker = worker  # type: ignore[assignment]
        window.cancel_btn.setEnabled(True)
        closed: list[bool] = []
        window.close = lambda: closed.append(True)  # type: ignore[method-assign]

        event = _FakeCloseEvent()
        window.closeEvent(event)  # type: ignore[arg-type]
        assert event.ignored is True
        assert window._close_requested is True
        assert worker.cancelled is True
        assert "正在取消部署" in window.progress_label.text()
        assert closed == []

        worker.running = False
        window._on_worker_thread_finished(worker)  # type: ignore[arg-type]
        QTest.qWait(20)
        assert closed == [True]
        assert window._close_requested is False
    finally:
        window.worker = None
        window.deleteLater()
        qapp.processEvents()


def test_deploy_worker_confirm_signal_roundtrip(qapp) -> None:
    import spt_deploy_studio.ui.main_window as mw

    worker = mw.DeployWorker(DeployConfig())
    seen: list[tuple[str, str]] = []
    worker.confirm_signal.connect(lambda title, message: seen.append((title, message)))
    results: list[bool] = []
    ask_thread = threading.Thread(
        target=lambda: results.append(worker._ask_confirm("标题", "需要手动生成配置")), daemon=True
    )
    ask_thread.start()
    deadline = time.time() + 2.0
    while not seen and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    try:
        assert seen == [("标题", "需要手动生成配置")]
        assert ask_thread.is_alive() is True
        worker.submit_confirm(True)
        ask_thread.join(1.0)
        assert results == [True]
    finally:
        worker.submit_confirm(False)


def test_finished_log_keeps_completion_last_and_deduplicates_warnings(
    qapp, tmp_path: Path, monkeypatch
) -> None:
    from spt_deploy_studio.core.deployer import DeployResult
    from spt_deploy_studio.models import DeployReport, Mode

    window = _make_window(qapp, tmp_path, monkeypatch)
    try:
        window.pages.setCurrentIndex(0)
        repeated = "部署目录位于网络共享/另一台电脑，无法代为配置对方电脑的防火墙"
        only_in_report = "这条提示只在报告里汇总"
        window.log_console.append(repeated, "warn")
        report = DeployReport(
            mode=Mode.FIKA_HOST,
            target_dir=tmp_path,
            warnings=[repeated, only_in_report],
            report_file=tmp_path / "SPT部署说明.txt",
            elapsed_seconds=1.2,
        )
        window._on_finished(DeployResult(report=report))
        lines = [line.strip() for line in window.log_console.view.toPlainText().splitlines() if line.strip()]
        assert sum(repeated in line for line in lines) == 1
        assert any(only_in_report in line for line in lines)
        assert "部署完成！说明文件：" in lines[-1]
    finally:
        window.close()


def test_fika_role_buttons_have_beginner_tooltips_without_changing_labels(
    qapp, tmp_path: Path, monkeypatch
) -> None:
    window = _make_window(qapp, tmp_path, monkeypatch)
    try:
        assert window.role_solo_btn.text() == "单机 Fika"
        assert window.role_headless_btn.text() == "Fika + Headless"
        assert window.role_host_btn.text() == "服务端部署 · PC A"
        assert window.role_client_btn.text() == "客户端部署 · PC B"
        host_tip = window.role_host_btn.toolTip()
        client_tip = window.role_client_btn.toolTip()
        assert "Start_Fika_Server.bat" in host_tip and "之后就不用管了" in host_tip
        assert "不用来玩游戏" in host_tip
        assert "SPT.Launcher.exe" in client_tip and "不用管 SPT.Server.exe" in client_tip
        assert "Use Headless Host" in client_tip
        assert window.ip_host.currentText() == ""
        assert window.role_headless_btn.isChecked() is True
        assert window.role_host_btn.isChecked() is True
        assert window.fika_subpages.currentIndex() == 1
        assert window.ip_gate_card.isHidden() is False
        assert window.sub_role_card.isEnabled() is False
        assert window.fika_subpages.isEnabled() is False
        assert all(not cb.isChecked() for cb in window.existing_checkboxes.values())
        window.ip_host.setEditText("192.168.1.45")
        assert window.sub_role_card.isEnabled() is True
        assert window.fika_subpages.isEnabled() is True
        assert not hasattr(window, "port_client")
    finally:
        window.close()
