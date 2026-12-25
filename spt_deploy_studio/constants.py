"""全局常量与社区资料链接。"""

APP_NAME = "SPT Deploy Studio"
APP_SUBTITLE = "SPT / SPTushonka 离线版 · Fika 局域网部署中心"
APP_VERSION = "1.0.0"
ORG_NAME = "SPT Deploy Studio"

DEFAULT_PORT = 6969

CLIENT_EXE = "EscapeFromTarkov.exe"
SERVER_EXE = "SPT.Server.exe"
LAUNCHER_EXE = "SPT.Launcher.exe"
HEADLESS_MANAGER_EXE = "FikaHeadlessManager.exe"
FIKA_INSTALLER_EXE = "Fika-Installer.exe"
HEADLESS_CONFIG_FILE = "HeadlessConfig.json"
# Fika 服务端主机一键启动脚本（启动 SPT.Server + FikaHeadlessManager，本质是服务器）
FIKA_SERVER_START_BAT = "Start_Fika_Server.bat"
LEGACY_HEADLESS_START_BAT = "Start_Headless.bat"
FIKA_SERVER_SCRIPT_MARKER = "SPT Deploy Studio - Fika Server Launcher"

SERVER_RUNTIME_DIR = "SPT_Runtime"
FIKA_PLUGIN_DIR = "BepInEx/plugins/fika"
FIKA_CORE_DLL = "Fika.Core.dll"
FIKA_HEADLESS_DLL = "Fika.Headless.dll"

ARCHIVE_SUFFIXES = (".zip", ".7z", ".rar", ".tar", ".gz")
REQUIRED_DOTNET_MAJOR = "10."

ARTICLE_INSTALL_URL = "https://sns.oddba.cn/article/FzQApPqjRDp"
ARTICLE_SPLIT_URL = "https://sns.oddba.cn/article/7O85JQvQxbO"
ARTICLE_FIKA_48982_URL = "https://sns.oddba.cn/article/L8JeQz7J0vZ"
WIKI_REMOTE_HEADLESS_URL = (
    "https://wiki.project-fika.com/advanced-features/headless-client/remote-headless-client"
)
WIKI_SERVER_CONFIG_URL = "https://wiki.project-fika.com/fika-configuration/server"
FIKA_INSTALLER_RELEASE_URL = "https://github.com/project-fika/Fika-Installer/releases/latest"
SEVENZIP_DOWNLOAD_URL = "https://www.7-zip.org/download.html"
DOTNET_10_DOWNLOAD_URL = "https://dotnet.microsoft.com/download/dotnet/10.0"

STEP_LABELS = (
    "环境预检",
    "解压游戏客户端",
    "解压 SPT 服务端",
    "校验目录结构",
    "部署 Fika 组件",
    "写入 Fika / 局域网配置",
    "配置防火墙规则",
    "自动完成 Headless 配置",
    "生成部署报告",
)
