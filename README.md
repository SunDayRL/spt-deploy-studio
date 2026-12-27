# SPT Deploy Studio

面向 **SPT / SPTushonka 5.0.0（EFT 1.3.5.1-48982）** 的现代化 PyQt6 桌面部署工具，支持：

- **单机离线版一键部署（纯本地）**：选择客户端压缩包 + SPT 服务端压缩包 + 基础目录，自动在其下按客户端压缩包文件名建立版本子目录（如 `C:\EFT\1.3.5.1.48982`），解压、规范化目录、校验环境并生成启动说明；也可勾选「使用已经解压好的 SPT 游戏目录」直接跳过解压。Fika 相关配置统一在「Fika 部署」页进行。
- **Fika 部署（两级选择 + 服务端 IP 门槛）**：顶层选「单机 Fika」（本机同时当服务端与游戏客户端，仅装 Fika Plugin + Server，不含 Headless）或「Fika + Headless」。选「Fika + Headless」后第一行必须先填**服务端 IP**（+ 端口，默认 6969），未填时「服务端部署 · PC A」与「客户端部署 · PC B」两块灰显且无法部署；填好后服务端与客户端统一使用此 IP（网络共享目标自动取共享主机 IP）。「服务端部署 · PC A」为专用服务端主机，含 Headless 与一键启动脚本；「客户端部署 · PC B」仅装 Fika.Core.dll，不设 IP/端口，部署时按服务端 IP 自动在 `SPT_Runtime\user\Launcher\LauncherSettings.json` 的 `Servers` 中登记 `Fika Server`（`<服务端IP>:6969`）。
- **局域网版 Fika · 服务端 + Headless（PC A）**：按 `project-fika` 官方仓库拆分为 4 个独立包：① **Fika Plugin**（`Fika-Plugin` zip → 游戏根 `BepInEx`）、② **Fika Server**（`Fika-Server` zip → 服务端 `SPT_Runtime\user\mods\fika-server`，官方 3.x 包内是 `FikaServer.dll` / `FikaShared.dll` + `assets`，没有 `package.json`；旧版 zip 仍兼容）、③ **Fika Headless**（`Fika-Headless` zip 中的 `Fika.Headless.dll` → **默认直接装到 PC A 所选的 SPT+Fika 游戏目录**，官方 Remote Headless 方式不创建副本）、④ **Fika Headless Manager**（`Fika-Headless-Manager` zip 中的 `FikaHeadlessManager.exe` → 无头客户端根目录，默认即 PC A 的 SPT 目录）。
  - **Remote Headless 官方流程（PC A，默认）**：官方 Remote Headless 教程是在专用主机上装好 EFT、SPT、Fika 后，运行 Fika-Installer 的 `Advanced options → Install Fika Headless → Create a new headless profile`，把 `Fika.Headless.dll` 直接装进该 SPT 安装目录，再用同一目录的 `FikaHeadlessManager.exe` 启动无头客户端；日常游戏在另一台 PC（PC B）的独立客户端上玩。本工具 PC A 页默认按此流程执行：向所选 SPT 游戏目录安装同版本 `Fika.Core.dll`、`Fika.Headless.dll`、`FikaHeadlessManager.exe`，启用该目录的 `Fika.Headless.dll` 并生成 `Start_Fika_Server.bat`（一键启动 Fika + Headless 服务：先关闭旧进程、启动 `SPT.Server.exe`、等待初始化、再启动 `FikaHeadlessManager.exe`），**不会生成 `...-Headless` 副本**。PC A 这台机器不要再运行该目录的 `SPT.Launcher.exe` 作为日常游戏客户端。
  - 如需把无头端放到另一个已解压好的客户端目录，可在 PC A 页「无头端改用独立客户端目录（可选，通常留空）」手动指定；留空即直接使用上方所选的 SPT 目录。
  - **Local Headless（同一台电脑既玩游戏又开无头，单机页）**：官方 Local Headless 教程才需要另一份独立的 SPT+Fika 客户端副本；本工具只在「单机版 → 准备本地 Headless」时自动创建/补齐 `<游戏目录>-Headless`（NTFS 硬链接）副本，或使用你在界面选择的已有独立无头客户端目录。
  - 无论 Remote 还是 Local，无头客户端目录都必须同时具备 `Fika.Core.dll`（Fika-Plugin）、已启用的 `Fika.Headless.dll` 与 `FikaHeadlessManager.exe`，三者缺一会停止部署并报错。Fika Headless 是客户端 BepInEx 插件（官方 README: Requires Fika-Plugin），由服务端主机上的无头客户端加载，不是装进 SPT 后端 `user/mods` 的服务端 Mod。
  - 自动校验 Plugin 与 Server 版本是否对应；**只需要填写服务端 IP，默认 `127.0.0.1`（或 `0.0.0.0`），不自动识别本机 IP，客户端不设置 IP 与端口**。涉及 IP 的文件只有三个，且全部设置为服务端 IP：`fika.jsonc`（`server.SPT.http.ip` / `backendIp`、`headless.scripts.forceIp`）、`HeadlessConfig.json`（`BackendUrl`）、`BepInEx\config\com.fika.core.cfg`（`Network → ForceIP`）。`fika.jsonc` 需先运行一次 `SPT.Server.exe` 才会生成，`HeadlessConfig.json` 需在 `fika.jsonc` 生成后再运行一次才会生成，因此服务端自动识别客户端 IP 没有意义，直接写服务端 IP；`http.json`、`database\server.json` 等 SPT 官方文件一概不涉及。客户端启动 `SPT.Launcher.exe` 后点「添加服务器」填入 `服务端IP:端口` 即可。服务端首次运行 `SPT.Server.exe` 生成的 `HeadlessConfig.json`（通常在 `assets\scripts\<档案UID>\` 下）会自动复制到游戏根目录，**与 `FikaHeadlessManager.exe` 同目录**，并生成 `Start_Fika_Server.bat`；`Start_Fika_Server.bat` 使用 `%~dp0` 定位目录、自动识别 `SPT\SPT.Server.exe` 或 `SPT_Runtime\SPT.Server.exe`、用 `timeout /t 15` 替代临时 `y.vbs`、启动前检查 `SPT.Server.exe` / `HeadlessConfig.json` / `FikaHeadlessManager.exe`，可直接双击一键拉起服务端 + 无头客户端。旧版若存在 `Start_headless_*.ps1` 仍会兼容更新其 `BackendUrl`，但**不再要求该脚本存在**。本机部署目录会自动放行防火墙 TCP 6969（网络共享目标改为提示在服务端电脑手动放行）。
  - 注意（Local 自动副本）：自动创建无头副本时会复制主客户端现有内容（硬链接/复制）；官方建议无头端只保留 Fika 与明确支持 Headless 的 Mod。Remote 模式直接在专用主机的 SPT 目录安装，也应只装兼容 Mod。
  - **自动首启服务端（仅本机部署目录，默认开启）**：`HeadlessConfig.json` 由 Fika 服务端首次启动 `SPT.Server.exe` 时生成（含服务端生成的档案 UID）。本机目录部署时会自动首启一次 `SPT.Server.exe`，等待 `HeadlessConfig.json` 生成后把它复制到游戏根目录、写入局域网 IP 并干净关闭服务端进程树；若首启失败（如缺少 .NET 10 或超时），会明确提示手动启动一次服务端后再到「环境检测与工具 → 应用 IP 配置」补齐。
  - **网络共享 / 另一台电脑部署目录（如 `\\192.168.0.106\...`）**：工具无法在另一台电脑上启动 `SPT.Server.exe`，也不会尝试。此时三个 Fika IP 配置与 `Start_Fika_Server.bat` 的后端地址会**自动使用 UNC 主机解析出的服务端 IP**（如 `192.168.0.106`），不会误用运行工具这台电脑（客户端 B）的本机 IP；已生成的错误 `BackendUrl` 也会被自动修正。需要生成 Headless 配置时部署会**暂停**并提示你到服务端电脑本机手动运行一次 `SPT.Server.exe`（生成 `fika.jsonc`），再运行一次以生成 `HeadlessConfig.json`；点击「已生成，继续检测」后，程序会检查 `HeadlessConfig.json`（不再检查 `Start_headless_*.ps1`）：未检测到就继续暂停并再次提示，检测到后自动复制到游戏根目录（与 `FikaHeadlessManager.exe` 同目录），再写入服务端 IP/别名并继续后续配置。远程目标下不会自动配置本机防火墙、不会自动启动服务端或无头客户端；防火墙、`Start_Fika_Server.bat` 与服务端启动都请在服务端电脑手动完成，界面与部署说明会给出提示。
- **局域网版 Fika · 客户端部署（PC B）**：解压客户端（可选附带启动器）或直接使用已解压好的游戏客户端目录，把启动器后端地址指向远端服务器局域网 IP，不启用 Headless；只需提供 **Fika Plugin** 包（可识别版本提示与 PC A 保持一致），部署后若未检测到 `Fika.Core.dll` 会给出明确警告。
- **直接使用已解压好的游戏目录**：单机、Fika 主机与 Fika 客户端页顶部都可勾选「使用已经解压好的…目录」，跳过客户端/服务端压缩包解压，直接在所选的版本根目录安装/更新 Fika 组件与配置（Fika 主机默认直接用这个 SPT 目录跑 Remote Headless，不复制副本；也可手动指定另一个独立无头客户端目录）。已有目录模式直接使用你选的版本根目录（根目录必须直接包含 `EscapeFromTarkov.exe`，服务端目录还需 `SPT_Runtime\\SPT.Server.exe` 或根目录 `SPT.Server.exe`）：**不会自动下钻上一级基础目录，也不做目录版本识别或界面线程递归扫描**，侧边栏版本留空；下载组件时直接在弹窗中手动选择对应官方分组。不会按压缩包名再套一层版本子目录，也不会擅自移动既有服务端目录结构。
- **取消需二次确认，取消后可继续**：点击「取消」会弹出确认对话框（默认按钮为“否”）；确认后解压（含 7-Zip）/硬链接复制/配置步骤会尽快停止并保留已完成文件，步骤状态标记为“已取消”。后台线程真正退出后才恢复「开始部署」；再次点击即可继续：已解压文件会覆盖重写，单机本地 Headless 自动创建的未完成无头副本依据完成标记自动补齐（不会把上次取消留下的半成品当作完整副本），同一个部署配置对象重试也不会重复套版本子目录。
- **重复部署校验提速（部署状态缓存）**：目标目录写入 `.spt_deploy_state.json`，记录已成功解压的客户端/服务端归档（大小 + 修改时间）和已安装的 Fika 组件（压缩包 SHA256 + 每个写入文件的相对路径和大小）。再次点击「开始部署」时，若压缩包未变且目标文件仍完好，会跳过客户端/服务端解压与各 Fika 组件的重复解压覆盖，但仍会重新应用 IP / `fika.jsonc` / Headless 配置，方便修正配置错误后快速重跑；压缩包内容变化、目标文件缺失/被改动或状态文件不存在时会自动重新解压/安装。缓存文件仅用于校验提速，不影响部署结果。
- **官方 Fika 包版本匹配下载（本地优先）**：每个 Fika 字段旁都有「下载」按钮，另有「一键下载官方匹配组件」。数据源仅为 `https://github.com/project-fika` 的 4 个官方仓库 Release；解析官方说明中的 `Compatible with EFT <版本>`、`Updated to SPT <版本>`、`Requires Fika <版本>` 组装兼容分组，再与用户已选客户端/服务端压缩包识别出的版本匹配。**未识别到游戏版本时绝不自动下载任何包**，会在对话框中提示手动选择与自己 SPT/EFT 对应的分组；下载后校验 SHA256、包类型与 Plugin/Server 版本一致性并缓存复用。
  - **GitHub API 限流兜底**：目录缓存为内存 30 分钟 + 磁盘 6 小时（`%LOCALAPPDATA%\SPT Deploy Studio\fika_catalog.json`，跨启动复用）；GitHub API 返回 403 rate limit 时自动改读公开的 `releases.atom` + `releases/expanded_assets` 页面（同样取官方说明、资产 SHA256，不消耗 API 额度，最近 10 个 Release 与磁盘旧条目合并）；网络全断且磁盘有旧目录时仍可浏览并下载；设置 `GITHUB_TOKEN` 或 `GH_TOKEN` 环境变量可为 API 使用 5000 次/小时的已认证额度。
- **下载保存目录**：所有「下载 / 获取」都保存到 `%LOCALAPPDATA%\SPT Deploy Studio\downloads`，可在「环境检测与工具」页或下载弹窗中修改并持久化。
- **SPT 服务端官方清单下载（动态版本，不写死）**：读取 SP-Tushonka 官方 SPT Installer 使用的 `release.json`（主机 `patcher.sp-tushonka.com` / `mirror.sp-tushonka.com` / `si.sp-tushonka.com`），按当前识别到的 EFT build 自动选中对应发布项（也可手动选任意官方版本），并列出该版本的官方镜像；下载后按清单哈希（新版 SHA-256，旧版 Base64 MD5）校验并检查 7z 文件头，清单缓存 30 分钟后失效、也可在对话框点「刷新官方清单」。只使用官方主机，不接网盘。官方清单解析逻辑见 [official_sources.py](C:/Users/admin/Desktop/project/spt-deploy-studio/spt_deploy_studio/core/official_sources.py)。
- **EFT 游戏客户端（官方渠道）**：SP-Tushonka/BSG 官方不提供旧版本客户端 zip 直链（BSG 旧 CDN 链接随线上更新失效；官方 SPT Installer 的做法是复制本机正版客户端再应用官方降级补丁）。点客户端字段「获取」会说明这一点，并提供「打开 BSG 官方下载页」与「下载官方 SPT 安装器」（`https://patcher.sp-tushonka.com/SPTInstaller.exe`，来自 sp-mod.com/installer）；本地选择压缩包始终可用。
- **旧版合并包兼容**：核心层仍兼容单一 Fika 合并包与官方 `Fika-Installer.exe`。
- **环境检测与工具**：逐项检测 7-Zip / .NET 10 / ASP.NET Core 10，缺失项可直接打开官方下载页；列出本机 IPv4 并可一键填入/复制；「我是服务端 PC A / 我是客户端 PC B」明确区分 IP 含义，可对已部署目录只重新应用 IP 配置而无需重新解压。
- **版本自动识别**：侧边栏根据所选客户端/服务端/Fika 压缩包名，以及已部署目录中的 `EscapeFromTarkov.exe` / `SPT.Server.exe` / `Fika.Core.dll` PE 版本资源与 SPT 配置，动态显示 EFT / SPT / Fika 版本与 build 号。
- **专注安装部署**：Mod 管理与版本兼容校验已独立为 [EFT_MOD_Manager](../EFT_MOD_Manager)，本工具只负责 SPT / Fika / Headless 的部署与配置。

## 目录结构

```text
spt-deploy-studio/
├── pyproject.toml
├── poetry.toml
├── README.md
├── spt_deploy_studio/
│   ├── __init__.py
│   ├── __main__.py          # 入口
│   ├── constants.py
│   ├── models.py
│   ├── core/
│   │   ├── archive.py       # 7-Zip / zip / py7zr 解压
│   │   ├── config_patch.py  # JSON / JSONC 配置修改、备份、防火墙
│   │   ├── deployer.py      # 部署流程编排
│   │   ├── downloads.py     # 官方 Fika Release 清单 / SHA256 下载校验
│   │   ├── environment.py   # 环境检测
│   │   ├── fika_packages.py # Fika 三分包识别 / 版本校验 / 定向安装
│   │   ├── official_sources.py # SP-Tushonka 官方 SPT 发布清单解析 / 官方镜像下载校验
│   │   ├── paths.py         # 版本子目录解析
│   │   ├── server_bootstrap.py # 自动首启服务端生成 Headless 配置
│   │   ├── version_detect.py# EFT / SPT / Fika 版本识别
│   │   └── report.py        # 部署说明生成
│   └── ui/
│       ├── theme.py         # 暗色现代化 QSS
│       ├── widgets.py       # 自定义控件
│       └── main_window.py   # 主窗口
├── assets/icon.ico
├── scripts/build_exe.py     # PyInstaller 打包入口
├── SPTDeployStudio.spec     # 便携 PyInstaller spec
└── tests/
```

## 开发环境

本项目使用 **Poetry** 管理依赖，建议在 **PyCharm** 中打开项目根目录并将解释器指向 `.venv`：

```powershell
poetry install
poetry run spt-deploy
poetry run pytest
```

## 打包为单文件 exe

使用 **PyInstaller**（已集成在 dev 依赖与 `scripts/build_exe.py`，并配有图标 `assets/icon.ico`）：

```powershell
poetry run build-exe
# 或 poetry run python scripts/build_exe.py
```

产物：`dist\SPTDeployStudio.exe`（单文件、无控制台窗口，双击即可运行，可发给没有 Python 环境的电脑）。构建参数保存在 `SPTDeployStudio.spec`，需要自定义图标或包含额外数据时可修改后执行：

```powershell
poetry run pyinstaller SPTDeployStudio.spec --noconfirm
```

> 单文件模式启动时会把内置资源解压到临时目录，首次启动约需 5~10 秒（之后更快）；打包脚本已排除 tkinter 以及 QtNetwork / QtQml / QtQuick / QtMultimedia / QtSql / QtWebEngine 等无用模块，并依靠 PyInstaller 自带 hook 收集 PyQt6 平台插件，最终体积约 **37 MB**。杀毒软件偶尔会误报 PyInstaller 打包的程序，属于常见现象，可添加信任。
>
> 已支持：`--onefile`（单文件）、`--windowed`（无控制台窗口）、自定义图标 `assets/icon.ico`。

### 通过 GitHub 自动发行 exe（推荐）

仓库已配置 `.github/workflows/release.yml`：在 GitHub 上打一个 `v*` 格式的 tag（例如 `v1.0.1`），Actions 会自动在 Windows 环境安装 Python 3.12 + Poetry、跑全量测试、执行 `poetry run build-exe`，并把 `SPTDeployStudio-v1.0.1.exe` 作为附件发布到对应 GitHub Release，无需本地安装 Python 或 PyInstaller。

```powershell
git tag v1.0.1
git push origin v1.0.1
```

也可以在仓库 Actions 页面手动触发 `Release exe`（`workflow_dispatch`），此时只构建并上传 Actions 产物，不会创建 Release。

## 重要约定（来自社区安装帖）

1. 部署路径必须为**纯英文 / ASCII**，不要包含中文；
2. 需要安装最新 **.NET 10.0.X** 与 **ASP.NET 10.0.X** 运行库；
3. 物理内存建议 ≥ 32GB，虚拟内存设为物理内存的 1~1.2 倍；
4. 优先使用 7-Zip / WinRAR / Bandizip 解压，本工具会自动优先调用 7-Zip；
5. 服务端与客户端的 SPT、Fika 版本（含 `Fika.Core.dll`）必须完全一致；
6. 远程 Headless 是 Fika 官方推荐的高性能方案，但它不是“无显卡的纯服务端”：本质是一份独立的 SPT+Fika 客户端 + `Fika.Headless` 插件（依赖 Fika-Plugin），由 Fika Headless Manager 启动；日常客户端不要放 `Fika.Headless.dll`，无头端仅装 AI / 刷怪 / 明确支持无头的 Mod。

## 参考资料

- [SPT 5.0.0-48982 安装帖](https://sns.oddba.cn/article/FzQApPqjRDp)
- [SPT-AKI 服务端与客户端分离部署](https://sns.oddba.cn/article/7O85JQvQxbO)
- [SPT 5.0 48982 Fika 3.0 共享测试 Fix1.3](https://sns.oddba.cn/article/L8JeQz7J0vZ)
- [Project Fika · Headless Client（官方说明）](https://wiki.project-fika.com/advanced-features/headless-client)
- [Project Fika · Remote Headless Client](https://wiki.project-fika.com/advanced-features/headless-client/remote-headless-client)
- [Project Fika · Local Headless Client（官方安装步骤）](https://wiki.project-fika.com/advanced-features/headless-client/local-headless-client)
- [project-fika/Fika-Headless（README: Requires Fika-Plugin）](https://github.com/project-fika/Fika-Headless)
- [project-fika/Fika-Installer（官方 Headless 安装器源码）](https://github.com/project-fika/Fika-Installer)
- [Project Fika · Server Configuration](https://wiki.project-fika.com/fika-configuration/server)
