"""Mod 清单：扫描已安装的客户端/服务端 Mod、维护常用清单、比对安装情况与导出。

不自动下载任何 Mod，只帮助用户在不同版本之间核对常用 Mod 是否已安装。
路径约定（以 SPT 5 / 48982 目录结构为准）：
- 客户端插件： ``<根>/BepInEx/plugins/**/*.dll``
- 服务端 Mod： ``<根>/SPT/user/mods/**/package.json``（以及 SPT_Runtime 下的等价目录）
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterable

from spt_deploy_studio.core.version_detect import _pe_version

SCHEMA = "spt-mod-list/1"

SIDE_ORDER = ("client", "server", "both", "any")
SIDE_LABELS = {
    "client": "客户端",
    "server": "服务端",
    "both": "双端",
    "any": "任意",
}
STATUS_LABELS = {
    "installed": "已安装",
    "missing": "未安装",
    "partial": "部分缺失",
    "version_mismatch": "版本不一致",
}
_SIDE_ALIASES = {
    "client": "client",
    "客户端": "client",
    "clientside": "client",
    "server": "server",
    "服务端": "server",
    "serverside": "server",
    "both": "both",
    "双端": "both",
    "bothsides": "both",
    "any": "any",
    "任意": "any",
}

_SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".idea", ".venv"}

# 离线版 / SPT / Fika 官方自带的基础组件：不是用户自己安装的第三方 Mod，默认不扫描。
# 目录名（小写）：这些目录里的 DLL 一律视为内置组件
_BUILTIN_PLUGIN_DIRS = {
    "sptushonka",
    "fika",
    "bepinex",
    "il2cppinterop",
    "com.bepis.bepinex.configurationmanager",
}
# DLL 文件名（小写）：即使在 plugins 根目录也视为内置组件
_BUILTIN_DLL_STEMS = {
    "0harmony",
    "harmony",
    "configurationmanager",
    "bepinex.core",
    "bepinex.unity.il2cpp",
    "bepinex.unity.common",
    "bepinex.preloader.core",
    "il2cppinterop.runtime",
    "il2cppinterop.generator",
    "il2cppinterop.harmonsupport",
}
# 内置组件前缀（小写）：SPTushonka.* / Fika.* / SPT.* 等官方 DLL
_BUILTIN_DLL_PREFIXES = ("sptushonka.", "fika.", "spt.", "bepinex.", "il2cppinterop.", "monomod.")
# 服务端内置 Mod 目录名 / package.json name（小写）
_BUILTIN_SERVER_MOD_NAMES = {
    "fika",
    "fika-server",
    "spt",
    "spt-server",
    "sptushonka",
    "sptushonka-server",
}
_BUILTIN_SERVER_MOD_PREFIXES = ("sptushonka", "fika-")


def is_builtin_component(name: str, *, side: str, rel_parts: Iterable[str] = ()) -> bool:
    """判断一个客户端 DLL 或服务端 Mod 是否属于离线版 / SPT / Fika 自带组件。"""
    key = _norm_name(name)
    lower = name.lower()
    if side == "client":
        parts = [p.lower() for p in rel_parts]
        if any(p in _BUILTIN_PLUGIN_DIRS for p in parts):
            return True
        stem = Path(lower).stem if lower.endswith(".dll") else lower
        if stem in _BUILTIN_DLL_STEMS or key in {_norm_name(x) for x in _BUILTIN_DLL_STEMS}:
            return True
        return any(stem.startswith(p) or key.startswith(_norm_name(p)) for p in _BUILTIN_DLL_PREFIXES)
    norm = key or lower
    if norm in {_norm_name(x) for x in _BUILTIN_SERVER_MOD_NAMES}:
        return True
    return any(norm.startswith(_norm_name(p)) for p in _BUILTIN_SERVER_MOD_PREFIXES)


@dataclass
class InstalledMod:
    name: str
    side: str  # client | server
    version: str = ""
    path: str = ""
    aliases: list[str] = field(default_factory=list)


@dataclass
class ModRequirement:
    name: str
    side: str = "any"  # client | server | both | any
    version: str = ""
    note: str = ""


@dataclass
class CheckResult:
    requirement: ModRequirement
    status: str  # installed | missing | partial | version_mismatch
    installed: list[InstalledMod] = field(default_factory=list)
    message: str = ""


@dataclass
class ModListDocument:
    schema: str = SCHEMA
    exported_at: str = ""
    game_version: str = ""
    spt_version: str = ""
    mods: list[ModRequirement] = field(default_factory=list)


# ---------------------------------------------------------------- 基础工具


def normalize_side(side: object) -> str:
    """归一化端类型；未知值回退为 any。"""
    if not isinstance(side, str):
        return "any"
    key = re.sub(r"[\s_\-]+", "", side.strip().lower())
    return _SIDE_ALIASES.get(key, "any")


def _norm_name(text: str) -> str:
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]", "", text.lower())


def _norm_version(text: str) -> str:
    value = (text or "").strip()
    if value.lower().startswith("v"):
        value = value[1:]
    return value.lower()


def _resolve_dir_ci(base: Path, parts: Iterable[str]) -> Path | None:
    """大小写不敏感地逐级解析目录（兼顾非 Windows 测试环境）。"""
    current = base
    for part in parts:
        if not current.is_dir():
            return None
        direct = current / part
        if direct.exists():
            current = direct
            continue
        try:
            match = next((p for p in current.iterdir() if p.name.lower() == part.lower()), None)
        except OSError:
            return None
        if match is None:
            return None
        current = match
    return current if current.is_dir() else None


def _find_file_ci(directory: Path, filename: str) -> Path | None:
    target = filename.lower()
    try:
        for item in directory.iterdir():
            if item.is_file() and item.name.lower() == target:
                return item
    except OSError:
        return None
    return None


# ---------------------------------------------------------------- 扫描


def scan_installed_mods(root: Path, *, include_builtin: bool = False) -> list[InstalledMod]:
    """扫描部署目录下的客户端插件与服务端 Mod。

    默认排除离线版 / SPT / Fika 自带的基础组件（SPTushonka.*、Fika.Core.dll、
    BepInEx 核心、fika-server 等），只返回用户自己安装的第三方 Mod；
    传入 include_builtin=True 可返回包含内置组件的完整列表。
    """
    root = Path(root)
    if not root.is_dir():
        return []
    installed: list[InstalledMod] = []

    plugins_dir = _resolve_dir_ci(root, ("BepInEx", "plugins"))
    if plugins_dir is not None:
        for dll in sorted(plugins_dir.rglob("*.dll")):
            rel_parts = dll.relative_to(plugins_dir).parts[:-1]
            if any(part.lower() in _SKIP_DIRS for part in rel_parts):
                continue
            if not include_builtin and is_builtin_component(dll.name, side="client", rel_parts=rel_parts):
                continue
            try:
                rel = dll.relative_to(root).as_posix()
            except ValueError:
                rel = dll.name
            version = (_pe_version(dll) or "").strip()
            installed.append(
                InstalledMod(
                    name=dll.stem,
                    side="client",
                    version=version,
                    path=rel,
                    aliases=[dll.parent.name] if dll.parent.name.lower() not in ("plugins", "fika") else [],
                )
            )

    mods_dir: Path | None = None
    for candidate in (
        ("SPT", "user", "mods"),
        ("SPT_Runtime", "SPT", "user", "mods"),
        ("user", "mods"),
    ):
        resolved = _resolve_dir_ci(root, candidate)
        if resolved is not None:
            mods_dir = resolved
            break

    if mods_dir is not None:
        base_depth = len(mods_dir.parts)
        for dirpath, dirnames, filenames in os.walk(mods_dir):
            current = Path(dirpath)
            depth = len(current.parts) - base_depth
            if depth >= 3:
                dirnames[:] = []
            dirnames[:] = [d for d in dirnames if d.lower() not in _SKIP_DIRS]
            if depth == 0:
                continue  # mods 根目录本身不放 Mod
            pkg = _find_file_ci(current, "package.json")
            if pkg is None:
                continue
            name, version, aliases = current.name, "", []
            try:
                data = json.loads(pkg.read_text(encoding="utf-8-sig"))
                if isinstance(data, dict):
                    pkg_name = data.get("name") or data.get("modName")
                    if isinstance(pkg_name, str) and pkg_name.strip():
                        name = pkg_name.strip()
                        if current.name.lower() != name.lower():
                            aliases.append(current.name)
                    for key in ("version", "modVersion", "versionNumber"):
                        val = data.get(key)
                        if isinstance(val, str) and val.strip():
                            version = val.strip()
                            break
            except (ValueError, OSError):
                pass
            if not include_builtin and (
                is_builtin_component(name, side="server")
                or is_builtin_component(current.name, side="server")
            ):
                continue
            installed.append(
                InstalledMod(
                    name=name,
                    side="server",
                    version=version,
                    path=pkg.parent.relative_to(root).as_posix(),
                    aliases=aliases,
                )
            )

    installed.sort(key=lambda m: (0 if m.side == "client" else 1, m.name.lower(), m.path.lower()))
    return installed


# ---------------------------------------------------------------- 比对


def _name_matches(required_name: str, installed: InstalledMod) -> bool:
    req = _norm_name(required_name)
    if not req:
        return False
    for candidate in [installed.name, *installed.aliases]:
        cur = _norm_name(candidate)
        if not cur:
            continue
        if cur == req:
            return True
        # 允许前缀匹配：例如清单写 Fika，可匹配 Fika.Core / Fika.Core.dll
        if len(req) >= 4 and len(cur) >= 4 and (cur.startswith(req) or req.startswith(cur)):
            return True
    return False


def _version_satisfied(expected: str, candidates: list[InstalledMod]) -> tuple[bool, bool]:
    """返回 (是否满足版本, 是否存在无法判定版本的候选)。"""
    exp = _norm_version(expected)
    if not exp:
        return True, False
    unknown = False
    for mod in candidates:
        cur = _norm_version(mod.version)
        if not cur:
            unknown = True
            continue
        if cur == exp:
            return True, unknown
    return False, unknown


def check_requirements(
    requirements: Iterable[ModRequirement], installed: Iterable[InstalledMod]
) -> list[CheckResult]:
    """逐条检查常用 Mod 清单在当前安装目录中的状态。"""
    installed_list = list(installed)
    results: list[CheckResult] = []

    for req in requirements:
        name = (req.name or "").strip()
        if not name:
            continue
        side = normalize_side(req.side)
        matched = [m for m in installed_list if _name_matches(name, m)]
        by_side = {
            "client": [m for m in matched if m.side == "client"],
            "server": [m for m in matched if m.side == "server"],
        }

        if side == "both":
            missing_sides = [s for s in ("client", "server") if not by_side[s]]
            if len(missing_sides) == 2:
                results.append(CheckResult(req, "missing", [], "未安装"))
                continue
            if missing_sides:
                miss_label = SIDE_LABELS[missing_sides[0]]
                results.append(CheckResult(req, "partial", list(matched), f"缺少{miss_label} Mod"))
                continue
            target_sides = ("client", "server")
        elif side == "any":
            if not matched:
                results.append(CheckResult(req, "missing", [], "未安装"))
                continue
            target_sides = tuple(s for s in ("client", "server") if by_side[s])
        else:
            if not by_side[side]:
                results.append(CheckResult(req, "missing", [], "未安装"))
                continue
            target_sides = (side,)

        # 如果同一侧有多个匹配项（例如 Fika 匹配 Fika.Core 与 Fika.Headless），
        # 只要其中任意一个满足期望版本即可；全部不满足才算版本不一致。
        expected = (req.version or "").strip()
        mismatch_details: list[str] = []
        unverifiable = False
        for s in target_sides:
            ok, unknown = _version_satisfied(expected, by_side[s])
            if not ok:
                known_candidates = [m for m in by_side[s] if _norm_version(m.version)]
                if not known_candidates:
                    # 只找到文件但读不到版本号（例如客户端 DLL 无版本资源）：不算版本不符
                    unverifiable = True
                    continue
                actual_versions = sorted({m.version for m in known_candidates})
                mismatch_details.append(f"{SIDE_LABELS[s]}已装 {'/'.join(actual_versions)}")
        if mismatch_details:
            results.append(
                CheckResult(
                    req,
                    "version_mismatch",
                    list(matched),
                    f"期望 {expected}，" + "；".join(mismatch_details),
                )
            )
        else:
            message = "已安装"
            if expected and unverifiable:
                message = f"已安装（版本未知，无法校验期望版本 {expected}）"
            results.append(CheckResult(req, "installed", list(matched), message))

    return results


def summarize_results(results: Iterable[CheckResult]) -> dict[str, int]:
    """统计各状态数量。"""
    summary = {key: 0 for key in STATUS_LABELS}
    total = 0
    for item in results:
        total += 1
        if item.status in summary:
            summary[item.status] += 1
    summary["total"] = total
    return summary


# ---------------------------------------------------------------- 清单读写


def requirements_from_installed(
    installed: Iterable[InstalledMod], *, include_version: bool = True
) -> list[ModRequirement]:
    """把当前已安装 Mod 转成常用清单条目（用于换版本前导出旧清单）。"""
    requirements: list[ModRequirement] = []
    seen: set[tuple[str, str]] = set()
    for mod in installed:
        key = (_norm_name(mod.name), mod.side)
        if not key[0] or key in seen:
            continue
        seen.add(key)
        requirements.append(
            ModRequirement(
                name=mod.name,
                side=mod.side,
                version=mod.version if include_version else "",
                note=mod.path,
            )
        )
    requirements.sort(key=lambda r: (SIDE_ORDER.index(normalize_side(r.side)), _norm_name(r.name)))
    return requirements


def build_document(
    mods: Iterable[ModRequirement], *, game_version: str = "", spt_version: str = ""
) -> ModListDocument:
    return ModListDocument(
        schema=SCHEMA,
        exported_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        game_version=game_version,
        spt_version=spt_version,
        mods=list(mods),
    )


def save_mod_list(path: Path | str, document: ModListDocument | Iterable[ModRequirement]) -> Path:
    """保存清单为 JSON。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    doc = document if isinstance(document, ModListDocument) else build_document(document)
    payload = {
        "schema": SCHEMA,
        "exported_at": doc.exported_at or datetime.now().astimezone().isoformat(timespec="seconds"),
        "game_version": doc.game_version,
        "spt_version": doc.spt_version,
        "mods": [asdict(m) for m in doc.mods],
    }
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


def load_mod_list(path: Path | str) -> ModListDocument:
    """读取 JSON 清单：支持标准格式，也兼容简单的字符串/对象数组。"""
    source = Path(path)
    try:
        raw = json.loads(source.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"无法读取清单文件：{exc}") from exc

    meta: dict = {}
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, dict):
        meta = raw
        items = raw.get("mods")
        if items is None:
            items = raw.get("mod_list")
        if items is None:
            raise ValueError("清单缺少 mods 字段")
    else:
        raise ValueError("清单格式不正确")

    if not isinstance(items, list):
        raise ValueError("清单的 mods 字段必须是数组")

    mods: list[ModRequirement] = []
    for index, item in enumerate(items, 1):
        if isinstance(item, str):
            name = item.strip()
            if name:
                mods.append(ModRequirement(name=name))
            continue
        if not isinstance(item, dict):
            raise ValueError(f"第 {index} 条清单格式不正确")
        name = str(item.get("name") or item.get("mod") or "").strip()
        if not name:
            raise ValueError(f"第 {index} 条清单缺少 Mod 名称")
        version = item.get("version")
        if version is None:
            version = item.get("expected_version", "")
        mods.append(
            ModRequirement(
                name=name,
                side=normalize_side(item.get("side", "any")),
                version=str(version or "").strip(),
                note=str(item.get("note") or "").strip(),
            )
        )

    return ModListDocument(
        schema=str(meta.get("schema") or SCHEMA),
        exported_at=str(meta.get("exported_at") or ""),
        game_version=str(meta.get("game_version") or ""),
        spt_version=str(meta.get("spt_version") or ""),
        mods=mods,
    )


def format_mod_list_text(document: ModListDocument | Iterable[ModRequirement]) -> str:
    """导出适合人读、逐项勾选的 Markdown/TXT 文本。"""
    doc = document if isinstance(document, ModListDocument) else build_document(document)
    lines = [
        "# SPT Mod 清单",
        "",
        f"- 游戏版本：{doc.game_version or '未识别'}",
        f"- SPT 版本：{doc.spt_version or '未识别'}",
        f"- 导出时间：{doc.exported_at or '未记录'}",
        f"- Mod 数量：{len(doc.mods)}",
        "",
        "> 用法：用户自行按名称查找并安装；换版本后可在 SPT Deploy Studio 的「Mod 清单」页导入此清单进行核对。",
        "",
    ]

    for side in SIDE_ORDER:
        group = [m for m in doc.mods if normalize_side(m.side) == side]
        if not group:
            continue
        lines.append(f"## {SIDE_LABELS[side]}")
        lines.append("")
        for req in group:
            parts = [f"- [ ] {req.name}"]
            if req.version:
                parts.append(f"期望版本：{req.version}")
            if req.note:
                parts.append(f"备注：{req.note}")
            lines.append(" — ".join(parts))
        lines.append("")

    if not doc.mods:
        lines.append("（清单为空）")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
