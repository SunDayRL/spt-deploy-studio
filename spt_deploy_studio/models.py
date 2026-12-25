"""数据模型与部署结果。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


class Mode:
    STANDALONE = "standalone"
    FIKA_HOST = "fika_host"
    FIKA_CLIENT = "fika_client"


@dataclass
class DeployConfig:
    mode: str = Mode.STANDALONE
    client_archive: Path | None = None
    server_archive: Path | None = None
    target_dir: Path | None = None
    lan_ip: str = ""
    port: int = 6969
    # Fika 三分包（用户实践推荐：plug + server + headless）
    fika_plug: Path | None = None
    fika_server: Path | None = None
    fika_headless: Path | None = None
    fika_manager: Path | None = None
    # 旧版合并包 / Installer（保留兼容）
    fika_pack: Path | None = None
    # 单机版 Fika 配置
    fika_local: bool = False
    local_headless: bool = False
    # 局域网版 · 服务端 + Headless
    headless: bool = True
    # 兼容旧字段，已不参与流程：FIKA_HOST 直接使用目标 SPT 目录；单机本地 Headless 才需要独立无头目录
    headless_copy: bool = True
    # 可选：无头端改用另一个已解压好的独立 SPT+Fika 客户端目录。
    # None 时：FIKA_HOST 直接使用目标 SPT 目录（官方 Remote Headless，不创建副本）；
    #          单机本地 Headless 才自动创建 <游戏目录>-Headless 副本。
    headless_dir: Path | None = None
    bootstrap_server: bool = True
    headless_alias: str = "Headless-1"
    configure_firewall: bool = True
    overwrite: bool = True
    start_server_after: bool = False
    # 仅重配 IP 模式
    reconfigure_only: bool = False
    # 直接使用已经解压好的 SPT 游戏目录：跳过客户端/服务端压缩包解压，直接部署 Fika 组件与配置
    existing_install: bool = False


@dataclass
class DeployReport:
    mode: str
    target_dir: Path
    lan_ip: str = ""
    port: int = 6969
    client_exe: Path | None = None
    server_exe: Path | None = None
    launcher_exe: Path | None = None
    headless_manager: Path | None = None
    headless_dir: Path | None = None
    headless_ready: bool = False
    patched_files: list[Path] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    report_file: Path | None = None
    elapsed_seconds: float = 0.0
