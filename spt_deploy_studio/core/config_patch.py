"""SPT / Fika 配置文件读写、局域网 IP 注入、Fika 组件安装与防火墙。"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path

from spt_deploy_studio.constants import (
    FIKA_CORE_DLL,
    FIKA_SERVER_SCRIPT_MARKER,
    FIKA_SERVER_START_BAT,
    FIKA_HEADLESS_DLL,
    FIKA_INSTALLER_EXE,
    FIKA_PLUGIN_DIR,
    HEADLESS_CONFIG_FILE,
    LEGACY_HEADLESS_START_BAT,
    SERVER_EXE,
)
from spt_deploy_studio.core.archive import extract_archive, merge_tree
from spt_deploy_studio.core.environment import detect_local_ipv4
from spt_deploy_studio.core.paths import is_network_path, unc_host


def effective_backend_ip(root: Path, ip: str) -> str:
    """网络共享目标强制换算为服务端自己的 IP，杜绝把运行工具机器的本机 IP 写进服务端配置。"""
    if not is_network_path(root):
        return ip
    host = unc_host(root)
    if not host:
        return "127.0.0.1"
    try:
        import ipaddress

        ipaddress.IPv4Address(host)
        return host
    except ValueError:
        pass
    try:
        import socket

        resolved = socket.gethostbyname(host)
        if resolved not in detect_local_ipv4():
            return resolved
    except OSError:
        pass
    return host


def headless_force_ip(ip: str) -> str:
    """Fika 的三个关键 IP 统一使用服务端 IP。

    fika.jsonc 的 forceIp、HeadlessConfig.json 的 BackendUrl、com.fika.core.cfg 的
    ForceIP 默认都是 127.0.0.1，但有时 Headless 无法识别，因此全部设置为服务端 IP。
    调用方传入的 ip 已经是服务端 IP（网络共享目标按 UNC 主机换算）。
    """
    return ip


def ensure_launcher_server(root: Path, ip: str, port: int, log: LogFn | None = None) -> list[Path]:
    """在 SPT.Launcher 的服务器列表中自动登记 Fika 服务器（幂等）。

    LauncherSettings.json 的 Servers 数组元素格式（SPT.Launcher）：
      {"Name": "...", "IpAddress": "127.0.0.1:6969", "ServerId": "...", "Locked": false}
    地址取自服务端 IP（UNC 目标自动换算为共享主机 IP，本机为 127.0.0.1）。
    """
    import json

    settings_path = next(
        (
            candidate for candidate in (
                root / "SPT_Runtime" / "user" / "Launcher" / "LauncherSettings.json",
                root / "user" / "Launcher" / "LauncherSettings.json",
                root / "SPT" / "user" / "Launcher" / "LauncherSettings.json",
            )
            if candidate.is_file()
        ),
        None,
    )
    if settings_path is None:
        if log:
            log("未找到 LauncherSettings.json，跳过自动添加 Fika 服务器", "warn")
        return []

    address = f"{ip.strip() or '127.0.0.1'}:{port}"
    try:
        data = json.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        if log:
            log(f"读取 LauncherSettings.json 失败：{exc}", "warn")
        return []
    if not isinstance(data, dict):
        if log:
            log("LauncherSettings.json 格式异常，跳过自动添加 Fika 服务器", "warn")
        return []
    servers = data.get("Servers")
    if not isinstance(servers, list):
        servers = []
        data["Servers"] = servers
    for item in servers:
        if isinstance(item, dict) and str(item.get("IpAddress", "")).strip() == address:
            if log:
                log(f"启动器服务器列表已有 {address}，无需重复添加", "ok")
            return []
    servers.append({
        "Name": "Fika Server",
        "IpAddress": address,
        "ServerId": f"fika-{address}",
        "Locked": False,
    })
    backup_file(settings_path)
    settings_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if log:
        log(f"已在 SPT.Launcher 服务器列表自动添加 Fika Server（{address}）", "ok")
    return [settings_path]

LogFn = Callable[[str], None]

HEADLESS_COPY_MARKER = ".spt_deploy_headless_complete"


def backup_file(path: Path) -> Path | None:
    if not path.is_file():
        return None
    backup = path.with_name(path.name + ".spt_deploy_bak")
    if not backup.exists():
        shutil.copy2(path, backup)
    # 无头客户端目录与主目录可能通过硬链接共享文件；写入前先断开，避免改一端影响另一端。
    _detach_if_linked(path)
    return backup


def strip_jsonc_comments(text: str) -> str:
    """去除 JSONC 的 // 与 /* */ 注释，保留字符串内容。"""
    out: list[str] = []
    i, n = 0, len(text)
    in_string = False
    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                i += 1
                out.append(text[i])
            elif ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "/":
            i += 2
            while i < n and text[i] not in "\r\n":
                i += 1
        elif ch == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
        else:
            out.append(ch)
            i += 1
    cleaned = "".join(out)
    return re.sub(r",(\s*[}\]])", r"\1", cleaned)


def load_jsonc(path: Path) -> dict:
    data = json.loads(strip_jsonc_comments(path.read_text(encoding="utf-8-sig")))
    if not isinstance(data, dict):
        raise ValueError(f"配置文件不是 JSON 对象：{path}")
    return data


def dump_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=4) + "\n", encoding="utf-8")


def _find_files(root: Path, name: str, *, exclude_bepinex: bool = True, max_depth: int = 7) -> list[Path]:
    if not root.is_dir():
        return []
    base = len(root.parts)
    result: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        depth = len(Path(dirpath).parts) - base
        if depth >= max_depth:
            dirnames[:] = []
        if exclude_bepinex:
            dirnames[:] = [d for d in dirnames if d.lower() != "bepinex"]
        if name in filenames:
            result.append(Path(dirpath) / name)
    return sorted(result)


def _find_glob(root: Path, pattern: str, *, max_depth: int = 7) -> list[Path]:
    if not root.is_dir():
        return []
    base = len(root.parts)
    result: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        depth = len(Path(dirpath).parts) - base
        if depth >= max_depth:
            dirnames[:] = []
        for fn in filenames:
            if fnmatch.fnmatch(fn.lower(), pattern.lower()):
                result.append(Path(dirpath) / fn)
    return sorted(result)


def patch_server_for_lan(
    root: Path,
    ip: str,
    port: int,
    log: LogFn,
) -> list[Path]:
    """服务器主机：只设置 Fika 相关 IP（服务端 IP），不改动 SPT 官方配置。

    - fika.jsonc：headless.scripts.forceIp、server.SPT.http.ip/backendIp → 服务端 IP
    - HeadlessConfig.json：BackendUrl → https://<服务端IP>:<端口>（由 configure_headless 处理）
    - BepInEx/config/com.fika.core.cfg：Network → ForceIP → 服务端 IP
    - http.json / database/server.json 等 SPT 官方文件一概不涉及。
    """
    patched: list[Path] = []
    ip = effective_backend_ip(root, ip)

    # 0) 兼容修复：还原旧版本误改过的 database/server.json（存在 .spt_deploy_bak 时）
    for server_json in _find_files(root, "server.json"):
        parts = {p.lower() for p in server_json.parts}
        if "database" not in parts:
            continue
        backup = server_json.with_name(server_json.name + ".spt_deploy_bak")
        if not backup.is_file():
            continue
        try:
            current = server_json.read_text(encoding="utf-8-sig")
            original = backup.read_text(encoding="utf-8-sig")
            if current != original:
                shutil.copy2(backup, server_json)
                patched.append(server_json)
                log(f"已还原被旧版本修改的 SPT 数据库文件：{server_json.relative_to(root)}")
        except OSError as exc:
            log(f"[警告] 还原 {server_json} 失败：{exc}")

    # 1) fika.jsonc —— forceIp 与 server.SPT.http 均使用服务端 IP
    # 该文件由 Fika 服务端首次启动时生成；首次部署时按官方默认模板预生成，
    # 避免「服务器还没跑过 → 没有 fika.jsonc → Headless 参数写不进去」的死锁。
    fika_cfgs = _find_files(root, "fika.jsonc")
    if not fika_cfgs:
        fika_dir = None
        for pkg in _find_files(root, "package.json", max_depth=7):
            if pkg.parent.name.lower() == "fika-server":
                fika_dir = pkg.parent / "assets" / "configs"
                break
        if fika_dir is None:
            fika_dir = next(
                (
                    d for d in (
                        root / "SPT" / "user" / "mods" / "fika-server" / "assets" / "configs",
                        root / "SPT_Runtime" / "user" / "mods" / "fika-server" / "assets" / "configs",
                        root / "user" / "mods" / "fika-server" / "assets" / "configs",
                    ) if d.parent.parent.is_dir()
                ),
                root / "SPT" / "user" / "mods" / "fika-server" / "assets" / "configs",
            )
        fika_dir.mkdir(parents=True, exist_ok=True)
        generated = fika_dir / "fika.jsonc"
        generated.write_text(
            "{\n"
            '    "client": { "useBtr": true, "friendlyFire": true },\n'
            '    "server": {\n'
            '        "SPT": {\n'
            '            "http": {\n'
            f'                "ip": "{ip}",\n'
            f'                "port": {port},\n'
            f'                "backendIp": "{ip}",\n'
            f'                "backendPort": {port}\n'
            "            }\n"
            "        }\n"
            "    },\n"
            '    "headless": {\n'
            '        "profiles": { "amount": 1, "aliases": {} },\n'
            '        "scripts": {\n'
            '            "generate": true,\n'
            f'            "forceIp": "https://{headless_force_ip(ip)}:{port}"\n'
            "        }\n"
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        fika_cfgs = [generated]
        log(f"已按官方默认模板预生成 fika.jsonc：{generated.relative_to(root)}", "ok")

    for fika_cfg in fika_cfgs:
        try:
            data = load_jsonc(fika_cfg)
            backup_file(fika_cfg)
            spt = data.setdefault("server", {}).setdefault("SPT", {}).setdefault("http", {})
            spt["ip"] = ip
            spt["backendIp"] = ip
            headless = data.setdefault("headless", {})
            profiles = headless.setdefault("profiles", {})
            profiles["amount"] = max(1, int(profiles.get("amount", 0) or 0))
            scripts = headless.setdefault("scripts", {})
            scripts["generate"] = True
            scripts["forceIp"] = f"https://{headless_force_ip(ip)}:{port}"
            dump_json(fika_cfg, data)
            patched.append(fika_cfg)
            log(
                f"已配置 Fika Headless 参数：{fika_cfg.relative_to(root)} → "
                f"forceIp={scripts['forceIp']}, ip={ip}"
            )
        except (ValueError, OSError) as exc:
            log(f"[警告] 处理 {fika_cfg} 失败：{exc}")

    # 2) com.fika.core.cfg —— Network → ForceIP 设为服务端 IP
    patched.extend(patch_fika_core_cfg(root, ip, log))

    # 4) 旧版无头启动脚本中的 BackendUrl（仅兼容旧版）
    for ps1 in _find_glob(root, "Start_headless_*.ps1"):
        try:
            text = ps1.read_text(encoding="utf-8-sig")
            new_text, count = re.subn(
                r'(BackendUrl\s*=\s*")[^"]*(")',
                lambda m: f"{m.group(1)}https://{headless_force_ip(ip)}:{port}{m.group(2)}",
                text,
            )
            if count:
                backup_file(ps1)
                ps1.write_text(new_text, encoding="utf-8")
                patched.append(ps1)
                log(f"已更新无头启动脚本：{ps1.relative_to(root)} → https://{headless_force_ip(ip)}:{port}")
        except OSError as exc:
            log(f"[警告] 处理 {ps1} 失败：{exc}")

    if not patched:
        log("[提示] 未找到可修改的 Fika 配置文件；请先启动一次 SPT.Server.exe 生成 fika.jsonc，再点「仅重新应用 IP 配置」")
    return patched


def patch_fika_core_cfg(root: Path, ip: str, log: LogFn) -> list[Path]:
    """把 com.fika.core.cfg 的 Network → ForceIP 设为服务端 IP（文件不存在则跳过）。"""
    patched: list[Path] = []
    for cfg in _find_files(root, "com.fika.core.cfg", exclude_bepinex=False, max_depth=8):
        try:
            text = cfg.read_text(encoding="utf-8-sig")
            new_text, count = re.subn(
                r"(?im)^([ \t]*Force[ \t]*IP[ \t]*=[ \t]*)[^\r\n]*$",
                lambda m: f"{m.group(1)}{ip}",
                text,
            )
            if count == 0:
                # 若还没有 ForceIP 配置项，在 [Network] 段追加
                if re.search(r"(?im)^\[Network\]", new_text):
                    new_text = re.sub(
                        r"(?im)^(\[Network\][^\r\n]*\r?\n)",
                        lambda m: f"{m.group(1)}ForceIP = {ip}\n",
                        new_text,
                        count=1,
                    )
                    count = 1
                else:
                    new_text = text.rstrip() + f"\n\n[Network]\nForceIP = {ip}\n"
                    count = 1
            if new_text == text:
                continue
            backup_file(cfg)
            cfg.write_text(new_text, encoding="utf-8")
            patched.append(cfg)
            log(f"已设置 {cfg.relative_to(root)} → ForceIP={ip}", "ok")
        except OSError as exc:
            log(f"[警告] 处理 {cfg} 失败：{exc}")
    return patched



def copy_headless_configs(root: Path, log: LogFn) -> list[Path]:
    """社区要求：把 assets/scripts/<uid>/HeadlessConfig.json 复制到游戏根目录。"""
    copied: list[Path] = []
    for src in _find_files(root, HEADLESS_CONFIG_FILE, exclude_bepinex=True, max_depth=8):
        dst = root / HEADLESS_CONFIG_FILE
        if src.resolve() == dst.resolve():
            continue
        backup_file(dst)
        shutil.copy2(src, dst)
        copied.append(dst)
        log(f"已复制无头配置到游戏根目录：{dst.name}")
    return copied


def install_fika_pack(
    pack: Path,
    root: Path,
    log: LogFn,
    *,
    on_progress: Callable[[float, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> list[Path]:
    """安装 Fika 模组包（zip/7z）或复制 Fika-Installer.exe 到游戏根目录。"""
    changed: list[Path] = []
    if not pack.is_file():
        raise FileNotFoundError(f"找不到 Fika 文件：{pack}")

    if pack.suffix.lower() == ".exe":
        target = root / FIKA_INSTALLER_EXE
        backup_file(target)
        shutil.copy2(pack, target)
        changed.append(target)
        log(f"已复制 {FIKA_INSTALLER_EXE} 到游戏根目录；请以管理员身份运行，选择 Install Fika / Advanced → Install Fika Headless")
        return changed

    with tempfile.TemporaryDirectory(prefix="spt_fika_") as tmp:
        staging = Path(tmp)
        extract_archive(
            pack,
            staging,
            on_progress=on_progress or (lambda _p, _s: None),
            on_log=log,
            cancel_check=cancel_check,
        )
        # 找到真正的 BepInEx / SPT 根，容忍外层多套了一层目录
        candidates = [staging] + [p for p in staging.iterdir() if p.is_dir()]
        base = next((p for p in candidates if (p / "BepInEx").is_dir() or (p / "SPT").is_dir()), staging)
        for folder_name in ("BepInEx", "SPT", "user", "SPT_Data"):
            src = base / folder_name
            if src.is_dir():
                changed.extend(merge_tree(src, root / folder_name))
                log(f"已合并 Fika 目录：{folder_name}")
        for exe in base.glob("*.exe"):
            target = root / exe.name
            backup_file(target)
            shutil.copy2(exe, target)
            changed.append(target)
            log(f"已复制 Fika 工具：{exe.name}")

    # Fika.Headless.dll 若被放进主客户端，默认禁用，避免日常启动直接进入无头模式
    headless_dll = root / FIKA_PLUGIN_DIR / FIKA_HEADLESS_DLL
    if not headless_dll.is_file():
        alt = root / "BepInEx" / "plugins" / FIKA_HEADLESS_DLL
        if alt.is_file():
            headless_dll = alt
    if headless_dll.is_file():
        disabled = headless_dll if headless_dll.name.endswith(".disabled") else headless_dll.with_name(headless_dll.name + ".disabled")
        backup_file(disabled)
        headless_dll.rename(disabled)
        log(f"已禁用主客户端的 {FIKA_HEADLESS_DLL}（改为 .dll.disabled），独立无头客户端目录需单独启用")

    return changed


def apply_firewall_rule(port: int, log: LogFn) -> bool:
    """为 SPT.Server 放行 TCP 端口（需要管理员权限）。"""
    rule = f"SPT Deploy Studio TCP {port}"
    try:
        check = subprocess.run(
            ["netsh", "advfirewall", "firewall", "show", "rule", f"name={rule}"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if check.returncode != 0:
            add = subprocess.run(
                [
                    "netsh", "advfirewall", "firewall", "add", "rule",
                    f"name={rule}", "dir=in", "action=allow", "protocol=TCP",
                    f"localport={port}",
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if add.returncode == 0:
                log(f"已添加防火墙入站规则：TCP {port}（{rule}）")
                return True
            log(f"[警告] 防火墙规则创建失败（可能需要管理员权限）：{add.stderr.strip()}")
            return False
        log(f"防火墙规则已存在：TCP {port}")
        return True
    except (OSError, subprocess.SubprocessError) as exc:
        log(f"[警告] 无法配置防火墙：{exc}")
        return False


# ---------------- Headless 全量自动化 ----------------

HEADLESS_MANAGER_EXE = "FikaHeadlessManager.exe"
_DETACH_REL = (
    f"{FIKA_PLUGIN_DIR}/{FIKA_HEADLESS_DLL}.disabled",
    f"{FIKA_PLUGIN_DIR}/{FIKA_HEADLESS_DLL}",
    "SPT/user/mods/fika-server/assets/configs/fika.jsonc",
    HEADLESS_CONFIG_FILE,
    "SPT/user/launcher/config.json",
    "SPT_Runtime/SPT_Data/Server/configs/http.json",
    "SPT_Runtime/SPT_Data/Server/database/server.json",
)


def _detach_if_linked(path: Path) -> None:
    """若文件是硬链接副本，改写为独立 inode，避免修改无头端时影响主客户端。"""
    try:
        if path.is_file() and path.stat().st_nlink > 1:
            data = path.read_bytes()
            path.unlink()
            path.write_bytes(data)
    except OSError:
        pass


def _detect_headless_uid(root: Path) -> str | None:
    """从 HeadlessConfig.json 或 assets/scripts/<uid> 目录推断无头档案 UID。"""
    for cfg in _find_files(root, HEADLESS_CONFIG_FILE, exclude_bepinex=True, max_depth=8):
        try:
            data = load_jsonc(cfg)
            uid = data.get("profileId") or data.get("id")
            if uid:
                return str(uid)
        except (ValueError, OSError):
            pass
        parent = cfg.parent.name
        if parent and parent.lower() != "scripts":
            return parent
    scripts_dir = root / "SPT" / "user" / "mods" / "fika-server" / "assets" / "scripts"
    if scripts_dir.is_dir():
        for child in scripts_dir.iterdir():
            if child.is_dir() and child.name:
                return child.name
    return None


def _find_headless_dll(root: Path) -> Path | None:
    for name in (FIKA_HEADLESS_DLL, FIKA_HEADLESS_DLL + ".disabled"):
        found = _find_files(root, name, exclude_bepinex=False, max_depth=5)
        if found:
            return found[0]
    return None


def _headless_disabled_path(path: Path) -> Path:
    return path if path.name.endswith(".disabled") else path.with_name(path.name + ".disabled")


def create_headless_copy(
    source: Path,
    dest: Path,
    *,
    log: LogFn,
    on_progress: Callable[[float, str], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> Path:
    """用 NTFS 硬链接快速准备独立无头客户端目录，并分离需要独立修改的配置文件。

    - 只复制/链接主游戏目录，不修改主目录；
    - 已存在的文件会跳过（已完成上次取消前的进度），缺失文件会补齐，可安全重跑；
    - 全部完成后写入完成标记；未完成（例如被取消）时不写标记，下次会补齐而不是把半成品当成可用副本；
    - 若文件系统不支持硬链接，则回退为普通复制（先写临时文件再原子替换，避免留下半截文件）。
    """
    if dest.resolve() == source.resolve():
        raise ValueError("独立无头客户端目录不能与主目录相同")
    if source.resolve() in dest.resolve().parents:
        raise ValueError("独立无头客户端目录不能放在主游戏目录内部")
    dest.mkdir(parents=True, exist_ok=True)
    files = [
        (p, p.relative_to(source))
        for p in source.rglob("*")
        if p.is_file() and p.name != HEADLESS_COPY_MARKER
    ]
    linked = 0
    copied = 0
    reused = 0
    for idx, (src, rel) in enumerate(files, 1):
        if cancel_check and cancel_check():
            raise InterruptedError("用户取消了准备无头客户端；再次部署会自动补齐未完成的文件")
        dst = dest / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            if dst.is_dir():
                raise RuntimeError(f"无头客户端目录存在同名文件夹，无法写入文件：{dst}")
            try:
                if dst.stat().st_size == src.stat().st_size:
                    reused += 1
                    if on_progress:
                        on_progress(idx / max(len(files), 1) * 100, f"校验无头客户端 · {rel.name}")
                    continue
            except OSError:
                pass
            # 之前复制中断可能留下不完整文件：删除后重新建立
            dst.unlink()
            _detach_if_linked(dst)
        try:
            os.link(src, dst)
            linked += 1
        except OSError:
            tmp = dst.with_name(dst.name + ".spt_deploy_tmp")
            try:
                shutil.copy2(src, tmp)
                os.replace(tmp, dst)
            finally:
                if tmp.exists():
                    try:
                        tmp.unlink()
                    except OSError:
                        pass
            copied += 1
        if on_progress:
            on_progress(idx / max(len(files), 1) * 100, f"准备无头客户端 · {rel.name}")
    for rel in _DETACH_REL:
        _detach_if_linked(dest / rel)
    (dest / HEADLESS_COPY_MARKER).write_text("completed\n", encoding="utf-8")
    if reused:
        log(
            f"已复用并补齐无头客户端目录：{dest}（复用 {reused} 个已有文件，新增 {linked + copied} 个）",
            "ok",
        )
    if copied:
        log(f"已准备无头客户端目录：{dest}（{linked} 个硬链接 + {copied} 个复制文件）", "warn")
    elif not reused:
        log(f"已通过 NTFS 硬链接准备无头客户端目录：{dest}（几乎不占额外磁盘空间）", "ok")
    return dest


def configure_headless(
    root: Path,
    ip: str,
    port: int,
    *,
    alias: str = "Headless-1",
    headless_dir: Path | None = None,
    headless_in_root: bool = False,
    server_exe: Path | None = None,
    log: LogFn,
) -> list[Path]:
    """一次性完成 Fika Headless 所需的全部配置修改与文件就位。

    headless_in_root=True 表示当前 root 本身就是专用的无头客户端目录（官方 Remote Headless
    方式：Fika Headless 直接装进服务端主机的 SPT+Fika 游戏目录），此时 Fika.Headless.dll
    应在 root 中保持启用。False 时 root 是日常游戏客户端，Headless.DLL 在 root 中禁用，
    只在使用独立无头客户端目录时于无头目录启用。
    """
    patched: list[Path] = []
    bases = [root] + ([headless_dir] if headless_dir and headless_dir != root else [])
    ip = effective_backend_ip(root, ip)

    # 1) fika.jsonc：amount / generate / forceIp / aliases
    for fika_cfg in _find_files(root, "fika.jsonc"):
        try:
            data = load_jsonc(fika_cfg)
            backup_file(fika_cfg)
            headless = data.setdefault("headless", {})
            profiles = headless.setdefault("profiles", {})
            profiles["amount"] = max(1, int(profiles.get("amount", 0) or 0))
            scripts = headless.setdefault("scripts", {})
            scripts["generate"] = True
            scripts["forceIp"] = f"https://{headless_force_ip(ip)}:{port}"
            aliases = profiles.setdefault("aliases", {})
            uid = _detect_headless_uid(root)
            if uid and not aliases:
                aliases[uid] = alias
            dump_json(fika_cfg, data)
            patched.append(fika_cfg)
            log(
                f"Headless 参数已写入：{fika_cfg.relative_to(root)} → amount={profiles['amount']}, "
                f"generate=True, forceIp={scripts['forceIp']}"
                + (f", alias={alias}" if uid and aliases else ""),
                "ok",
            )
        except (ValueError, OSError) as exc:
            log(f"[警告] 配置 fika.jsonc 失败：{exc}", "warn")

    # 2) HeadlessConfig.json → 游戏根目录与独立无头客户端目录，并把 BackendUrl 设为服务端 IP
    for cfg in _find_files(root, HEADLESS_CONFIG_FILE, exclude_bepinex=True, max_depth=10):
        for base in bases:
            dst = base / HEADLESS_CONFIG_FILE
            if cfg.resolve() != dst.resolve():
                backup_file(dst)
                shutil.copy2(cfg, dst)
                patched.append(dst)
                log(f"已就位 {HEADLESS_CONFIG_FILE} → {dst}", "ok")
    seen_headless_cfg: set[Path] = set()
    expected_backend = f"https://{ip}:{port}"
    for base in bases:
        for cfg in _find_files(base, HEADLESS_CONFIG_FILE, exclude_bepinex=True, max_depth=10):
            resolved = cfg.resolve()
            if resolved in seen_headless_cfg:
                continue
            seen_headless_cfg.add(resolved)
            try:
                data = load_jsonc(cfg)
                if data.get("BackendUrl") == expected_backend:
                    continue
                old_backend = data.get("BackendUrl") or ""
                backup_file(cfg)
                data["BackendUrl"] = expected_backend
                dump_json(cfg, data)
                patched.append(cfg)
                log(
                    f"已修正 {HEADLESS_CONFIG_FILE} 的 BackendUrl：{old_backend or '(空)'} → {expected_backend}",
                    "ok",
                )
            except (ValueError, OSError) as exc:
                log(f"[警告] 修正 {HEADLESS_CONFIG_FILE} 的 BackendUrl 失败：{exc}", "warn")

    # 3) com.fika.core.cfg → ForceIP 设为服务端 IP
    patched.extend(patch_fika_core_cfg(root, ip, log))

    # 3) Start_headless_*.ps1 的 BackendUrl
    seen_ps1: set[Path] = set()
    for base in bases:
        for ps1 in _find_glob(base, "Start_headless_*.ps1", max_depth=8):
            if ps1.resolve() in seen_ps1:
                continue
            seen_ps1.add(ps1.resolve())
            try:
                text = ps1.read_text(encoding="utf-8-sig")
                new_text, count = re.subn(
                    r'(BackendUrl\s*=\s*")[^"]*(")',
                lambda m: f"{m.group(1)}https://{ip}:{port}{m.group(2)}",
                    text,
                )
                if count:
                    backup_file(ps1)
                    ps1.write_text(new_text, encoding="utf-8")
                    patched.append(ps1)
                    log(f"已更新无头启动脚本：{ps1.relative_to(base)} → https://{ip}:{port}", "ok")
            except OSError as exc:
                log(f"[警告] 处理 {ps1} 失败：{exc}", "warn")

    # 4) Fika.Headless.dll：
    #    - Remote Headless（headless_in_root=True）：root 就是专用无头客户端，必须保持启用；
    #    - 独立无头客户端目录（Local Headless / 显式指定独立目录）：root 保持禁用，仅无头目录启用。
    if headless_in_root:
        enabled = _find_files(root, FIKA_HEADLESS_DLL, exclude_bepinex=False, max_depth=6)
        if not enabled:
            disabled_files = _find_files(
                root, FIKA_HEADLESS_DLL + ".disabled", exclude_bepinex=False, max_depth=6
            )
            for disabled_dll in disabled_files:
                _detach_if_linked(disabled_dll)
                target_dll = disabled_dll.with_name(FIKA_HEADLESS_DLL)
                disabled_dll.replace(target_dll)
                enabled.append(target_dll)
        if enabled:
            log(f"服务端主机（无头客户端）目录已启用 {FIKA_HEADLESS_DLL}：{root}", "ok")
    else:
        root_dll = _find_headless_dll(root)
        if root_dll:
            disabled = _headless_disabled_path(root_dll)
            if root_dll.is_file() and root_dll.resolve() != disabled.resolve():
                backup_file(disabled)
                root_dll.replace(disabled)
                log(f"主客户端已禁用 {FIKA_HEADLESS_DLL}（避免日常启动进入无头模式）", "ok")

        if headless_dir and headless_dir != root:
            enabled = _find_files(headless_dir, FIKA_HEADLESS_DLL, exclude_bepinex=False, max_depth=6)
            if not enabled:
                disabled_files = _find_files(
                    headless_dir, FIKA_HEADLESS_DLL + ".disabled", exclude_bepinex=False, max_depth=6
                )
                for disabled_dll in disabled_files:
                    _detach_if_linked(disabled_dll)
                    target_dll = disabled_dll.with_name(FIKA_HEADLESS_DLL)
                    disabled_dll.replace(target_dll)
                    enabled.append(target_dll)
            if enabled:
                log(f"无头客户端目录已启用 {FIKA_HEADLESS_DLL}：{headless_dir}", "ok")

    # 5) 一键启动脚本（无头客户端目录优先）：关闭旧进程 → 启动服务端 → 等待 → 启动 Headless Manager
    launcher_base = headless_dir or root
    manager = _find_files(launcher_base, HEADLESS_MANAGER_EXE, exclude_bepinex=False, max_depth=3)
    bat = launcher_base / FIKA_SERVER_START_BAT
    if manager:
        _detach_if_linked(bat)
        bat.write_text(
            build_headless_start_script(
                launcher_base,
                manager[0],
                server_exe=server_exe,
                ip=ip,
                port=port,
            ),
            encoding="utf-8",
        )
        patched.append(bat)
        log(f"已生成 Fika 服务端一键启动脚本：{bat}", "ok")
        # 清理旧版本生成的 Start_Headless.bat（仅删除带本工具标记的文件，避免误删用户自定义脚本）
        legacy_bat = launcher_base / LEGACY_HEADLESS_START_BAT
        if legacy_bat.is_file():
            try:
                if FIKA_SERVER_SCRIPT_MARKER in legacy_bat.read_text(encoding="utf-8", errors="ignore"):
                    legacy_bat.unlink()
                    log(f"已移除旧版启动脚本：{legacy_bat.name}（已由 {bat.name} 取代）", "ok")
                else:
                    log(
                        f"发现旧启动脚本 {legacy_bat.name}（非本工具生成，已保留）；"
                        f"建议使用新的 {bat.name}",
                        "warn",
                    )
            except OSError:
                pass
    else:
        log(
            f"未检测到 {HEADLESS_MANAGER_EXE}：请从 project-fika/Fika-Headless-Manager 下载并放到无头客户端根目录"
            "（可在 UI 的 Headless Manager 字段点「下载」）",
            "warn",
        )
    return patched


def _server_launch_paths(base: Path, server_exe: Path | None) -> tuple[str, str]:
    """返回 (SPT.Server.exe 相对路径, 其所在目录相对路径)，反斜杠格式，供 bat 使用。"""
    candidates: list[Path] = []
    if server_exe is not None:
        candidates.append(Path(server_exe))
    for rel in (f"SPT_Runtime/{SERVER_EXE}", f"SPT/{SERVER_EXE}", SERVER_EXE):
        candidates.append(base / rel)
    for candidate in candidates:
        if not candidate.is_file():
            continue
        try:
            rel = candidate.relative_to(base)
        except ValueError:
            try:
                rel = candidate.resolve().relative_to(base.resolve())
            except (ValueError, OSError):
                continue
        parent = rel.parent.as_posix()
        return rel.as_posix().replace("/", "\\"), ("" if parent == "." else parent.replace("/", "\\"))
    return f"SPT_Runtime\\{SERVER_EXE}", "SPT_Runtime"


def build_headless_start_script(
    base: Path,
    manager_exe: Path,
    *,
    server_exe: Path | None = None,
    ip: str = "127.0.0.1",
    port: int = 6969,
    wait_seconds: int = 15,
) -> str:
    """生成一键启动 Fika + Headless 服务的 bat。

    参照用户实际使用的启动脚本并做优化：
    - 使用 %~dp0 定位脚本所在目录，不写死盘符/路径，任何机器都能直接运行；
    - 自动关闭旧的 SPT.Server / SPT.Launcher / FikaHeadlessManager / EscapeFromTarkov 进程；
    - 根据实际部署布局自动定位 SPT.Server.exe（SPT\\ 或 SPT_Runtime\\ 或根目录）；
    - 用 timeout /t 等待服务端初始化，不再生成临时 y.vbs 文件；
    - 启动前检查 SPT.Server.exe、HeadlessConfig.json、FikaHeadlessManager.exe 是否就位；
    - FikaHeadlessManager.exe 与 HeadlessConfig.json 同目录（游戏根目录）启动。
    """
    server_rel, server_dir_rel = _server_launch_paths(base, server_exe)
    manager_rel = manager_exe.name
    server_dir_expr = f"%GAME_DIR%\\{server_dir_rel}" if server_dir_rel else "%GAME_DIR%"
    server_path_expr = f"%GAME_DIR%\\{server_rel}"
    lines = [
        "@echo off",
        f":: {FIKA_SERVER_SCRIPT_MARKER}",
        "chcp 65001 >nul",
        "setlocal enabledelayedexpansion",
        "title SPT + Fika Headless Server",
        "",
        'set "GAME_DIR=%~dp0"',
        'if "%GAME_DIR:~-1%"=="\\" set "GAME_DIR=%GAME_DIR:~0,-1%"',
        f'set "WAIT_SECONDS={max(1, int(wait_seconds))}"',
        f'set "SERVER_EXE={server_path_expr}"',
        f'set "SERVER_DIR={server_dir_expr}"',
        f'set "MANAGER_EXE=%GAME_DIR%\\{manager_rel}"',
        f'set "BACKEND=https://{ip}:{port}"',
        "",
        'cd /d "%GAME_DIR%"',
        "",
        "echo [1/4] Closing previous SPT / Fika / EFT processes...",
        "taskkill /f /im SPT.Server.exe >nul 2>&1",
        "taskkill /f /im SPT.Launcher.exe >nul 2>&1",
        "taskkill /f /im FikaHeadlessManager.exe >nul 2>&1",
        "taskkill /f /im EscapeFromTarkov.exe >nul 2>&1",
        "",
        'if not exist "%SERVER_EXE%" (',
        "    echo [ERROR] SPT.Server.exe not found: %SERVER_EXE%",
        "    pause",
        "    exit /b 1",
        ")",
        'if not exist "%GAME_DIR%\\HeadlessConfig.json" (',
        "    echo [ERROR] HeadlessConfig.json not found in game root.",
        "    echo Run SPT.Server.exe once, then copy HeadlessConfig.json next to FikaHeadlessManager.exe.",
        "    pause",
        "    exit /b 1",
        ")",
        'if not exist "%MANAGER_EXE%" (',
        "    echo [ERROR] FikaHeadlessManager.exe not found: %MANAGER_EXE%",
        "    pause",
        "    exit /b 1",
        ")",
        "",
        "echo [2/4] Starting SPT.Server.exe (%BACKEND%)...",
        'start "SPT.Server" /d "%SERVER_DIR%" "%SERVER_EXE%"',
        "",
        "echo [3/4] Waiting %WAIT_SECONDS% seconds for server to initialize...",
        "timeout /t %WAIT_SECONDS% /nobreak >nul",
        "",
        "echo [4/4] Starting FikaHeadlessManager.exe...",
        'start "FikaHeadlessManager" /d "%GAME_DIR%" "%MANAGER_EXE%"',
        "",
        "echo Fika + Headless services started. Do not close the console windows.",
        "exit /b 0",
        "",
    ]
    return "\r\n".join(lines)
