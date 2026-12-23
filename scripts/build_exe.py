"""使用 PyInstaller 将 SPT Deploy Studio 打包为单个 Windows exe。

用法（在项目根目录）：
    poetry run build-exe
或：
    poetry run python scripts/build_exe.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_NAME = "SPTDeployStudio"
ENTRY = ROOT / "spt_deploy_studio" / "__main__.py"
ICON = ROOT / "assets" / "icon.ico"
DIST_EXE = ROOT / "dist" / f"{APP_NAME}.exe"


def main() -> int:
    try:
        import PyInstaller.__main__  # type: ignore[import-not-found]
    except ImportError:
        print("未安装 PyInstaller，请先执行：poetry install")
        return 1

    # 只依赖 PyInstaller 自带的 Qt/py7zr hook，避免把 QtQuick/3D 等无用模块打进来
    args = [
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--name",
        APP_NAME,
        "--distpath",
        str(ROOT / "dist"),
        "--workpath",
        str(ROOT / "build"),
        "--specpath",
        str(ROOT / "build"),
        "--paths",
        str(ROOT),
        "--collect-data",
        "py7zr",
        "--exclude-module",
        "tkinter",
        "--exclude-module",
        "PyQt6.QtNetwork",
        "--exclude-module",
        "PyQt6.QtQml",
        "--exclude-module",
        "PyQt6.QtQuick",
        "--exclude-module",
        "PyQt6.QtMultimedia",
        "--exclude-module",
        "PyQt6.QtSql",
        "--exclude-module",
        "PyQt6.QtWebEngineCore",
    ]
    if ICON.is_file():
        args += ["--icon", str(ICON)]
    args.append(str(ENTRY))

    print("PyInstaller 参数：", " ".join(args))
    PyInstaller.__main__.run(args)

    if DIST_EXE.is_file():
        size_mb = DIST_EXE.stat().st_size / (1024**2)
        print(f"\n打包完成：{DIST_EXE}（{size_mb:.1f} MB）")
        return 0
    print("打包失败：未找到输出文件", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
