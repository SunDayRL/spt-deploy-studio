# SPT Deploy Studio

面向 **SPT / SPTushonka 5.0.0（EFT 1.3.5.1-48982）** 的现代化 PyQt6 桌面部署工具，支持：

- **单机离线版一键部署**：选择客户端压缩包 + SPT 服务端压缩包 + 基础目录，自动在其下按客户端压缩包文件名建立版本子目录（如 `C:\EFT\1.3.5.1.48982`），解压、规范化目录、校验环境并生成启动说明；可选启用「单机版 Fika 配置 / 本地 Headless」（后端保持 `127.0.0.1`）。
- **局域网版 Fika · 服务端 + Headless（PC A）**：按 `project-fika` 官方仓库拆分为 4 个独立选择：① **Fika Plugin**（`Fika-Plugin` zip → `BepInEx`）、② **Fika Server**（`Fika-Server-CSharp` zip → `SPT/user/mods` 或 `SPT_Runtime/user/mods`）、③ **Fika Headless**（`Fika-Headless` zip → **只装到无头副本**，不污染日常客户端）、④ **Fika Headless Manager**（`Fika-Headless-Manager` zip 中的 `FikaHeadlessManager.exe` → 无头副本根目录）；自动校验 Plugin 与 Server 版本是否对应，自动写入局域网 IP 与 Headless 配置（`http.json`、`server.json`；若 `fika.jsonc` 尚未生成则按官方默认模板预生成，含 `forceIp`/`amount`/`generate`/`aliases`；已存在的 `Start_headless_*.ps1` 与 `HeadlessConfig.json` 也会自动改写/就位，启用无头副本的 `Fika.Headless.dll`、生成 `Start_Headless.bat`），放行防火墙 6969 端口；无头副本用 NTFS 硬链接创建，几乎不占额外空间。
  - **自动首启服务端（默认开启）**：`HeadlessConfig.json` 与 `Start_headless_*.ps1` 由 Fika 服务端首次启动 `SPT.Server.exe` 时生成（含服务端生成的档案 UID）。部署阶段会自动首启一次 `SPT.Server.exe`，等待这两个文件生成后写入局域网 IP 并干净关闭服务端进程树；若首启失败（如缺少 .NET 10 或超时），会明确提示手动启动一次服务端后再到「环境检测与工具 → 应用 IP 配置」补齐。
- **局域网版 Fika · 客户端部署（PC B）**：解压客户端（可选附带启动器），把启动器后端地址指向远端服务器局域网 IP，不启用 Headless；只需提供 **Fika Plugin** 包（可识别版本提示与 PC A 保持一致），部署后若未检测到 `Fika.Core.dll` 会给出明确警告。
- **官方 Fika 包版本匹配下载（本地优先）**：每个 Fika 字段旁都有「下载」按钮，另有「一键下载官方匹配组件」。数据源仅为 `https://github.com/project-fika` 的 4 个官方仓库 Release；解析官方说明中的 `Compatible with EFT <版本>`、`Updated to SPT <版本>`、`Requires Fika <版本>` 组装兼容分组，再与用户已选客户端/服务端压缩包识别出的版本匹配。**未识别到游戏版本时绝不自动下载任何包**，会在对话框中提示手动选择与自己 SPT/EFT 对应的分组；下载后校验 SHA256、包类型与 Plugin/Server 版本一致性并缓存复用。
  - **GitHub API 限流兜底**：目录缓存为内存 30 分钟 + 磁盘 6 小时（`%LOCALAPPDATA%\SPT Deploy Studio\fika_catalog.json`，跨启动复用）；GitHub API 返回 403 rate limit 时自动改读公开的 `releases.atom` + `releases/expanded_assets` 页面（同样取官方说明、资产 SHA256，不消耗 API 额度，最近 10 个 Release 与磁盘旧条目合并）；网络全断且磁盘有旧目录时仍可浏览并下载；设置 `GITHUB_TOKEN` 或 `GH_TOKEN` 环境变量可为 API 使用 5000 次/小时的已认证额度。
- **下载保存目录**：所有「下载 / 获取」都保存到 `%LOCALAPPDATA%\SPT Deploy Studio\downloads`，可在「环境检测与工具」页或下载弹窗中修改并持久化。
- **SPT 服务端官方清单下载（动态版本，不写死）**：读取 SP-Tushonka 官方 SPT Installer 使用的 `release.json`（主机 `patcher.sp-tushonka.com` / `mirror.sp-tushonka.com` / `si.sp-tushonka.com`），按当前识别到的 EFT build 自动选中对应发布项（也可手动选任意官方版本），并列出该版本的官方镜像；下载后按清单哈希（新版 SHA-256，旧版 Base64 MD5）校验并检查 7z 文件头，清单缓存 30 分钟后失效、也可在对话框点「刷新官方清单」。只使用官方主机，不接网盘。官方清单解析逻辑见 [official_sources.py](C:/Users/admin/Desktop/project/spt-deploy-studio/spt_deploy_studio/core/official_sources.py)。
- **EFT 游戏客户端（官方渠道）**：SP-Tushonka/BSG 官方不提供旧版本客户端 zip 直链（BSG 旧 CDN 链接随线上更新失效；官方 SPT Installer 的做法是复制本机正版客户端再应用官方降级补丁）。点客户端字段「获取」会说明这一点，并提供「打开 BSG 官方下载页」与「下载官方 SPT 安装器」（`https://patcher.sp-tushonka.com/SPTInstaller.exe`，来自 sp-mod.com/installer）；本地选择压缩包始终可用。
- **旧版合并包兼容**：核心层仍兼容单一 Fika 合并包与官方 `Fika-Installer.exe`。
- **环境检测与工具**：逐项检测 7-Zip / .NET 10 / ASP.NET Core 10，缺失项可直接打开官方下载页；列出本机 IPv4 并可一键填入/复制；「我是服务端 PC A / 我是客户端 PC B」明确区分 IP 含义，可对已部署目录只重新应用 IP 配置而无需重新解压。
- **版本自动识别**：侧边栏根据所选客户端/服务端/Fika 压缩包名，以及已部署目录中的 `EscapeFromTarkov.exe` / `SPT.Server.exe` / `Fika.Core.dll` PE 版本资源与 SPT 配置，动态显示 EFT / SPT / Fika 版本与 build 号。
- **Mod 清单（不自动下载）**：扫描已部署目录中的客户端 Mod（`BepInEx\plugins`）与服务端 Mod（`SPT\user\mods`），可把已安装列表一键设为「我的常用 Mod 清单」，手动增删改条目，换版本后逐项核对已安装 / 未安装 / 部分缺失 / 版本不一致，并可导入导出 JSON 清单与逐项勾选的 TXT/Markdown 清单。清单默认保存在 `%LOCALAPPDATA%\SPT Deploy Studio\mod_list.json`，绝不会自动下载或安装任何第三方 Mod。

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
│   │   ├── modlist.py       # Mod 清单扫描 / 比对 / JSON 与文本导出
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

## 重要约定（来自社区安装帖）

1. 部署路径必须为**纯英文 / ASCII**，不要包含中文；
2. 需要安装最新 **.NET 10.0.X** 与 **ASP.NET 10.0.X** 运行库；
3. 物理内存建议 ≥ 32GB，虚拟内存设为物理内存的 1~1.2 倍；
4. 优先使用 7-Zip / WinRAR / Bandizip 解压，本工具会自动优先调用 7-Zip；
5. 服务端与客户端的 SPT、Fika 版本（含 `Fika.Core.dll`）必须完全一致；
6. 远程 Headless 是 Fika 官方推荐的高性能方案，Headless 端仅装 AI / 刷怪 / 明确支持无头的 Mod。

## 参考资料

- [SPT 5.0.0-48982 安装帖](https://sns.oddba.cn/article/FzQApPqjRDp)
- [SPT-AKI 服务端与客户端分离部署](https://sns.oddba.cn/article/7O85JQvQxbO)
- [SPT 5.0 48982 Fika 3.0 共享测试 Fix1.3](https://sns.oddba.cn/article/L8JeQz7J0vZ)
- [Project Fika · Remote Headless Client](https://wiki.project-fika.com/advanced-features/headless-client/remote-headless-client)
- [Project Fika · Server Configuration](https://wiki.project-fika.com/fika-configuration/server)
