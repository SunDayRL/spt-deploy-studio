"""部署流程编排（在 QThread 中执行，不阻塞界面）。"""

from __future__ import annotations

import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from spt_deploy_studio.constants import (
    CLIENT_EXE,
    FIKA_CORE_DLL,
    HEADLESS_CONFIG_FILE,
    HEADLESS_MANAGER_EXE,
    LAUNCHER_EXE,
    SERVER_EXE,
    SERVER_RUNTIME_DIR,
    STEP_LABELS,
)
from spt_deploy_studio.core.archive import extract_archive, find_in_tree
from spt_deploy_studio.core.config_patch import (
    _find_files,
    _find_glob,
    apply_fika_fix,
    apply_firewall_rule,
    configure_headless,
    create_headless_copy,
    _find_headless_dll,
    patch_client_launcher,
    patch_server_for_lan,
)
from spt_deploy_studio.core.environment import (
    check_dotnet_runtime,
    estimate_extracted_size,
    find_7zip,
    free_space_gb,
    is_ascii_path,
    is_valid_ipv4,
)
from spt_deploy_studio.core.fika_packages import (
    check_pair_compatibility,
    install_fika_component,
)
from spt_deploy_studio.core.paths import resolve_target_dir
from spt_deploy_studio.core.report import write_report
from spt_deploy_studio.core.server_bootstrap import bootstrap_server_configs
from spt_deploy_studio.models import DeployConfig, DeployReport, Mode


@dataclass
class DeployCallbacks:
    log: Callable[[str, str], None]
    progress: Callable[[float, str], None]
    step: Callable[[int, str], None]
    cancel_check: Callable[[], bool] = lambda: False


@dataclass
class DeployResult:
    report: DeployReport | None = None
    error: str | None = None
    cancelled: bool = False


class Deployer:
    def __init__(self, config: DeployConfig, cb: DeployCallbacks) -> None:
        self.config = config
        self.cb = cb
        self.report = DeployReport(
            mode=config.mode,
            target_dir=config.target_dir or Path(),
            lan_ip=config.lan_ip,
            port=config.port,
        )
        self.sevenzip = find_7zip()
        self.started = time.monotonic()
        self.current_step = 0

    def _check_cancel(self) -> None:
        if self.cb.cancel_check():
            raise InterruptedError("用户取消了部署")

    def _begin(self, index: int) -> None:
        self.current_step = index
        self.cb.step(index, "running")
        self.cb.progress(0, f"步骤 {index + 1}/{len(STEP_LABELS)} · {STEP_LABELS[index]}")

    def _end(self, index: int, status: str = "done") -> None:
        self.cb.step(index, status)
        self.cb.progress(100, f"步骤 {index + 1}/{len(STEP_LABELS)} · {STEP_LABELS[index]} 完成")

    def _log(self, message: str, level: str = "info") -> None:
        self.cb.log(message, level)

    def _extract(self, archive: Path, dest: Path) -> None:
        self._check_cancel()
        extract_archive(
            archive,
            dest,
            on_progress=lambda pct, label: self.cb.progress(pct, label),
            on_log=lambda msg: self._log(msg, "warn"),
            cancel_check=self.cb.cancel_check,
            sevenzip=self.sevenzip,
        )

    def run(self) -> DeployResult:
        try:
            self._precheck()
            self._step_extract_client()
            self._step_extract_server()
            self._step_verify_layout()
            self._step_fika_pack()
            self._step_fika_fix()
            self._step_lan_config()
            self._step_firewall()
            self._step_headless()
            self._step_report()
            self.report.elapsed_seconds = time.monotonic() - self.started
            return DeployResult(report=self.report)
        except InterruptedError:
            return DeployResult(cancelled=True)
        except Exception as exc:
            for idx in range(self.current_step, len(STEP_LABELS)):
                self.cb.step(idx, "error" if idx == self.current_step else "pending")
            self._log(f"部署失败：{exc}", "error")
            return DeployResult(error=str(exc))

    # ---------------- 各步骤 ----------------

    def _precheck(self) -> None:
        self._begin(0)
        cfg = self.config
        target = cfg.target_dir

        if cfg.reconfigure_only:
            if not target or not target.is_dir():
                raise ValueError("请选择已部署的游戏目录")
            if cfg.mode != Mode.STANDALONE and not is_valid_ipv4(cfg.lan_ip):
                raise ValueError("请输入有效的局域网 IPv4 地址")
            self._log(f"仅重配模式：目标目录 {target}")
            self._end(0)
            return

        if not target:
            raise ValueError("请选择部署路径")
        if not is_ascii_path(target):
            raise ValueError("部署路径包含中文或特殊字符，SPT 会导致启动异常，请改用纯英文路径（如 E:\\EFT）")
        if not cfg.client_archive or not cfg.client_archive.is_file():
            raise ValueError("请选择有效的游戏客户端压缩包")
        if cfg.mode in (Mode.STANDALONE, Mode.FIKA_HOST):
            if not cfg.server_archive or not cfg.server_archive.is_file():
                raise ValueError("请选择有效的 SPT 服务端压缩包")
        if cfg.server_archive and not cfg.server_archive.is_file():
            raise ValueError("服务端压缩包不存在")
        if cfg.mode in (Mode.FIKA_HOST, Mode.FIKA_CLIENT):
            if not is_valid_ipv4(cfg.lan_ip):
                raise ValueError("请输入有效的局域网 IPv4 地址（如 192.168.1.45）")
            if not (1 <= cfg.port <= 65535):
                raise ValueError("端口必须在 1~65535 之间")

        resolved = resolve_target_dir(target, cfg.client_archive)
        if not is_ascii_path(resolved):
            raise ValueError("实际部署路径（含客户端压缩包名）包含中文或特殊字符，请改用纯英文文件名")
        cfg.target_dir = resolved
        self.report.target_dir = resolved
        resolved.mkdir(parents=True, exist_ok=True)
        needed = estimate_extracted_size(cfg.client_archive)
        if cfg.server_archive:
            needed += estimate_extracted_size(cfg.server_archive)
        available = free_space_gb(resolved) * (1024**3)
        if needed > available:
            raise ValueError(
                f"磁盘空间不足：预计需要约 {needed / 1024**3:.1f} GB，可用 {available / 1024**3:.1f} GB"
            )
        self._log(f"实际部署目录：{resolved}（按客户端压缩包名区分版本）· 可用空间 {available / 1024**3:.1f} GB")

        if not self.sevenzip and any(
            p and p.suffix.lower() not in (".zip",) for p in (cfg.client_archive, cfg.server_archive, cfg.fika_pack)
        ):
            self.report.warnings.append("未安装 7-Zip，7z/rar 将使用 Python 解压，大文件速度较慢")
            self._log("未检测到 7-Zip，将尝试使用 Python 内置解压", "warn")
        else:
            self._log(f"解压引擎：{self.sevenzip or 'Python zipfile / py7zr'}")

        dotnet_ok, dotnet_msg = check_dotnet_runtime()
        if dotnet_ok:
            self._log(dotnet_msg, "ok")
        else:
            self.report.warnings.append(dotnet_msg)
            self._log(dotnet_msg, "warn")
        self._end(0)

    def _step_extract_client(self) -> None:
        idx = 1
        if self.config.reconfigure_only:
            self._end(idx, "skipped")
            return
        self._begin(idx)
        assert self.config.client_archive and self.config.target_dir
        self._extract(self.config.client_archive, self.config.target_dir)
        self._end(idx)

    def _step_extract_server(self) -> None:
        idx = 2
        if self.config.reconfigure_only or not self.config.server_archive:
            self._end(idx, "skipped")
            return
        self._begin(idx)
        assert self.config.target_dir
        self._extract(self.config.server_archive, self.config.target_dir)
        self._end(idx)

    def _step_verify_layout(self) -> None:
        idx = 3
        if self.config.reconfigure_only:
            self._end(idx, "skipped")
            return
        self._begin(idx)
        assert self.config.target_dir
        root = self.config.target_dir

        clients = find_in_tree(root, CLIENT_EXE, max_depth=3)
        if clients:
            self.report.client_exe = clients[0]
            self._log(f"客户端已就绪：{clients[0]}", "ok")
        else:
            self.report.warnings.append(f"未在部署目录找到 {CLIENT_EXE}，请确认客户端压缩包结构")
            self._log(f"[警告] 未找到 {CLIENT_EXE}", "warn")

        servers = find_in_tree(root, SERVER_EXE, max_depth=4)
        if servers:
            self.report.server_exe = servers[0]
            if servers[0].parent.name.lower() != SERVER_RUNTIME_DIR.lower():
                self._normalize_server_layout(root, servers[0])
                servers = find_in_tree(root, SERVER_EXE, max_depth=4)
                if servers:
                    self.report.server_exe = servers[0]
            self._log(f"服务端已就绪：{self.report.server_exe}", "ok")
        elif self.config.mode != Mode.FIKA_CLIENT:
            self.report.warnings.append(f"未在部署目录找到 {SERVER_EXE}")
            self._log(f"[警告] 未找到 {SERVER_EXE}", "warn")

        launchers = find_in_tree(root, LAUNCHER_EXE, max_depth=4)
        if launchers:
            self.report.launcher_exe = launchers[0]
            self._log(f"启动器已就绪：{launchers[0]}", "ok")
        headless_managers = find_in_tree(root, HEADLESS_MANAGER_EXE, max_depth=4)
        if headless_managers:
            self.report.headless_manager = headless_managers[0]
        self._end(idx)

    def _normalize_server_layout(self, root: Path, server_exe: Path) -> None:
        """社区示例要求 SPT_Runtime\\SPT.Server.exe，若服务端解压在根目录则整理进去。"""
        if server_exe.parent.resolve() != root.resolve():
            return
        runtime = root / SERVER_RUNTIME_DIR
        runtime.mkdir(exist_ok=True)
        for name in (SERVER_EXE, LAUNCHER_EXE, "SPT_Data", "SPT"):
            src = root / name
            if src.exists() and not (runtime / name).exists():
                shutil.move(str(src), str(runtime / name))
        self._log(f"已将服务端文件整理到 {runtime}", "ok")

    def _step_fika_pack(self) -> None:
        idx = 4
        if self.config.reconfigure_only:
            self._end(idx, "skipped")
            return
        self._begin(idx)
        cfg, root = self.config, self.config.target_dir
        assert root
        progress = lambda pct, label: self.cb.progress(pct, label)
        cancel = self.cb.cancel_check

        fika_required = self.config.mode in (Mode.FIKA_HOST, Mode.FIKA_CLIENT) or (
            self.config.mode == Mode.STANDALONE and self.config.fika_local
        )

        # 1) 三分包模型：plug + server 必须对应；headless 留到无头副本阶段安装
        if cfg.fika_plug or cfg.fika_server:
            ok, detail = check_pair_compatibility(cfg.fika_plug, cfg.fika_server)
            self._log(detail, "ok" if ok else "warn")
            if not ok:
                self.report.warnings.append(detail)
            if cfg.fika_plug:
                install_fika_component(
                    cfg.fika_plug, root, self._log, component="plug", on_progress=progress, cancel_check=cancel
                )
            if cfg.fika_server:
                install_fika_component(
                    cfg.fika_server, root, self._log, component="server", on_progress=progress, cancel_check=cancel
                )
        elif cfg.fika_pack:
            # 兼容旧版合并包或官方 Fika-Installer.exe
            install_fika_component(
                cfg.fika_pack, root, self._log, component="auto", on_progress=progress, cancel_check=cancel
            )

        # 校验服务端组件 fika-server 是否就位
        if fika_required and cfg.mode != Mode.FIKA_CLIENT:
            server_mods = [
                p for p in (
                    root / "SPT" / "user" / "mods" / "fika-server",
                    root / "user" / "mods" / "fika-server",
                    root / "SPT_Runtime" / "user" / "mods" / "fika-server",
                )
                if p.is_dir()
            ]
            if not server_mods:
                msg = (
                    "未检测到 Fika 服务端 Mod（SPT\\user\\mods\\fika-server）："
                    "请提供 Fika Server 压缩包或运行官方 Fika-Installer.exe"
                )
                self.report.warnings.append(msg)
                self._log(msg, "warn")
            else:
                self._log("已确认 Fika 服务端 Mod 就位", "ok")

        if fika_required and not find_in_tree(root, FIKA_CORE_DLL, max_depth=5):
            msg = (
                "未检测到 Fika 客户端插件 Fika.Core.dll：无法加入/创建 Fika 联机战局；"
                "请提供 Fika Plugin 压缩包，或自行运行官方 Fika-Installer.exe 安装 Fika"
            )
            self.report.warnings.append(msg)
            self._log(msg, "warn")
        elif fika_required:
            self._log("已确认 Fika.Core.dll 客户端插件存在", "ok")
        self._end(idx)

    def _step_fika_fix(self) -> None:
        idx = 5
        if self.config.reconfigure_only or not self.config.fika_fix_dll:
            self._end(idx, "skipped")
            return
        self._begin(idx)
        assert self.config.target_dir and self.config.fika_fix_dll
        apply_fika_fix(self.config.fika_fix_dll, self.config.target_dir, self._log)
        self._end(idx)

    def _step_lan_config(self) -> None:
        idx = 6
        cfg, root = self.config, self.config.target_dir
        if cfg.mode == Mode.STANDALONE and not cfg.fika_local:
            self._end(idx, "skipped")
            return
        self._begin(idx)
        assert root
        if cfg.mode == Mode.FIKA_HOST:
            self.report.patched_files = patch_server_for_lan(
                root, cfg.lan_ip, cfg.port, self._log
            )
        elif cfg.mode == Mode.FIKA_CLIENT:
            self.report.patched_files = patch_client_launcher(
                root, cfg.lan_ip, cfg.port, self._log
            )
        elif cfg.mode == Mode.STANDALONE and cfg.local_headless:
            # 单机版 Fika + 本地 Headless：后端保持 127.0.0.1，仅配置无头参数
            self.report.patched_files = patch_server_for_lan(
                root, "127.0.0.1", cfg.port, self._log
            )
            self._log("单机版 Fika 配置：后端地址保持 127.0.0.1，无需局域网 IP 与防火墙", "info")
        self._end(idx)

    def _step_firewall(self) -> None:
        idx = 7
        if self.config.mode != Mode.FIKA_HOST or not self.config.configure_firewall:
            self._end(idx, "skipped")
            return
        self._begin(idx)
        ok = apply_firewall_rule(self.config.port, self._log)
        if not ok:
            self.report.warnings.append(
                f"防火墙规则未自动创建；请手动放行 TCP {self.config.port} 入站/出站"
            )
        self._end(idx)

    def _step_headless(self) -> None:
        idx = 8
        cfg, root = self.config, self.config.target_dir
        assert root
        host_headless = cfg.mode == Mode.FIKA_HOST and cfg.headless
        local_headless = cfg.mode == Mode.STANDALONE and cfg.fika_local and cfg.local_headless
        if not (host_headless or local_headless or (cfg.reconfigure_only and cfg.mode == Mode.FIKA_HOST)):
            self._end(idx, "skipped")
            return
        self._begin(idx)
        ip = "127.0.0.1" if local_headless else cfg.lan_ip

        headless_dir: Path | None = None
        want_copy = cfg.headless_copy and not cfg.reconfigure_only and (host_headless or local_headless)
        # 三分包模型下 headless 只装到无头副本，因此只要配置了无头就需要副本
        if want_copy:
            dest = root.parent / (root.name + "-Headless")
            if dest.is_dir():
                headless_dir = dest
                self._log(f"复用已有无头副本：{dest}", "info")
            else:
                headless_dir = create_headless_copy(
                    root,
                    dest,
                    log=self._log,
                    on_progress=lambda pct, label: self.cb.progress(pct * 0.45, label),
                    cancel_check=self.cb.cancel_check,
                )
            self.report.headless_dir = headless_dir
        elif cfg.reconfigure_only and cfg.mode == Mode.FIKA_HOST:
            existing = root.parent / (root.name + "-Headless")
            if existing.is_dir():
                headless_dir = existing
                self.report.headless_dir = existing

        if cfg.fika_headless:
            target = headless_dir or root
            install_fika_component(
                cfg.fika_headless,
                target,
                self._log,
                component="headless",
                on_progress=lambda pct, label: self.cb.progress(45 + pct * 0.45, label),
                cancel_check=self.cb.cancel_check,
            )
        if cfg.fika_manager:
            install_fika_component(
                cfg.fika_manager,
                headless_dir or root,
                self._log,
                component="manager",
                cancel_check=self.cb.cancel_check,
            )

        bootstrap_ok = True
        if (
            cfg.bootstrap_server
            and not cfg.reconfigure_only
            and (host_headless or local_headless)
            and not (
                _find_files(root, HEADLESS_CONFIG_FILE, exclude_bepinex=True, max_depth=8)
                and _find_glob(root, "Start_headless_*.ps1", max_depth=8)
            )
        ):
            self.cb.progress(90, "自动首启 SPT.Server.exe 生成 Headless 配置…")
            result = bootstrap_server_configs(
                root,
                log=self._log,
                timeout=120.0,
                cancel_check=self.cb.cancel_check,
            )
            bootstrap_ok = result.ok
            if result.ok:
                self._log(result.message, "ok")
                # 服务端新生成的脚本需要再应用一次局域网 IP
                self.report.patched_files.extend(p for p in patch_server_for_lan(root, ip, cfg.port, self._log) if p not in self.report.patched_files)
            else:
                msg = result.message + "；请手动启动一次 SPT.Server.exe 后到「环境检测与工具 → 应用 IP 配置」补齐"
                self.report.warnings.append(msg)
                self._log(msg, "warn")

        headless_files = configure_headless(
            root,
            ip,
            cfg.port,
            alias=cfg.headless_alias,
            headless_dir=headless_dir,
            log=self._log,
        )
        self.report.patched_files.extend(p for p in headless_files if p not in self.report.patched_files)
        headless_dll_present = (headless_dir is not None and _find_headless_dll(headless_dir) is not None) or (
            headless_dir is None and _find_headless_dll(root) is not None
        )
        if not headless_dll_present:
            self._log(
                "未检测到 Fika.Headless.dll：请提供 Fika Headless 压缩包，或用官方 Fika-Installer 执行 "
                "Advanced options → Install Fika Headless；其余配置已全部自动完成",
                "warn",
            )
            self.report.warnings.append("需提供 Fika Headless 包或通过 Fika-Installer 安装 Fika.Headless.dll 后才能启动无头端")
        if not cfg.reconfigure_only and bootstrap_ok and not (
            _find_files(root, HEADLESS_CONFIG_FILE, exclude_bepinex=True, max_depth=8)
            and _find_glob(root, "Start_headless_*.ps1", max_depth=8)
        ):
            msg = (
                "首次运行提醒：fika.jsonc 已自动配置（含 forceIp / amount / generate）；"
                "但 HeadlessConfig.json 与 Start_headless_*.ps1 由 Fika 服务端首次启动 SPT.Server.exe 时生成，"
                "当前尚不存在。请先运行一次 SPT.Server.exe 并关闭，再到「环境检测与工具 → 应用 IP 配置」"
                "选择本目录点一次，即可自动补齐无头脚本与档案配置。"
            )
            self.report.warnings.append(msg)
            self._log(msg, "warn")
        self._end(idx)

    def _step_report(self) -> None:
        idx = 9
        self._begin(idx)
        assert self.config.target_dir
        report_file = write_report(self.report)
        self._log(f"已生成部署说明：{report_file}", "ok")
        if self.config.start_server_after and not self.config.reconfigure_only:
            server = self.report.server_exe
            if server and server.is_file():
                try:
                    subprocess.Popen([str(server)], cwd=str(server.parent))
                    self._log(f"已启动服务端：{server.name}", "ok")
                except OSError as exc:
                    self._log(f"启动服务端失败：{exc}", "warn")
        self._end(idx)
