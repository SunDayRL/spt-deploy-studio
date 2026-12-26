"""部署流程编排（在 QThread 中执行，不阻塞界面）。"""

from __future__ import annotations

import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from spt_deploy_studio.constants import (
    CLIENT_EXE,
    FIKA_CORE_DLL,
    FIKA_HEADLESS_DLL,
    HEADLESS_CONFIG_FILE,
    HEADLESS_MANAGER_EXE,
    LAUNCHER_EXE,
    SERVER_EXE,
    SERVER_RUNTIME_DIR,
    STEP_LABELS,
)
from spt_deploy_studio.core.archive import extract_archive, find_in_tree
from spt_deploy_studio.core.deploy_state import (
    is_archive_extracted,
    is_component_installed,
    record_archive_extracted,
    record_component_installed,
)
from spt_deploy_studio.core.config_patch import (
    HEADLESS_COPY_MARKER,
    _find_files,
    _find_glob,
    apply_firewall_rule,
    configure_headless,
    ensure_launcher_server,
    create_headless_copy,
    effective_backend_ip,
    patch_server_for_lan,
)
from spt_deploy_studio.core.environment import (
    check_dotnet_runtime,
    estimate_extracted_size,
    find_7zip,
    free_space_gb,
    is_ascii_path,
    is_valid_server_ip,
)
from spt_deploy_studio.core.fika_packages import (
    check_pair_compatibility,
    inspect_fika_archive,
    install_fika_component,
)
from spt_deploy_studio.core.paths import is_network_path, resolve_target_dir, unc_host
from spt_deploy_studio.core.report import write_report
from spt_deploy_studio.core.server_bootstrap import bootstrap_server_configs
from spt_deploy_studio.models import DeployConfig, DeployReport, Mode


@dataclass
class DeployCallbacks:
    log: Callable[[str, str], None]
    progress: Callable[[float, str], None]
    step: Callable[[int, str], None]
    cancel_check: Callable[[], bool] = lambda: False
    # 部署暂停时向用户确认（title, message）→ 是否已手动完成并继续检测；返回 False 视为取消部署
    confirm: Callable[[str, str], bool] | None = None


@dataclass
class DeployResult:
    report: DeployReport | None = None
    error: str | None = None
    cancelled: bool = False


class Deployer:
    def __init__(self, config: DeployConfig, cb: DeployCallbacks) -> None:
        # 使用配置副本：预检解析后的实际目录/已有目录模式清空的归档字段不应写回调用方的
        # DeployConfig，否则同一个配置对象取消后重试会再次按客户端文件名套一层版本目录。
        self.config = replace(config)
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

    def _install_fika_cached(
        self,
        archive: Path,
        target_root: Path,
        cache_key: str,
        *,
        component: str | None = None,
        on_progress: Callable[[float, str], None] | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> bool:
        """已成功安装同一压缩包且文件完好时跳过重复解压/覆盖；否则正常安装并更新校验记录。"""
        if is_component_installed(target_root, cache_key, archive):
            self._log(
                f"已安装且文件校验通过（同一压缩包），跳过重新解压/覆盖：{Path(archive).name} → {target_root}",
                "ok",
            )
            return False
        changed = install_fika_component(
            archive,
            target_root,
            self._log,
            component=component or cache_key,
            on_progress=on_progress,
            cancel_check=cancel_check or self.cb.cancel_check,
        )
        record_component_installed(target_root, cache_key, archive, changed)
        return True

    def run(self) -> DeployResult:
        try:
            self._precheck()
            self._step_extract_client()
            self._step_extract_server()
            self._step_verify_layout()
            self._step_fika_pack()
            self._step_lan_config()
            self._step_firewall()
            self._step_headless()
            self._step_report()
            self.report.elapsed_seconds = time.monotonic() - self.started
            return DeployResult(report=self.report)
        except InterruptedError:
            self.cb.step(self.current_step, "cancelled")
            self.cb.progress(0, "已取消 · 可再次点击「开始部署」继续（已完成文件会保留）")
            return DeployResult(cancelled=True)
        except Exception as exc:
            for idx in range(self.current_step, len(STEP_LABELS)):
                self.cb.step(idx, "error" if idx == self.current_step else "pending")
            self._log(f"部署失败：{exc}", "error")
            return DeployResult(error=str(exc))

    # ---------------- 各步骤 ----------------

    def _validate_fika_inputs(self) -> None:
        """在预检阶段拒绝选错字段的 Fika 包，避免创建无头目录之后才发现包类型不符。"""
        cfg = self.config
        checks = (
            ("Fika Plugin", cfg.fika_plug, "bepinex", "包含 BepInEx\\plugins\\...\\Fika.Core.dll 的 Fika-Plugin zip"),
            ("Fika Server", cfg.fika_server, "user_mods", "包含 user\\mods\\fika-server 目录的 Fika-Server zip（官方 3.x 如 SPT_Runtime\\user\\mods\\fika-server\\FikaServer.dll，旧版可为 package.json）"),
            ("Fika Headless", cfg.fika_headless, "headless", "包含 BepInEx\\plugins\\...\\Fika.Headless.dll 的 Fika-Headless zip"),
            ("Fika Headless Manager", cfg.fika_manager, "manager", "包含 FikaHeadlessManager.exe 的 Fika-Headless-Manager zip"),
        )
        for field_name, path, expected, hint in checks:
            if not path:
                continue
            candidate = Path(path)
            if candidate.suffix.lower() != ".zip":
                continue
            info = inspect_fika_archive(candidate)
            ok = {
                "bepinex": info.has_bepinex,
                "user_mods": info.has_user_mods,
                "headless": info.has_headless_dll,
                "manager": info.has_manager_exe,
            }[expected]
            if not ok:
                raise ValueError(
                    f"{field_name} 字段选错了包：{candidate.name} 识别为「{info.label}」，需要{hint}。"
                )

    def _precheck(self) -> None:
        self._begin(0)
        cfg = self.config
        target = cfg.target_dir

        if cfg.reconfigure_only:
            if not target or not target.is_dir():
                raise ValueError("请选择已部署的游戏目录")
            if cfg.mode == Mode.FIKA_HOST and not is_valid_server_ip(cfg.lan_ip):
                raise ValueError("请输入有效的服务端 IPv4 地址（默认 127.0.0.1）")
            self._log(f"仅重配模式：目标目录 {target}")
            self._end(0)
            return

        if not target:
            raise ValueError("请选择部署路径")
        if not is_ascii_path(target):
            raise ValueError("部署路径包含中文或特殊字符，SPT 会导致启动异常，请改用纯英文路径（如 E:\\EFT）")
        if cfg.mode in (Mode.FIKA_HOST, Mode.FIKA_CLIENT) and not is_valid_server_ip(
            effective_backend_ip(target, cfg.lan_ip)
        ):
            raise ValueError("请先填写有效的服务端 IP（服务端与客户端统一使用）")
        self._validate_fika_inputs()

        needs_server = cfg.mode in (Mode.STANDALONE, Mode.FIKA_HOST)
        if cfg.existing_install:
            if not target.is_dir():
                raise ValueError("请选择已经解压好的 SPT 游戏目录（目录不存在）")
            # 用户明确选择的就是版本根目录：不自动识别、不自动下钻，只校验关键文件是否存在
            resolved = target
            if not is_ascii_path(resolved):
                raise ValueError("所选已有游戏目录包含中文或特殊字符，请改用纯英文路径")
            if not (resolved / CLIENT_EXE).is_file():
                raise ValueError(
                    f"所选目录根目录缺少 {CLIENT_EXE}：请直接选择已经解压好的版本根目录（不要选上一级基础目录、压缩包或空目录）"
                )
            has_server_exe = (resolved / SERVER_RUNTIME_DIR / SERVER_EXE).is_file() or (
                resolved / SERVER_EXE
            ).is_file()
            if needs_server and not has_server_exe:
                raise ValueError(
                    f"所选目录根目录缺少 SPT 服务端（{SERVER_RUNTIME_DIR}\\{SERVER_EXE} 或 {SERVER_EXE}）："
                    "请直接选择包含客户端与服务端的完整 SPT 版本根目录"
                )
            # 已有目录模式不消费压缩包字段，避免误以为仍会重新解压
            cfg.client_archive = None
            cfg.server_archive = None
            cfg.target_dir = resolved
            self.report.target_dir = resolved
            self._log(f"已有目录模式：跳过压缩包解压，直接在 {resolved} 安装/更新 Fika 组件与配置", "info")
        else:
            if not cfg.client_archive or not cfg.client_archive.is_file():
                raise ValueError("请选择有效的游戏客户端压缩包")
            if needs_server and (not cfg.server_archive or not cfg.server_archive.is_file()):
                raise ValueError("请选择有效的 SPT 服务端压缩包")
            if cfg.server_archive and not cfg.server_archive.is_file():
                raise ValueError("服务端压缩包不存在")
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

        if cfg.mode == Mode.FIKA_HOST:
            if not is_valid_server_ip(cfg.lan_ip):
                raise ValueError("请输入有效的服务端 IPv4 地址（默认 127.0.0.1，或如 192.168.1.45）")
            if not (1 <= cfg.port <= 65535):
                raise ValueError("端口必须在 1~65535 之间")

        host_headless = cfg.mode == Mode.FIKA_HOST and cfg.headless
        local_headless = cfg.mode == Mode.STANDALONE and cfg.fika_local and cfg.local_headless
        wants_headless = host_headless or local_headless
        if (cfg.fika_headless or cfg.fika_manager) and not wants_headless:
            raise ValueError(
                "已选择 Fika Headless / Fika Headless Manager 包，但当前没有启用 Headless："
                "请勾选「部署 Fika Headless 无头端」（单机版请勾选「准备本地 Headless」），或移除这两个包后重试"
            )
        if cfg.headless_dir:
            if not wants_headless:
                cfg.headless_dir = None
            else:
                headless_dir = Path(cfg.headless_dir)
                if not is_ascii_path(headless_dir):
                    raise ValueError("已指定的无头客户端目录包含中文或特殊字符，请改用纯英文路径")
                if not headless_dir.is_dir():
                    raise ValueError(f"已指定的无头客户端目录不存在：{headless_dir}")
                if not (headless_dir / CLIENT_EXE).is_file():
                    raise ValueError(
                        f"已指定的无头客户端目录缺少 {CLIENT_EXE}：请选择已解压好的独立 SPT 客户端根目录（不要选基础目录或服务端目录）"
                    )
                resolved_headless = headless_dir.resolve()
                resolved_root = resolved.resolve()
                nested = (
                    resolved_root in resolved_headless.parents
                    or resolved_headless in resolved_root.parents
                )
                if cfg.mode == Mode.FIKA_HOST:
                    # Remote Headless：默认就直接使用当前 SPT 游戏目录（无头客户端就是它）；
                    # 显式指定同一目录也允许，只拒绝目录内部/上级互相包含。
                    if resolved_headless != resolved_root and nested:
                        raise ValueError(
                            "指定的无头客户端目录不能位于主游戏目录内部，也不能包含主游戏目录；"
                            "留空即可直接使用当前 SPT 游戏目录（官方 Remote Headless 方式）"
                        )
                elif resolved_headless == resolved_root or nested:
                    raise ValueError(
                        "单机本地 Headless 需要一个独立于日常游戏客户端的目录，不能与主游戏目录相同或互相包含；"
                        "请选择另一个已解压客户端目录，或留空让工具自动创建副本"
                    )
                cfg.headless_dir = headless_dir

        if is_network_path(resolved):
            msg = (
                "部署目录位于网络共享/另一台电脑：本工具无法远程启动对方电脑上的程序；"
                "需要运行 SPT.Server.exe / 无头客户端或配置对方防火墙的步骤将暂停并提示你在对应电脑手动操作。"
            )
            self.report.warnings.append(msg)
            self._log(msg, "warn")

        dotnet_ok, dotnet_msg = check_dotnet_runtime()
        if dotnet_ok:
            self._log(dotnet_msg, "ok")
        else:
            self.report.warnings.append(dotnet_msg)
            self._log(dotnet_msg, "warn")
        self._end(0)

    def _step_extract_client(self) -> None:
        idx = 1
        if self.config.reconfigure_only or self.config.existing_install:
            self._end(idx, "skipped")
            return
        self._begin(idx)
        assert self.config.client_archive and self.config.target_dir
        if is_archive_extracted(
            self.config.target_dir, "client", self.config.client_archive, (CLIENT_EXE,)
        ):
            self._log("客户端压缩包此前已成功解压且关键文件校验通过，跳过重复解压", "ok")
            self._end(idx, "skipped")
            return
        self._extract(self.config.client_archive, self.config.target_dir)
        record_archive_extracted(self.config.target_dir, "client", self.config.client_archive)
        self._end(idx)

    def _step_extract_server(self) -> None:
        idx = 2
        if self.config.reconfigure_only or self.config.existing_install or not self.config.server_archive:
            self._end(idx, "skipped")
            return
        self._begin(idx)
        assert self.config.target_dir
        if is_archive_extracted(
            self.config.target_dir, "server", self.config.server_archive, (SERVER_EXE, LAUNCHER_EXE)
        ):
            self._log("服务端压缩包此前已成功解压且关键文件校验通过，跳过重复解压", "ok")
            self._end(idx, "skipped")
            return
        self._extract(self.config.server_archive, self.config.target_dir)
        record_archive_extracted(self.config.target_dir, "server", self.config.server_archive)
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
            if not self.config.existing_install and servers[0].parent.name.lower() != SERVER_RUNTIME_DIR.lower():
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

        # 1) 三分包模型：plug + server 必须对应；客户端只需 plug；headless 留到无头副本阶段安装
        if cfg.fika_plug or cfg.fika_server:
            if cfg.fika_plug and cfg.fika_server:
                ok, detail = check_pair_compatibility(cfg.fika_plug, cfg.fika_server)
                self._log(detail, "ok" if ok else "warn")
                if not ok:
                    self.report.warnings.append(detail)
            elif cfg.fika_plug:
                info = inspect_fika_archive(cfg.fika_plug)
                self._log(f"已识别 Fika Plugin（客户端插件）· 版本 {info.version or '未知'}", "ok")
            else:
                info = inspect_fika_archive(cfg.fika_server)
                self._log(f"已识别 Fika Server · 版本 {info.version or '未知'}", "ok")
            if cfg.fika_plug:
                self._install_fika_cached(
                    cfg.fika_plug, root, "plug", on_progress=progress, cancel_check=cancel
                )
            if cfg.fika_server:
                self._install_fika_cached(
                    cfg.fika_server, root, "server", on_progress=progress, cancel_check=cancel
                )
        elif cfg.fika_pack:
            # 兼容旧版合并包或官方 Fika-Installer.exe
            self._install_fika_cached(
                cfg.fika_pack, root, "pack", component="auto", on_progress=progress, cancel_check=cancel
            )

        # 校验服务端组件 fika-server 是否就位（主机/单机 Fika 必需，已有目录里预装也算就位）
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
                raise RuntimeError(
                    "未检测到 Fika 服务端 Mod（SPT_Runtime\\user\\mods\\fika-server 或 SPT\\user\\mods\\fika-server）："
                    "Fika 服务端是联机必需组件，请提供官方 Fika Server 压缩包（或在已有目录/官方安装器中预先安装）后重新部署"
                )
            else:
                self._log("已确认 Fika 服务端 Mod 就位", "ok")

        if fika_required and cfg.mode != Mode.FIKA_CLIENT and not find_in_tree(root, FIKA_CORE_DLL, max_depth=5):
            raise RuntimeError(
                "未检测到 Fika 客户端插件 Fika.Core.dll：请提供官方 Fika Plugin 压缩包（或确保已有目录已安装 Fika）；"
                "Fika Headless 依赖 Fika-Plugin，缺少它时无头端只会是普通客户端，部署已停止"
            )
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

    def _step_lan_config(self) -> None:
        idx = 5
        cfg, root = self.config, self.config.target_dir
        if cfg.mode == Mode.STANDALONE and not cfg.fika_local:
            self._end(idx, "skipped")
            return
        self._begin(idx)
        assert root
        if cfg.mode == Mode.FIKA_HOST:
            self.report.patched_files = patch_server_for_lan(
                root, self._server_backend_ip(root), cfg.port, self._log
            )
        elif cfg.mode == Mode.FIKA_CLIENT:
            # 客户端不修改任何 Fika 配置文件，只在 SPT.Launcher 服务器列表自动登记 Fika 服务器
            ip = effective_backend_ip(root, cfg.lan_ip)
            if not is_valid_server_ip(ip):
                raise ValueError("请先填写有效的服务端 IP（客户端将据此自动登记 Fika 服务器）")
            self.report.patched_files = ensure_launcher_server(
                root, ip, cfg.port, self._log
            )
        elif cfg.mode == Mode.STANDALONE and cfg.local_headless:
            # 单机版 Fika + 本地 Headless：本机即服务端，同样统一使用服务端 IP
            self.report.patched_files = patch_server_for_lan(
                root, self._server_backend_ip(root), cfg.port, self._log
            )
            self._log("单机版 Fika 配置：已按服务端 IP 设置 Fika 参数", "info")
        self._end(idx)

    def _server_backend_ip(self, root: Path) -> str:
        """服务端自己访问后端（以及对外声明后端）应使用的 IP。

        服务端 IP 唯一来源：用户填写的 ip_host（网络共享 / UNC 目标自动取服务端主机 IP）。
        绝不把运行工具机器的客户端本机 IP 写进服务端配置。
        """
        ip = effective_backend_ip(root, self.config.lan_ip)
        return ip if is_valid_server_ip(ip) else "127.0.0.1"

    def _step_firewall(self) -> None:
        idx = 6
        if self.config.mode != Mode.FIKA_HOST or not self.config.configure_firewall:
            self._end(idx, "skipped")
            return
        if is_network_path(self.config.target_dir):
            msg = (
                f"部署目录位于网络共享/另一台电脑，无法代为配置对方电脑的防火墙；"
                f"请在服务端电脑手动放行 TCP {self.config.port}（入站/出站）"
            )
            self.report.warnings.append(msg)
            self._log(msg, "warn")
            self._end(idx, "skipped")
            return
        self._begin(idx)
        ok = apply_firewall_rule(self.config.port, self._log)
        if not ok:
            self.report.warnings.append(
                f"防火墙规则未自动创建；请手动放行 TCP {self.config.port} 入站/出站"
            )
        self._end(idx)

    def _wait_for_manual_headless(self, root: Path, ip: str) -> bool:
        """网络共享目标不能远程启动 SPT.Server.exe：暂停并循环等待用户手动生成配置。"""
        attempt = 0
        server_exe = self.report.server_exe
        server_location = "所选 SPT 目录下的 SPT_Runtime（或 SPT.Server.exe 所在目录）"
        if server_exe is not None:
            try:
                rel_parent = server_exe.parent.relative_to(root)
                server_location = (
                    "所选 SPT 目录本身"
                    if str(rel_parent) == "."
                    else f"所选 SPT 目录下的 {rel_parent}"
                )
            except ValueError:
                pass
        while True:
            self._check_cancel()
            headless_cfg = _find_files(root, HEADLESS_CONFIG_FILE, exclude_bepinex=True, max_depth=10)
            # 官方新版只需 HeadlessConfig.json（由 SPT.Server.exe 首次启动生成）；
            # Start_headless_*.ps1 是旧版/可选脚本，不再作为必需条件。
            if headless_cfg:
                if attempt:
                    self._log(
                        f"已检测到服务端生成的 Headless 配置：{headless_cfg[0].relative_to(root)}",
                        "ok",
                    )
                return True

            attempt += 1
            if attempt > 1:
                self._log(
                    "仍未检测到 HeadlessConfig.json，将继续暂停等待；"
                    "请确认服务端已在服务端电脑启动完成并生成文件",
                    "warn",
                )
            if self.cb.confirm is None:
                raise RuntimeError(
                    "部署目录位于网络共享/另一台电脑，本工具不能远程启动对方电脑的 SPT.Server.exe 来生成 Headless 配置。"
                    "请在服务端电脑上手动运行一次 SPT.Server.exe，等待生成 HeadlessConfig.json 后重新部署。"
                )

            prefix = (
                "上次确认后仍未检测到 HeadlessConfig.json。\n\n"
                if attempt > 1
                else ""
            )
            message = (
                f"{prefix}部署目录位于网络共享/另一台电脑：\n{root}\n\n"
                "本工具不能从这里启动那台电脑上的程序。请在服务端电脑本机手动完成：\n"
                f"1. 打开上面这个目录在服务端电脑上的本机路径；进入「{server_location}」后运行 SPT.Server.exe；\n"
                "2. 等待控制台出现 Server has started, happy playing，"
                "并确认 Fika 已生成 HeadlessConfig.json（通常在 assets\\scripts\\<档案 UID> 下）；\n"
                "3. 生成后关闭服务端窗口；\n"
                "4. 回到这里点击「已生成，继续检测」。\n\n"
                "程序会立即检测 HeadlessConfig.json，并把它复制到 FikaHeadlessManager.exe 同目录（游戏根目录）；"
                "若仍未生成，会继续暂停并再次提示；检测到后才会继续写配置和生成报告。\n"
                "后续需要运行的无头客户端（Start_Fika_Server.bat / FikaHeadlessManager.exe）和防火墙设置，也请你在服务端电脑手动操作。"
            )
            self.cb.progress(90, "等待手动生成 Headless 配置 · 请在服务端电脑运行 SPT.Server.exe")
            if not self.cb.confirm("需要在服务端电脑上手动生成 Headless 配置", message):
                raise InterruptedError("用户取消了等待手动生成 Headless 配置")

    def _step_headless(self) -> None:
        idx = 7
        cfg, root = self.config, self.config.target_dir
        assert root
        host_headless = cfg.mode == Mode.FIKA_HOST and cfg.headless
        local_headless = cfg.mode == Mode.STANDALONE and cfg.fika_local and cfg.local_headless
        # 仅重配 IP 模式不重新部署 Headless，只更新已有配置（若有无头目录则一并更新脚本/配置）
        wants_headless = (host_headless or local_headless) and not cfg.reconfigure_only
        if not (wants_headless or (cfg.reconfigure_only and cfg.mode == Mode.FIKA_HOST)):
            self._end(idx, "skipped")
            return
        self._begin(idx)
        ip = self._server_backend_ip(root)
        self.report.lan_ip = ip

        headless_dir: Path | None = Path(cfg.headless_dir) if cfg.headless_dir else None
        headless_in_root = False
        creating_copy = False
        if cfg.mode == Mode.FIKA_HOST:
            if headless_dir is not None:
                headless_in_root = headless_dir.resolve() == root.resolve()
                if not headless_in_root:
                    self._log(f"使用指定的独立无头客户端目录：{headless_dir}", "info")
            elif cfg.reconfigure_only:
                # 兼容旧部署：若存在独立的 <root>-Headless 且装有 Fika.Headless.dll，则继续使用它
                legacy_headless = root.parent / (root.name + "-Headless")
                if legacy_headless.is_dir() and _find_files(
                    legacy_headless, FIKA_HEADLESS_DLL, exclude_bepinex=False, max_depth=6
                ):
                    headless_dir = legacy_headless
                    self._log(f"仅重配模式：沿用已有独立无头客户端目录：{legacy_headless}", "info")
                else:
                    headless_dir = root
                    headless_in_root = bool(
                        _find_files(root, FIKA_HEADLESS_DLL, exclude_bepinex=False, max_depth=6)
                    )
            else:
                # 官方 Remote Headless 方式：服务端主机的 SPT+Fika 游戏目录本身就是无头客户端，不创建副本
                headless_dir = root
                headless_in_root = True
                self._log(
                    "Remote Headless 官方方式：直接把 Fika Headless 装进当前 SPT 游戏目录作为无头客户端，不创建 -Headless 副本",
                    "info",
                )
        else:
            # 单机版本地 Headless（同一台电脑既玩游戏又开无头）：官方 Local Headless 要求独立客户端副本
            if headless_dir is None and not cfg.reconfigure_only:
                dest = root.parent / (root.name + "-Headless")
                complete_copy = (
                    dest.is_dir()
                    and (dest / HEADLESS_COPY_MARKER).is_file()
                    and (dest / CLIENT_EXE).is_file()
                )
                if complete_copy:
                    headless_dir = dest
                    self._log(f"复用已完成的独立无头客户端目录：{dest}", "info")
                else:
                    creating_copy = True
                    headless_dir = dest

        # 创建副本前先确认官方组件确实可用：Fika Headless 是依赖 Fika-Plugin 的客户端 BepInEx 插件，
        # 只有游戏本体副本不算 Headless。缺包时立即停止，绝不留下一个“看起来像无头端”的普通副本。
        if wants_headless:
            probe_dirs: list[Path] = []
            if headless_dir is not None and headless_dir.is_dir():
                probe_dirs.append(headless_dir)
            if creating_copy or not probe_dirs:
                probe_dirs.append(root)

            def _present(dirs: list[Path], names: tuple[str, ...]) -> bool:
                return any(
                    _find_files(d, name, exclude_bepinex=False, max_depth=6)
                    for d in dirs
                    for name in names
                )

            if not cfg.fika_headless and not _present(
                probe_dirs, (FIKA_HEADLESS_DLL, FIKA_HEADLESS_DLL + ".disabled")
            ):
                raise RuntimeError(
                    "缺少 Fika Headless 插件包（Fika.Headless.dll）：Fika Headless 是依赖 Fika-Plugin 的 BepInEx 客户端插件，"
                    "不是服务端 Mod。请在「Fika Headless · 无头插件 zip」处选择 project-fika/Fika-Headless 的官方 Release zip"
                    "（或确保当前无头客户端目录中已经安装）；不会创建游戏副本。"
                )
            manager_in_headless_zip = bool(
                cfg.fika_headless and inspect_fika_archive(cfg.fika_headless).has_manager_exe
            )
            if not cfg.fika_manager and not manager_in_headless_zip and not _present(probe_dirs, (HEADLESS_MANAGER_EXE,)):
                raise RuntimeError(
                    "缺少 Fika Headless Manager（FikaHeadlessManager.exe）：无头客户端还需要官方 Fika-Headless-Manager 来启动。"
                    "请在「Fika Headless Manager · 无头启动器 zip」处选择其官方 Release zip（或确保当前无头客户端目录中已安装）。"
                )

        if creating_copy:
            dest = headless_dir or root.parent / (root.name + "-Headless")
            if dest.is_dir():
                self._log(f"发现未完成或旧版无头客户端目录，将补齐并校验：{dest}", "warn")
            else:
                self._log(f"准备独立无头客户端目录：{dest}（从主客户端复制）", "info")
                if cfg.existing_install:
                    self._log(
                        "提示：无头客户端目录会复制主客户端现有内容。若主客户端装了非 Fika 的普通 Mod，"
                        "官方建议无头端只保留 Fika 与明确支持 Headless 的 Mod；更稳妥的做法是另选干净的独立无头客户端目录。",
                        "warn",
                    )
            headless_dir = create_headless_copy(
                root,
                dest,
                log=self._log,
                on_progress=lambda pct, label: self.cb.progress(pct * 0.35, label),
                cancel_check=self.cb.cancel_check,
            )

        if headless_dir is not None:
            self.report.headless_dir = headless_dir

        if headless_dir is not None and not cfg.reconfigure_only:
            headless_resolved = headless_dir.resolve()
            root_resolved = root.resolve()
            nested = (
                root_resolved in headless_resolved.parents
                or headless_resolved in root_resolved.parents
            )
            if headless_resolved == root_resolved and not headless_in_root:
                raise RuntimeError("无头客户端目录不能与日常游戏客户端目录相同；已停止部署")
            if headless_resolved != root_resolved and nested:
                raise RuntimeError("无头客户端目录必须是独立目录，不能与主游戏目录互相包含；已停止部署")
            if not headless_in_root:
                self._log(f"使用独立无头客户端目录：{headless_dir}（不会把日常游戏客户端当作无头端）", "info")

            # 独立无头客户端需要同版本 Fika-Plugin；Remote Headless 直接使用 root，已在上一步安装过
            if cfg.fika_plug and not headless_in_root:
                self._install_fika_cached(
                    cfg.fika_plug,
                    headless_dir,
                    "plug",
                    component="plug",
                    on_progress=lambda pct, label: self.cb.progress(35 + pct * 0.15, label),
                    cancel_check=self.cb.cancel_check,
                )
            if cfg.fika_headless:
                self._install_fika_cached(
                    cfg.fika_headless,
                    headless_dir,
                    "headless",
                    component="headless",
                    on_progress=lambda pct, label: self.cb.progress(50 + pct * 0.35, label),
                    cancel_check=self.cb.cancel_check,
                )
            if cfg.fika_manager:
                self.cb.progress(85, "安装 Fika Headless Manager…")
                self._install_fika_cached(
                    cfg.fika_manager,
                    headless_dir,
                    "manager",
                    component="manager",
                    cancel_check=self.cb.cancel_check,
                )

            # 未提供 Plugin 包时，若主目录已有 Fika.Core.dll，只补该插件文件到无头目录，
            # 绝不复制整个 BepInEx（避免把主客户端不兼容的普通 Mod 带入无头端）
            if not _find_files(headless_dir, FIKA_CORE_DLL, exclude_bepinex=False, max_depth=6):
                root_cores = _find_files(root, FIKA_CORE_DLL, exclude_bepinex=False, max_depth=6)
                if root_cores:
                    src_core = root_cores[0]
                    try:
                        rel_core = src_core.relative_to(root)
                    except ValueError:
                        rel_core = Path("BepInEx") / "plugins" / "fika" / FIKA_CORE_DLL
                    dst_core = headless_dir / rel_core
                    dst_core.parent.mkdir(parents=True, exist_ok=True)
                    if dst_core.exists():
                        dst_core.unlink()
                    shutil.copy2(src_core, dst_core)
                    self._log(
                        f"已把主目录的 {FIKA_CORE_DLL} 补到无头客户端目录：{dst_core.relative_to(headless_dir)}",
                        "ok",
                    )

        # 安装后校验：独立无头客户端必须同时拥有 Fika.Core、Fika.Headless（已启用或待配置阶段启用）与 Headless Manager
        core_files: list[Path] = []
        headless_files: list[Path] = []
        headless_disabled_files: list[Path] = []
        manager_files: list[Path] = []
        if headless_dir is not None and headless_dir.is_dir():
            core_files = _find_files(headless_dir, FIKA_CORE_DLL, exclude_bepinex=False, max_depth=6)
            headless_files = _find_files(headless_dir, FIKA_HEADLESS_DLL, exclude_bepinex=False, max_depth=6)
            headless_disabled_files = _find_files(
                headless_dir, FIKA_HEADLESS_DLL + ".disabled", exclude_bepinex=False, max_depth=6
            )
            manager_files = _find_files(headless_dir, HEADLESS_MANAGER_EXE, exclude_bepinex=False, max_depth=4)
        missing: list[str] = []
        if not core_files:
            missing.append(f"{FIKA_CORE_DLL}（Fika-Plugin）")
        if not headless_files and not headless_disabled_files:
            missing.append(f"{FIKA_HEADLESS_DLL}（Fika-Headless）")
        if not manager_files:
            missing.append(f"{HEADLESS_MANAGER_EXE}（Fika Headless Manager）")
        if missing:
            msg = (
                f"无头客户端目录尚未就绪（{headless_dir or '未确定目录'}）：缺少 "
                + "、".join(missing)
                + "。Fika Headless 是依赖 Fika-Plugin 的客户端 BepInEx 插件，需要 Fika.Core.dll、Fika.Headless.dll 与 FikaHeadlessManager.exe；"
                "请补齐对应官方组件包后重新部署。"
            )
            if wants_headless:
                raise RuntimeError(msg)
            self.report.warnings.append(msg)
            self._log(msg, "warn")
        else:
            self.report.headless_manager = manager_files[0]
            self._log(
                f"无头客户端组件齐备：{FIKA_CORE_DLL} + {FIKA_HEADLESS_DLL} + {HEADLESS_MANAGER_EXE} → {headless_dir}",
                "ok",
            )

        bootstrap_ok = True
        headless_configs_present = bool(
            _find_files(root, HEADLESS_CONFIG_FILE, exclude_bepinex=True, max_depth=10)
        )
        network_target = is_network_path(root)
        if wants_headless and not cfg.reconfigure_only and not headless_configs_present:
            if network_target:
                self._log(
                    "部署目录是网络共享/另一台电脑：不会尝试启动远端的 SPT.Server.exe；"
                    "部署暂停，等待你在服务端电脑手动运行一次 SPT.Server.exe 生成 Headless 配置…",
                    "warn",
                )
                self.cb.progress(90, "等待手动生成 Headless 配置 · 请到服务端电脑运行 SPT.Server.exe")
                bootstrap_ok = self._wait_for_manual_headless(root, ip)
                # 服务端刚生成的脚本/配置需要重新应用局域网 IP，再继续后续配置步骤
                self.report.patched_files.extend(
                    p
                    for p in patch_server_for_lan(root, ip, cfg.port, self._log)
                    if p not in self.report.patched_files
                )
                self._log("已检测到 HeadlessConfig.json，继续后续配置…", "ok")
            elif cfg.bootstrap_server:
                self.cb.progress(90, "自动首启 SPT.Server.exe 生成 Headless 配置…")
                result = bootstrap_server_configs(
                    root,
                    log=self._log,
                    timeout=120.0,
                    cancel_check=self.cb.cancel_check,
                )
                # 取消时 bootstrap 会关闭服务端并返回 ok=False；这里立即按取消处理，不继续写警告/配置
                self._check_cancel()
                bootstrap_ok = result.ok
                if result.ok:
                    self._log(result.message, "ok")
                    # 服务端新生成的脚本需要再应用一次局域网 IP
                    self.report.patched_files.extend(p for p in patch_server_for_lan(root, ip, cfg.port, self._log) if p not in self.report.patched_files)
                else:
                    msg = result.message + "；请手动启动一次 SPT.Server.exe 后到「环境检测与工具 → 应用 IP 配置」补齐"
                    self.report.warnings.append(msg)
                    self._log(msg, "warn")

        headless_patched = configure_headless(
            root,
            ip,
            cfg.port,
            alias=cfg.headless_alias,
            headless_dir=headless_dir,
            headless_in_root=headless_in_root,
            server_exe=self.report.server_exe,
            log=self._log,
        )
        self.report.patched_files.extend(p for p in headless_patched if p not in self.report.patched_files)
        enabled_after_config = bool(
            headless_dir is not None
            and _find_files(headless_dir, FIKA_HEADLESS_DLL, exclude_bepinex=False, max_depth=6)
        )
        self.report.headless_ready = not missing and headless_dir is not None and enabled_after_config
        if wants_headless and not self.report.headless_ready:
            raise RuntimeError(
                f"无头客户端未能启用 {FIKA_HEADLESS_DLL}：请检查 {headless_dir} 中的插件文件与包版本后重新部署"
            )
        if not cfg.reconfigure_only and bootstrap_ok and not (
            _find_files(root, HEADLESS_CONFIG_FILE, exclude_bepinex=True, max_depth=10)
        ):
            msg = (
                "首次运行提醒：fika.jsonc 已自动配置（含 forceIp / amount / generate）；"
                "但 HeadlessConfig.json 由 Fika 服务端首次启动 SPT.Server.exe 时生成，"
                "当前尚不存在。请先运行一次 SPT.Server.exe 并关闭，再到「环境检测与工具 → 应用 IP 配置」"
                "选择本目录点一次，即可自动把档案配置复制到游戏根目录。"
            )
            self.report.warnings.append(msg)
            self._log(msg, "warn")
        self._end(idx)

    def _step_report(self) -> None:
        idx = 8
        self._begin(idx)
        assert self.config.target_dir
        report_file = write_report(self.report)
        self._log(f"已生成部署说明：{report_file}", "ok")
        if self.config.start_server_after and not self.config.reconfigure_only:
            if is_network_path(self.config.target_dir):
                self._log(
                    "部署目录位于网络共享/另一台电脑，不自动启动 SPT.Server.exe；请在服务端电脑手动启动",
                    "warn",
                )
            else:
                server = self.report.server_exe
                if server and server.is_file():
                    try:
                        subprocess.Popen([str(server)], cwd=str(server.parent))
                        self._log(f"已启动服务端：{server.name}", "ok")
                    except OSError as exc:
                        self._log(f"启动服务端失败：{exc}", "warn")
        self._end(idx)
