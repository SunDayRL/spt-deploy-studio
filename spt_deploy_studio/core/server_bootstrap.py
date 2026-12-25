"""部署阶段自动首启 SPT.Server.exe，等待 Fika 生成 Headless 配置后干净关闭。

只启动服务端（不启动 Headless 客户端）：
- fika.jsonc 已由 patch_server_for_lan 预生成（headless.profiles.amount=1, scripts.generate=true）
- FikaServer 在 SPT.Server.exe 首次启动时生成 HeadlessConfig.json
  （通常在 SPT_Runtime/user/mods/fika-server/assets/scripts/<档案UID>/ 下；
   官方方式是把它复制/移动到 FikaHeadlessManager.exe 同目录即游戏根目录）。
  Start_headless_*.ps1 属于可选旧版脚本，不再作为必需。
- 检测到生成完成（或服务端就绪标记）后，改写 IP 并关闭服务端进程树
"""

from __future__ import annotations

import os
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from spt_deploy_studio.constants import HEADLESS_CONFIG_FILE, SERVER_EXE
from spt_deploy_studio.core.archive import find_in_tree
from spt_deploy_studio.core.config_patch import _find_files, _find_glob
from spt_deploy_studio.core.paths import is_network_path

LogFn = Callable[[str, str], None]
CancelFn = Callable[[], bool] | None

READY_MARKERS = ("Server has started, happy playing", "Started the webserver", "Happy playing")


@dataclass
class BootstrapResult:
    ok: bool = False
    generated: list[Path] = field(default_factory=list)
    message: str = ""


def _terminate_process(proc: subprocess.Popen, log: LogFn) -> None:
    """干净关闭服务端及其子进程树。"""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        proc.terminate()
    try:
        proc.wait(timeout=8)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            try:
                subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                pass
        else:
            proc.kill()
        proc.wait(timeout=5)
    log("已关闭用于生成配置的服务端进程", "info")


def bootstrap_server_configs(
    root: Path,
    *,
    log: LogFn,
    timeout: float = 120.0,
    cancel_check: CancelFn = None,
) -> BootstrapResult:
    """首启 SPT.Server.exe，等待 Headless 档案与脚本生成后关闭。"""
    if is_network_path(root):
        return BootstrapResult(
            False,
            message=(
                "部署目录位于网络共享/另一台电脑，无法远程启动对方的 SPT.Server.exe；"
                "请在服务端电脑本机手动运行一次 SPT.Server.exe 生成 Headless 配置"
            ),
        )
    servers = find_in_tree(root, SERVER_EXE, max_depth=4)
    if not servers:
        return BootstrapResult(False, message=f"未找到 {SERVER_EXE}，无法自动生成 Headless 配置")
    server_exe = servers[0]
    log(f"自动首启服务端以生成 Headless 配置：{server_exe}", "info")

    output: list[str] = []
    lock = threading.Lock()

    def _reader(stream) -> None:
        try:
            for line in iter(stream.readline, ""):
                with lock:
                    output.append(line)
                    if len(output) > 200:
                        del output[:-200]
        except (OSError, ValueError):
            pass

    creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) if os.name == "nt" else 0
    try:
        proc = subprocess.Popen(
            [str(server_exe)],
            cwd=str(server_exe.parent),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=creationflags,
        )
    except OSError as exc:
        return BootstrapResult(False, message=f"启动 {SERVER_EXE} 失败：{exc}")

    reader = threading.Thread(target=_reader, args=(proc.stdout,), daemon=True)
    reader.start()

    start = time.monotonic()
    ready_seen = False
    try:
        while True:
            if cancel_check and cancel_check():
                _terminate_process(proc, log)
                return BootstrapResult(False, message="用户取消，已关闭服务端")

            elapsed = time.monotonic() - start
            if proc.poll() is not None:
                with lock:
                    tail = " ".join(output[-8:]).strip()
                return BootstrapResult(
                    False,
                    message=f"服务端提前退出（退出码 {proc.returncode}）：{tail[:300] or '无输出'}",
                )

            headless_cfg = _find_files(root, HEADLESS_CONFIG_FILE, exclude_bepinex=True, max_depth=10)
            ps1 = _find_glob(root, "Start_headless_*.ps1", max_depth=10)
            with lock:
                joined = " ".join(output)
            if any(m in joined for m in READY_MARKERS):
                ready_seen = True

            if headless_cfg:
                # 再等 1.5 秒让文件写入完成
                time.sleep(1.5)
                generated = list(dict.fromkeys([*headless_cfg, *ps1]))
                _terminate_process(proc, log)
                return BootstrapResult(
                    True,
                    generated=generated,
                    message=f"已生成 {len(generated)} 个 Headless 配置文件并关闭服务端",
                )

            if elapsed >= timeout:
                _terminate_process(proc, log)
                return BootstrapResult(
                    False,
                    message=(
                        f"等待 {timeout:.0f} 秒仍未生成 HeadlessConfig.json"
                        + ("（服务端已就绪，可能 Fika 服务端版本不支持自动生成）" if ready_seen else "")
                    ),
                )
            time.sleep(0.5)
    finally:
        if proc.poll() is None:
            _terminate_process(proc, log)
        if proc.stdout:
            proc.stdout.close()
