"""部署状态缓存：已成功解压/安装的归档与 Fika 组件，重复部署时校验通过则跳过重复操作。

状态保存在目标根目录的 .spt_deploy_state.json（原子写入，硬链接安全的替换）。
只作为提速校验：校验失败或状态文件丢失时按正常流程重新解压/安装，不影响部署结果。
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path

STATE_FILENAME = ".spt_deploy_state.json"
STATE_VERSION = 1


def _state_path(root: Path | str) -> Path:
    return Path(root) / STATE_FILENAME


def _load_state(root: Path | str) -> dict:
    path = _state_path(root)
    fresh = {"version": STATE_VERSION, "archives": {}, "components": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return fresh
    if not isinstance(data, dict) or data.get("version") != STATE_VERSION:
        return fresh
    if not isinstance(data.get("archives"), dict):
        data["archives"] = {}
    if not isinstance(data.get("components"), dict):
        data["components"] = {}
    return data


def _save_state(root: Path | str, state: dict) -> None:
    """原子替换写入；不跟随已有硬链接，避免修改主目录/无头副本的另一端。"""
    root_path = Path(root)
    path = _state_path(root_path)
    try:
        root_path.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".spt_deploy_state_", suffix=".tmp", dir=str(root_path))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(state, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
            os.replace(tmp_name, path)
        finally:
            if os.path.exists(tmp_name):
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
    except OSError:
        # 状态缓存只用于提速；写不进去不影响部署本身
        pass


def _file_sha256(path: Path) -> str | None:
    try:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def _archive_meta(path: Path) -> dict | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return {"name": path.name, "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def is_component_installed(target_root: Path | str, component: str, archive: Path | str | None) -> bool:
    """所选压缩包与上次成功安装记录一致，且当时安装的全部文件仍存在、大小一致。"""
    if archive is None:
        return False
    root = Path(target_root)
    archive_path = Path(archive)
    if not root.is_dir() or not archive_path.is_file():
        return False
    record = _load_state(root).get("components", {}).get(component)
    if not isinstance(record, dict):
        return False
    digest = _file_sha256(archive_path)
    if not digest or record.get("archive_sha256") != digest:
        return False
    files = record.get("files")
    if not isinstance(files, list) or not files:
        return False
    for item in files:
        if not isinstance(item, dict):
            return False
        rel = item.get("path")
        size = item.get("size")
        if not isinstance(rel, str) or not isinstance(size, int):
            return False
        target = root / rel
        try:
            if not target.is_file() or target.stat().st_size != size:
                return False
        except OSError:
            return False
    return True


def record_component_installed(
    target_root: Path | str,
    component: str,
    archive: Path | str,
    installed_paths: list[Path],
) -> None:
    """记录一次成功安装：压缩包内容 SHA256 + 每个写入文件的目标相对路径和大小。"""
    root = Path(target_root)
    archive_path = Path(archive)
    digest = _file_sha256(archive_path)
    if not digest or not root.is_dir():
        return
    files: list[dict] = []
    seen: set[str] = set()
    for installed in installed_paths:
        installed_path = Path(installed)
        try:
            rel = installed_path.relative_to(root)
        except ValueError:
            try:
                rel = installed_path.resolve().relative_to(root.resolve())
            except (ValueError, OSError):
                continue
        try:
            if not installed_path.is_file():
                continue
            size = installed_path.stat().st_size
        except OSError:
            continue
        rel_posix = rel.as_posix()
        if rel_posix in seen:
            continue
        seen.add(rel_posix)
        files.append({"path": rel_posix, "size": size})
    if not files:
        return
    state = _load_state(root)
    state["components"][component] = {
        "archive_sha256": digest,
        "archive_name": archive_path.name,
        "files": files,
    }
    _save_state(root, state)


def is_archive_extracted(
    target_root: Path | str,
    kind: str,
    archive: Path | str | None,
    marker_names: tuple[str, ...],
) -> bool:
    """游戏客户端/服务端大归档：上次成功解压记录一致（大小+mtime）且关键文件仍存在。"""
    if archive is None:
        return False
    root = Path(target_root)
    archive_path = Path(archive)
    if not root.is_dir() or not archive_path.is_file():
        return False
    record = _load_state(root).get("archives", {}).get(kind)
    meta = _archive_meta(archive_path)
    if not isinstance(record, dict) or meta is None:
        return False
    if record.get("size") != meta["size"] or record.get("mtime_ns") != meta["mtime_ns"]:
        return False
    from spt_deploy_studio.core.archive import find_in_tree

    for name in marker_names:
        if find_in_tree(root, name, max_depth=4):
            return True
    return False


def record_archive_extracted(target_root: Path | str, kind: str, archive: Path | str) -> None:
    root = Path(target_root)
    archive_path = Path(archive)
    meta = _archive_meta(archive_path)
    if meta is None or not root.is_dir():
        return
    state = _load_state(root)
    state["archives"][kind] = meta
    _save_state(root, state)
