"""生成部署说明文件，便于用户按社区推荐顺序启动。"""

from __future__ import annotations

from pathlib import Path

from spt_deploy_studio.constants import (
    ARTICLE_FIKA_48982_URL,
    ARTICLE_INSTALL_URL,
    ARTICLE_SPLIT_URL,
    WIKI_REMOTE_HEADLESS_URL,
    WIKI_SERVER_CONFIG_URL,
)
from spt_deploy_studio.models import DeployReport, Mode


def build_report_text(report: DeployReport) -> str:
    lines = [
        "SPT Deploy Studio · 部署说明",
        "=" * 56,
        f"部署模式：{_mode_name(report.mode)}",
        f"部署目录：{report.target_dir}",
        f"局域网地址：{report.lan_ip or '（未配置）'}:{report.port}",
        "",
        "【已定位的关键文件】",
        f"  客户端：{report.client_exe or '未找到'}",
        f"  服务端：{report.server_exe or '未找到'}",
        f"  启动器：{report.launcher_exe or '未找到'}",
        f"  无头管理器：{report.headless_manager or '未找到'}",
    ]
    if report.headless_dir:
        lines.append(f"  无头副本目录：{report.headless_dir}")
    lines.append("")

    if report.patched_files:
        lines.append("【已修改的配置文件（原文件已备份为 .spt_deploy_bak）】")
        for p in report.patched_files:
            lines.append(f"  - {p}")
        lines.append("")

    if report.mode == Mode.STANDALONE:
        lines += [
            "【启动顺序】",
            "  1. 运行 SPT_Runtime\\SPT.Server.exe（不要关闭服务端窗口）",
            "  2. 等待控制台出现 Server has started, happy playing",
            "  3. 运行 SPT.Launcher.exe 进入游戏",
            "",
            "【注意事项】",
            "  - 路径不要包含中文；不要用 Windows 自带解压覆盖游戏文件",
            "  - 需要安装最新版 .NET 10.0.X 与 ASP.NET 10.0.X 运行库",
            "  - 物理内存建议 >= 32GB，虚拟内存设为物理内存的 1~1.2 倍",
            "  - 不要用鼠标点击服务端控制台窗口（会卡住），按回车或重开服务端",
            "  - 不要开启加速器全局模式，也不要用离线版客户端登录线上服",
        ]
    elif report.mode == Mode.FIKA_HOST:
        lines += [
            "【服务器 / 无头主机启动顺序（推荐）】",
            "  1. 本机运行 SPT.Server.exe，等待 Server has started, happy playing",
            "  2. 以管理员身份运行 Fika-Installer.exe：Install Fika → Advanced options → Install Fika Headless → Create a new headless profile",
            "  3. 运行 Fika Headless Manager（启动无头客户端，等待加载完成，不要关闭两个控制台窗口）",
            "  4. 让游戏机启动 SPT.Launcher.exe，确认服务端地址为本机局域网 IP",
            "  5. 游戏内 Host Raid → 勾选 Use Headless Host → Start → 等待队友加入 → Start Raid",
            "",
            "【无头端 Mod 原则】",
            "  - 无头端仅装 AI / 刷怪 / 明确声明支持 Headless 的 Mod",
            "  - 不要装内存清理、画面优化等客户端性能类 Mod",
            "  - 主机与所有客户端的 SPT、Fika 版本和 Fika.Core.dll 必须完全一致",
            "  - 建议路由器为本机分配静态局域网 IP，避免重启后变更",
            "  - 防火墙需放行 TCP 6969（入站/出站）",
        ]
    else:
        lines += [
            "【局域网客户端启动顺序】",
            f"  1. 确认服务器主机 ({report.lan_ip}:{report.port}) 已启动 SPT.Server.exe 与无头端",
            "  2. 运行本机 SPT.Launcher.exe；若设置页 URL 仍为 127.0.0.1，请手动改为服务器局域网 IP",
            "  3. 选择角色进入游戏，在主菜单确认左下角显示 FIKA 版本与 Online players 组件",
            "  4. 由主机或房主创建/开启战局，加入即可",
            "",
            "【排错提示】",
            "  - 连不上：检查两台电脑在同一局域网、服务端 IP 与防火墙 6969 端口",
            "  - 进游戏看不到 Fika：确认所有机器的 Fika.Core.dll 完全相同",
            "  - 卡松树/闪退：启动器设置里清理缓存与还原游戏设置，检查 .NET 10 运行库",
        ]

    if report.warnings:
        lines += ["", "【部署提示】"]
        lines.extend(f"  ! {w}" for w in report.warnings)

    lines += [
        "",
        "【参考资料】",
        f"  - SPT 5.0.0-48982 安装帖：{ARTICLE_INSTALL_URL}",
        f"  - 服务端/客户端分离部署：{ARTICLE_SPLIT_URL}",
        f"  - 48982 Fika 3.0 修复说明：{ARTICLE_FIKA_48982_URL}",
        f"  - Fika 官方远程无头端教程：{WIKI_REMOTE_HEADLESS_URL}",
        f"  - Fika 服务端配置说明：{WIKI_SERVER_CONFIG_URL}",
        "",
        f"耗时：{report.elapsed_seconds:.1f} 秒",
    ]
    return "\n".join(lines) + "\n"


def _mode_name(mode: str) -> str:
    return {
        Mode.STANDALONE: "单机版部署（可选单机版 Fika / 本地 Headless）",
        Mode.FIKA_HOST: "局域网版 Fika · 服务端 + Headless（PC A）",
        Mode.FIKA_CLIENT: "局域网版 Fika · 客户端部署（PC B）",
    }.get(mode, mode)


def write_report(report: DeployReport) -> Path:
    path = report.target_dir / "SPT部署说明.txt"
    path.write_text(build_report_text(report), encoding="utf-8")
    report.report_file = path
    return path
