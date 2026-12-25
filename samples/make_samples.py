"""生成用于测试 SPT Deploy Studio 的模拟归档（仅占位数据，不含真实游戏文件）。"""

from __future__ import annotations

import json
import os
import zipfile
from pathlib import Path

HERE = Path(__file__).parent
HERE.mkdir(parents=True, exist_ok=True)


def make_zip(name: str, files: dict[str, bytes | str]) -> Path:
    path = HERE / name
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for member, content in files.items():
            data = content.encode("utf-8") if isinstance(content, str) else content
            zf.writestr(member, data)
    print(f"{path.name}  ({path.stat().st_size / 1024:.1f} KB)")
    return path


def main() -> None:
    # 1) 模拟客户端压缩包（含少量占位资源，便于观察解压进度）
    payload = os.urandom(3 * 1024 * 1024)  # 3 MB 随机数据，便于观察解压进度
    make_zip(
        "1.3.5.1.48982.zip",
        {
            "EscapeFromTarkov.exe": "MZ-DEMO-NOT-A-REAL-EXECUTABLE",
            "EFT/Data/demo_assets_01.pak": payload,
            "EFT/Data/demo_assets_02.pak": payload,
            "BepInEx/config/BepInEx.cfg": "[Logging]\nLogLevel = Info\n",
            "user/screenshots/readme.txt": "demo screenshots folder\n",
        },
    )

    # 2) 模拟 SPT 服务端压缩包（目录结构与 48982 帖子一致）
    http_cfg = {
        "ip": "127.0.0.1",
        "port": 6969,
        "backendIp": "127.0.0.1",
        "backendPort": 6969,
        "webSocketPingDelayMs": 90000,
        "logRequests": True,
    }
    server_db = {
        "server": {"name": "SPTushonka 5.0.0 Demo", "url": "https://127.0.0.1:6969"},
        "config": {"backend": "https://127.0.0.1:6969"},
    }
    fika_jsonc = """{
    // Fika 服务端配置（模拟）
    "client": {
        "useBtr": true,
        "friendlyFire": true
    },
    "server": {
        "SPT": {
            "http": {
                "ip": "0.0.0.0",
                "port": 6969,
                "backendIp": "0.0.0.0",
                "backendPort": 6969
            }
        }
    },
    "headless": {
        "profiles": {
            "amount": 0,
            "aliases": {}
        },
        "scripts": {
            "generate": true,
            "forceIp": "https://127.0.0.1:6969"
        }
    }
}
"""
    make_zip(
        "SPT-BLEEDINGEDGEMODS-5.0.0-48982-64eb88e-20261215.zip",
        {
            "SPT_Runtime/SPT.Server.exe": "MZ-DEMO-NOT-A-REAL-EXECUTABLE",
            "SPT_Runtime/SPT.Launcher.exe": "MZ-DEMO-NOT-A-REAL-EXECUTABLE",
            "SPT_Runtime/SPT_Data/Server/configs/http.json": json.dumps(http_cfg, indent=2),
            "SPT_Runtime/SPT_Data/Server/database/server.json": json.dumps(server_db, indent=2),
            "SPT/user/mods/fika-server/assets/configs/fika.jsonc": fika_jsonc,
            "SPT/user/mods/fika-server/assets/scripts/headless_demo001/HeadlessConfig.json": json.dumps(
                {"profileId": "headless_demo001", "nickname": "HeadlessDemo"}, indent=2
            ),
            "SPT/user/mods/fika-server/assets/scripts/headless_demo001/Start_headless_demo001.ps1": (
                '$BackendUrl = "https://127.0.0.1:6969"\nWrite-Host "Demo headless launcher"\n'
            ),
            "SPT/user/launcher/config.json": json.dumps(
                {"backendUrl": "https://127.0.0.1:6969", "gamePath": ""}, indent=2
            ),
            "SPT_Runtime/SPT_Data/Server/database/demo_db.pak": payload,
        },
    )

    # 3) 模拟 Fika 三分包（plug / server / headless，版本对应 2.2.6）
    make_zip(
        "Fika.Release.2.2.6-demo.zip",
        {
            "BepInEx/plugins/fika/Fika.Core.dll": "DEMO-FIKA-CORE-2.2.6",
        },
    )
    make_zip(
        "Fika.Server.Release.2.2.6-demo.zip",
        {
            "SPT/user/mods/fika-server/package.json": json.dumps(
                {"name": "Fika", "version": "2.2.6", "guid": "Fika"}, indent=2
            ),
        },
    )
    make_zip(
        "Fika.Headless.2.2.6-demo.zip",
        {
            "BepInEx/plugins/fika/Fika.Headless.dll": "DEMO-FIKA-HEADLESS-1.5.3",
            "FikaHeadlessManager.exe": "MZ-DEMO-NOT-A-REAL-EXECUTABLE",
        },
    )

    # 4) 旧版合并包（兼容测试）
    make_zip(
        "Fika.3.0.0-spt5.0.48982-demo.zip",
        {
            "BepInEx/plugins/fika/Fika.Core.dll": "DEMO-FIKA-CORE-3.0.0-PACK",
            "BepInEx/plugins/fika/Fika.Headless.dll": "DEMO-FIKA-HEADLESS-1.5.3",
            "SPT/user/mods/fika-server/package.json": '{"name": "Fika", "version": "2.4.1"}',
            "FikaHeadlessManager.exe": "MZ-DEMO-NOT-A-REAL-EXECUTABLE",
        },
    )

    # 5) 单独的修复 DLL 与官方安装器占位文件
    (HERE / "Fika.Core-Fix1.3-48982.dll").write_text("DEMO-FIKA-CORE-FIX1.3-PATCH", encoding="utf-8")
    (HERE / "Fika-Installer.exe").write_text("MZ-DEMO-NOT-A-REAL-EXECUTABLE", encoding="utf-8")

    print("\n模拟文件已生成，目录：", HERE)
    print("注意：所有 exe/dll 均为文本占位，仅用于测试部署流程，切勿实际运行。")


if __name__ == "__main__":
    main()
