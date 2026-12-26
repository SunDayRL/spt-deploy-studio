"""本机环境检测：压缩包工具、.NET 运行库、局域网 IP、磁盘空间。"""

from __future__ import annotations

import ipaddress
import os
import re
import shutil
import socket
import subprocess
import zipfile
from pathlib import Path

from spt_deploy_studio.constants import REQUIRED_DOTNET_MAJOR

CANDIDATE_7Z = (
    Path(r"C:\Program Files\7-Zip\7z.exe"),
    Path(r"C:\Program Files (x86)\7-Zip\7z.exe"),
    Path(r"C:\7-Zip\7z.exe"),
)

CANDIDATE_BANDIZIP = (
    Path(r"C:\Program Files\Bandizip\bz.exe"),
    Path(r"C:\Program Files (x86)\Bandizip\bz.exe"),
)

CANDIDATE_WINRAR = (
    Path(r"C:\Program Files\WinRAR\WinRAR.exe"),
    Path(r"C:\Program Files (x86)\WinRAR\WinRAR.exe"),
)


def find_7zip() -> Path | None:
    """查找可用的 7-Zip 命令行程序。"""
    for path in CANDIDATE_7Z:
        if path.is_file():
            return path
    found = shutil.which("7z") or shutil.which("7zz")
    if found:
        return Path(found)
    if os.name == "nt":
        try:
            import winreg

            for hive, key in (
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\7-Zip"),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\7-Zip"),
            ):
                with winreg.OpenKey(hive, key) as reg:
                    location = winreg.QueryValueEx(reg, "Path")[0]
                    candidate = Path(location) / "7z.exe"
                    if candidate.is_file():
                        return candidate
        except OSError:
            pass
    return None


def find_bandizip() -> Path | None:
    for path in CANDIDATE_BANDIZIP:
        if path.is_file():
            return path
    return None


def find_winrar() -> Path | None:
    for path in CANDIDATE_WINRAR:
        if path.is_file():
            return path
    return None


def detect_local_ipv4() -> list[str]:
    """返回本机可用的局域网 IPv4 地址（去重、排除回环与 APIPA）。"""
    ips: list[str] = []

    # 通过 UDP connect 获取默认出口网卡地址（不会真正发包）
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            primary = sock.getsockname()[0]
            if primary and not primary.startswith("127."):
                ips.append(primary)
    except OSError:
        pass

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            addr = info[4][0]
            if addr and addr not in ips:
                ips.append(addr)
    except OSError:
        pass

    result = []
    for raw in ips:
        try:
            addr = ipaddress.IPv4Address(raw)
        except ValueError:
            continue
        if addr.is_loopback or addr.is_link_local or addr.is_unspecified:
            continue
        if str(addr) not in result:
            result.append(str(addr))
    return result


def is_valid_ipv4(value: str) -> bool:
    try:
        addr = ipaddress.IPv4Address(value.strip())
    except ValueError:
        return False
    return not (addr.is_loopback or addr.is_unspecified or addr.is_multicast)


def is_valid_server_ip(value: str) -> bool:
    """服务端 IP 允许 127.0.0.1 与 0.0.0.0（默认本地/全网卡），拒绝组播与非法地址。"""
    try:
        addr = ipaddress.IPv4Address(value.strip())
    except ValueError:
        return False
    return not addr.is_multicast


def is_ascii_path(path: Path | str) -> bool:
    """SPT 社区明确要求路径不能含中文/非 ASCII 字符。"""
    return all(ord(ch) < 128 for ch in str(path))


def free_space_gb(path: Path | str) -> float:
    p = Path(path)
    while not p.exists() and p != p.parent:
        p = p.parent
    usage = shutil.disk_usage(p)
    return usage.free / (1024**3)


def estimate_extracted_size(archive: Path) -> int:
    """估算压缩包解压后大小（zip 精确统计，其他格式按 2.2 倍估算）。"""
    suffix = archive.suffix.lower()
    if suffix == ".zip":
        try:
            with zipfile.ZipFile(archive) as zf:
                return sum(info.file_size for info in zf.infolist())
        except (zipfile.BadZipFile, OSError):
            pass
    return archive.stat().st_size * 2


def check_dotnet_components() -> tuple[bool, bool, str]:
    """分别检查 .NET 10 与 ASP.NET Core 10 运行库。"""
    exe = shutil.which("dotnet")
    if not exe:
        return False, False, "未检测到 dotnet 命令"
    try:
        proc = subprocess.run(
            [exe, "--list-runtimes"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        output = proc.stdout
    except (OSError, subprocess.SubprocessError) as exc:
        return False, False, f"无法查询 .NET 运行库：{exc}"

    has_core = bool(re.search(rf"Microsoft\.NETCore\.App\s+{re.escape(REQUIRED_DOTNET_MAJOR)}", output))
    has_asp = bool(re.search(rf"Microsoft\.AspNetCore\.App\s+{re.escape(REQUIRED_DOTNET_MAJOR)}", output))
    if has_core and has_asp:
        return True, True, "已安装 .NET 10.0.X 与 ASP.NET 10.0.X 运行库"
    missing = []
    if not has_core:
        missing.append("Microsoft.NETCore.App 10.0.X")
    if not has_asp:
        missing.append("Microsoft.AspNetCore.App 10.0.X")
    return has_core, has_asp, "缺少运行库：" + "、".join(missing)


def check_dotnet_runtime() -> tuple[bool, str]:
    """检查是否安装 .NET 10 / ASP.NET 10 运行库。"""
    has_core, has_asp, msg = check_dotnet_components()
    return has_core and has_asp, msg


def environment_summary() -> dict[str, object]:
    """供「环境检测」页面展示。"""
    seven_zip = find_7zip()
    core_ok, asp_ok, dotnet_msg = check_dotnet_components()
    return {
        "seven_zip": seven_zip,
        "bandizip": find_bandizip(),
        "winrar": find_winrar(),
        "dotnet_core_ok": core_ok,
        "dotnet_asp_ok": asp_ok,
        "dotnet_ok": core_ok and asp_ok,
        "dotnet_msg": dotnet_msg,
        "local_ips": detect_local_ipv4(),
    }
