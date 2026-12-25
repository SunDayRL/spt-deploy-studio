"""自动首启服务端生成 Headless 配置的测试（模拟进程，不启动真实服务）。"""

from __future__ import annotations

import io
import json
import subprocess
import threading
import time
from pathlib import Path

import pytest

from spt_deploy_studio.core import server_bootstrap
from spt_deploy_studio.core.server_bootstrap import bootstrap_server_configs


class FakeStream:
    def __init__(self, lines: list[str]) -> None:
        self._lines = list(lines)
        self._idx = 0

    def readline(self) -> str:
        while self._idx >= len(self._lines):
            time.sleep(0.02)
        line = self._lines[self._idx]
        self._idx += 1
        return line

    def close(self) -> None:
        pass


class FakeProc:
    def __init__(self, pid: int, root: Path, *, create_files: bool = True) -> None:
        self.pid = pid
        self.returncode = None
        self.stdout = FakeStream(["Starting SPT.Server...\n", "Server has started, happy playing\n"])
        self.terminated = False
        threading.Thread(target=self._run, args=(root, create_files), daemon=True).start()

    def _run(self, root: Path, create_files: bool) -> None:
        time.sleep(0.15)
        if create_files:
            scripts = root / "SPT" / "user" / "mods" / "fika-server" / "assets" / "scripts" / "uid123"
            scripts.mkdir(parents=True, exist_ok=True)
            (scripts / "HeadlessConfig.json").write_text(json.dumps({"profileId": "uid123"}), encoding="utf-8")
            (scripts / "Start_headless_uid123.ps1").write_text('$BackendUrl = "https://127.0.0.1:6969"\n', encoding="utf-8")

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        self.returncode = 0
        return 0


def test_bootstrap_generates_and_terminates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "EFT" / "1.3.5.1.48982"
    (root / "SPT_Runtime").mkdir(parents=True)
    exe = root / "SPT_Runtime" / "SPT.Server.exe"
    exe.write_text("MZ-FAKE")

    created: list[FakeProc] = []

    def fake_popen(cmd, **kwargs):
        proc = FakeProc(pid=12345, root=root, create_files=True)
        created.append(proc)
        return proc

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: None)
    logs: list[str] = []
    result = bootstrap_server_configs(root, log=lambda m, l="info": logs.append(m), timeout=10)
    assert result.ok is True
    assert len(result.generated) == 2
    assert created[0].returncode == 0
    assert any("已关闭用于生成配置的服务端进程" in m for m in logs)


def test_bootstrap_reports_early_exit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "EFT"
    (root / "SPT_Runtime").mkdir(parents=True)
    (root / "SPT_Runtime" / "SPT.Server.exe").write_text("MZ-FAKE")

    class DeadProc:
        pid = 999
        returncode = 1
        stdout = FakeStream(["Missing .NET 10 runtime\n"])

        def poll(self):
            return 1

        def wait(self, timeout=None):
            return 1

    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: DeadProc())
    logs: list[str] = []
    result = bootstrap_server_configs(root, log=lambda m, l="info": logs.append(m), timeout=5)
    assert result.ok is False
    assert "提前退出" in result.message
    assert "Missing .NET 10" in result.message
