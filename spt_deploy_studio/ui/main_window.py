"""主窗口：模式切换、表单、部署执行与日志。"""

from __future__ import annotations

import os
import threading
from pathlib import Path

from PyQt6.QtCore import QSettings, QStandardPaths, Qt, QThread, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QDesktopServices
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QGridLayout,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from spt_deploy_studio.constants import (
    APP_NAME,
    APP_VERSION,
    ARTICLE_FIKA_48982_URL,
    ARTICLE_INSTALL_URL,
    DOTNET_10_DOWNLOAD_URL,
    SEVENZIP_DOWNLOAD_URL,
    ARTICLE_SPLIT_URL,
    DEFAULT_PORT,
    FIKA_INSTALLER_RELEASE_URL,
    ORG_NAME,
    WIKI_REMOTE_HEADLESS_URL,
    WIKI_SERVER_CONFIG_URL,
)
from spt_deploy_studio.core.deployer import DeployCallbacks, DeployResult, Deployer
from spt_deploy_studio.core.environment import environment_summary
from spt_deploy_studio.core.downloads import (
    COMPONENT_ORDER,
    RELEASE_LABELS,
    DownloadGroup,
    build_compatibility_groups,
    detect_game_identity,
    download_group,
    fetch_catalog,
    match_groups,
)
from spt_deploy_studio.core.fika_packages import check_pair_compatibility, inspect_fika_archive
from spt_deploy_studio.core.official_sources import (
    EFT_OFFICIAL_PAGE,
    SPT_INSTALLER_PAGE,
    SPT_INSTALLER_URL,
    OfficialMirror,
    SptRelease,
    download_official_installer,
    download_spt_release,
    fetch_spt_releases,
    match_release_index,
)
from spt_deploy_studio.core.modlist import (
    SIDE_LABELS,
    SIDE_ORDER,
    STATUS_LABELS,
    CheckResult,
    InstalledMod,
    ModListDocument,
    ModRequirement,
    build_document,
    check_requirements,
    format_mod_list_text,
    load_mod_list,
    normalize_side,
    requirements_from_installed,
    save_mod_list,
    scan_installed_mods,
    summarize_results,
)
from spt_deploy_studio.core.paths import resolve_target_dir
from spt_deploy_studio.core.version_detect import (
    VersionInfo,
    detect_from_deployment,
    detect_from_filename,
    merge_versions,
)
from spt_deploy_studio.models import DeployConfig, Mode
from spt_deploy_studio.ui.widgets import FieldCard, LogConsole, Sidebar, StepList, TitleBar

# 悬停提示：UI 文案/布局不变，仅解释“服务端/客户端”在这套 Fika 部署里的实际含义
TOOLTIP_FIKA_HOST = (
    "服务端（PC A）= 专门负责开房间、托管战局的电脑。\n"
    "部署好后，每天只需要在这台电脑上双击 Start_Fika_Server.bat，"
    "它会自动启动服务端和无头客户端，之后就不用管了，保持开机即可。\n"
    "这台电脑本身不用来玩游戏，也不要打开 SPT.Launcher.exe；"
    "推荐单独用一台电脑跑，不拖累你玩游戏的帧数。\n"
    "通过 \\\\192.168.x.x\\... 网络共享部署时，填的就是那台共享主机所在的电脑。"
)
TOOLTIP_FIKA_CLIENT = (
    "客户端（PC B）= 你自己或朋友真正用来玩游戏的电脑。\n"
    "部署好后，每天只需要启动 SPT.Launcher.exe 进游戏，"
    "不用管 SPT.Server.exe，也不用管 Headless。\n"
    "进游戏后点 Host Raid → 勾选 Use Headless Host，就会由服务端那台电脑托管战局，"
    "你的电脑只负责画面渲染，帧数更高。每一台玩游戏的电脑都选这项。"
)
TOOLTIP_RECONF_HOST = (
    "选择你正在配置的是「服务端电脑（PC A）」：\n"
    "这里的 IP 填服务端电脑自己的局域网 IP，也就是其他玩家启动器里要填的地址。\n"
    "如果是通过网络共享（如 \\\\192.168.0.106\\...）配置远端电脑，工具会自动取共享主机的 IP。"
)
TOOLTIP_RECONF_CLIENT = (
    "选择你正在配置的是「用来玩游戏的电脑（PC B）」：\n"
    "这里的 IP 要填服务端电脑（PC A）的局域网 IP，不是这台游戏电脑自己的 IP。"
)


class DeployWorker(QThread):
    log_signal = pyqtSignal(str, str)
    progress_signal = pyqtSignal(float, str)
    step_signal = pyqtSignal(int, str)
    finished_signal = pyqtSignal(object)
    confirm_signal = pyqtSignal(str, str)

    def __init__(self, config: DeployConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.config = config
        self._cancel = threading.Event()
        self._confirm_event = threading.Event()
        self._confirm_result = False

    def cancel(self) -> None:
        self._cancel.set()

    def submit_confirm(self, accepted: bool) -> None:
        self._confirm_result = accepted
        self._confirm_event.set()

    def _ask_confirm(self, title: str, message: str) -> bool:
        """后台线程请求主线程显示确认对话框，并等待用户操作后再继续检测/取消。"""
        self._confirm_event.clear()
        self.confirm_signal.emit(title, message)
        while not self._confirm_event.wait(0.1):
            if self._cancel.is_set():
                return False
        return self._confirm_result

    def run(self) -> None:
        cb = DeployCallbacks(
            log=lambda msg, level="info": self.log_signal.emit(msg, level),
            progress=lambda pct, label: self.progress_signal.emit(pct, label),
            step=lambda idx, status: self.step_signal.emit(idx, status),
            cancel_check=self._cancel.is_set,
            confirm=self._ask_confirm,
        )
        result = Deployer(self.config, cb).run()
        self.finished_signal.emit(result)


class CatalogWorker(QThread):
    """后台拉取 project-fika 官方 Release 目录。"""
    finished_catalog = pyqtSignal(object, str)

    def __init__(self, force_refresh: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.force_refresh = force_refresh

    def run(self) -> None:
        try:
            catalog, err = fetch_catalog(force_refresh=self.force_refresh)
            self.finished_catalog.emit(build_compatibility_groups(catalog), err)
        except Exception as exc:
            self.finished_catalog.emit([], str(exc))


class DownloadWorker(QThread):
    status = pyqtSignal(float, str)
    finished_download = pyqtSignal(object, str)

    def __init__(self, group: DownloadGroup, components: tuple[str, ...], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.group = group
        self.components = components
        self.dest_dir = Path.home()
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            paths = download_group(
                self.group,
                self.components,
                self.dest_dir,
                on_progress=lambda p, s: self.status.emit(p, s),
                cancel_check=self._cancel.is_set,
            )
            self.finished_download.emit(paths, "")
        except Exception as exc:
            self.finished_download.emit({}, str(exc))


class SptManifestWorker(QThread):
    """后台读取 SP-Tushonka 官方 release.json 发布清单。"""
    finished_manifest = pyqtSignal(object, str, str)

    def __init__(self, force_refresh: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.force_refresh = force_refresh

    def run(self) -> None:
        try:
            releases, source, err = fetch_spt_releases(force_refresh=self.force_refresh)
            self.finished_manifest.emit(releases, source, err)
        except Exception as exc:  # noqa: BLE001 - 交给 UI 显示
            self.finished_manifest.emit([], "", str(exc))


class SptDownloadWorker(QThread):
    status = pyqtSignal(float, str)
    finished_download = pyqtSignal(object, str)

    def __init__(self, release: SptRelease, mirror: OfficialMirror, dest_dir: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.release = release
        self.mirror = mirror
        self.dest_dir = Path(dest_dir)
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            path = download_spt_release(
                self.release,
                self.mirror,
                self.dest_dir,
                on_progress=lambda p, s: self.status.emit(p, s),
                cancel_check=self._cancel.is_set,
            )
            self.finished_download.emit(path, "")
        except Exception as exc:  # noqa: BLE001
            self.finished_download.emit(None, str(exc))


class InstallerDownloadWorker(QThread):
    status = pyqtSignal(float, str)
    finished_download = pyqtSignal(object, str)

    def __init__(self, dest_dir: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.dest_dir = Path(dest_dir)
        self._cancel = threading.Event()

    def run(self) -> None:
        try:
            path = download_official_installer(
                self.dest_dir,
                on_progress=lambda p, s: self.status.emit(p, s),
                cancel_check=self._cancel.is_set,
            )
            self.finished_download.emit(path, "")
        except Exception as exc:  # noqa: BLE001
            self.finished_download.emit(None, str(exc))


class SptReleaseDialog(QDialog):
    """从 SP-Tushonka 官方 release.json 动态列出的 SPT 版本中选择下载。"""

    def __init__(self, releases: list[SptRelease], build: str, spt: str, source: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("下载 SPT 服务端 · SP-Tushonka 官方发布清单")
        self.setMinimumWidth(720)
        self.releases = releases
        self.source = source
        self.refresh_requested = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        intro = QLabel(
            "数据源：SP-Tushonka 官方 SPT Installer 使用的 release.json"
            f"（命中的官方主机：{source or '—'}）。\n"
            "下方所有版本与镜像均来自官方清单，动态更新；下载后按清单哈希（SHA-256 / Base64 MD5）校验并检查 7z 文件头。\n"
            + (f"当前识别：EFT build {build}" if build else "当前未从已选压缩包识别到 EFT build，请按你的客户端版本手动选择：")
        )
        intro.setObjectName("hint")
        intro.setWordWrap(True)
        intro.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(intro)

        section = QLabel("选择官方发布的 SPT 版本")
        section.setObjectName("sectionTitle")
        layout.addWidget(section)
        self.release_buttons: list[QRadioButton] = []
        self.release_group = QButtonGroup(self)
        self.release_group.setExclusive(True)
        for r in releases:
            btn = QRadioButton(f"{r.label}   [.7z]")
            btn.setObjectName("fieldLabel")
            btn.toggled.connect(self._on_release_changed)
            self.release_group.addButton(btn)
            self.release_buttons.append(btn)
            layout.addWidget(btn)
        self.release_buttons[match_release_index(releases, build, spt)].setChecked(True)

        mirror_row = QHBoxLayout()
        mirror_label = QLabel("官方下载镜像")
        mirror_label.setObjectName("fieldLabel")
        self.mirror_combo = QComboBox()
        self.mirror_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.mirror_combo.setMinimumContentsLength(20)
        self.mirror_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        mirror_row.addWidget(mirror_label)
        mirror_row.addWidget(self.mirror_combo, 1)
        layout.addLayout(mirror_row)

        self.detail = QLabel("")
        self.detail.setObjectName("hint")
        self.detail.setWordWrap(True)
        self.detail.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.detail)
        self._on_release_changed()

        btns = QHBoxLayout()
        refresh = QPushButton("刷新官方清单")
        refresh.setObjectName("ghost")

        def _request_refresh() -> None:
            self.refresh_requested = True
            self.accept()

        refresh.clicked.connect(_request_refresh)
        btns.addWidget(refresh)
        btns.addStretch(1)
        cancel = QPushButton("取消")
        cancel.setObjectName("secondary")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("开始下载")
        ok.setObjectName("primary")
        ok.setFixedWidth(120)
        ok.clicked.connect(self.accept)
        btns.addWidget(cancel)
        btns.addWidget(ok)
        layout.addLayout(btns)

    def _current_release(self) -> SptRelease | None:
        for btn, release in zip(self.release_buttons, self.releases, strict=False):
            if btn.isChecked():
                return release
        return None

    def _on_release_changed(self, *_args) -> None:
        if not hasattr(self, "mirror_combo") or not hasattr(self, "detail"):
            return
        release = self._current_release()
        self.mirror_combo.clear()
        if release is None:
            return
        for m in release.mirrors:
            algo = f" · {m.algorithm}" if m.algorithm else ""
            self.mirror_combo.addItem(f"{m.name}{algo} — {m.url}", m)
        runtimes = "、".join(
            f"{r.get('DisplayName', '')} ≥ {r.get('MinimumVersion', '')}".strip()
            for r in release.required_runtimes
        )
        self.detail.setText(
            f"运行库要求：{runtimes or '无'}。  运行时目录：{release.runtime_folder or '（根目录）'}。"
            f"  文件名：{release.archive_name}。  Source: {self.source}"
        )

    def selected_release_mirror(self) -> tuple[SptRelease | None, OfficialMirror | None]:
        release = self._current_release()
        mirror = self.mirror_combo.currentData()
        return release, mirror if isinstance(mirror, OfficialMirror) else None


class DownloadDialog(QDialog):
    """选择官方 Fika 兼容版本分组与组件。"""

    def __init__(
        self,
        groups: list[DownloadGroup],
        default_components: tuple[str, ...],
        identity_text: str,
        download_dir: Path,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("下载官方 Fika 组件 · project-fika")
        self.setMinimumWidth(560)
        self.groups = groups
        self.chosen_dir = Path(download_dir)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(12)

        intro = QLabel(
            "数据源：https://github.com/project-fika 官方 Release（SHA256 校验）。\n"
            "目录本地缓存 6 小时；GitHub API 限流时自动改用官方 Release 页面解析，可点「刷新目录」重新查询。\n"
            + (f"当前识别版本：{identity_text}\n" if identity_text else "当前未识别游戏版本，请手动选择与你游戏匹配的分组：\n")
            + "若列表中没有与你 SPT/EFT 匹配的版本，请点「取消」并自行选择本地压缩包。"
        )
        intro.setObjectName("hint")
        intro.setWordWrap(True)
        intro.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(intro)

        dir_row = QHBoxLayout()
        dir_row.setSpacing(8)
        dir_label = QLabel("下载保存目录")
        dir_label.setObjectName("fieldLabel")
        self.dir_edit = QLineEdit(str(self.chosen_dir))
        self.dir_edit.setReadOnly(True)
        browse = QPushButton("更改…")
        browse.setObjectName("secondary")
        browse.setFixedWidth(70)

        def _pick_dir() -> None:
            selected = QFileDialog.getExistingDirectory(self, "选择下载保存目录", str(self.chosen_dir))
            if selected:
                self.chosen_dir = Path(selected)
                self.dir_edit.setText(selected)

        browse.clicked.connect(_pick_dir)
        dir_row.addWidget(dir_label)
        dir_row.addWidget(self.dir_edit, 1)
        dir_row.addWidget(browse)
        layout.addLayout(dir_row)

        self.group_buttons: list[QRadioButton] = []
        self.radio_group = QButtonGroup(self)
        self.radio_group.setExclusive(True)
        for idx, group in enumerate(groups[:14]):
            comps = "、".join(RELEASE_LABELS[c].split("（")[0] for c in COMPONENT_ORDER if c in group.assets)
            btn = QRadioButton(f"{group.title}   [{comps}]")
            btn.setObjectName("fieldLabel")
            self.radio_group.addButton(btn)
            self.group_buttons.append(btn)
            layout.addWidget(btn)
        if self.group_buttons:
            self.group_buttons[0].setChecked(True)

        layout.addSpacing(4)
        section = QLabel("要下载的组件")
        section.setObjectName("sectionTitle")
        layout.addWidget(section)
        self.comp_checks: dict[str, QCheckBox] = {}
        row = QHBoxLayout()
        row.setSpacing(14)
        for comp in COMPONENT_ORDER:
            cb = QCheckBox(RELEASE_LABELS[comp].split("（")[0])
            cb.setChecked(comp in default_components)
            self.comp_checks[comp] = cb
            row.addWidget(cb)
        layout.addLayout(row)

        btns = QHBoxLayout()
        self.refresh_requested = False
        refresh = QPushButton("刷新目录")
        refresh.setObjectName("ghost")
        def _request_refresh() -> None:
            self.refresh_requested = True
            self.accept()
        refresh.clicked.connect(_request_refresh)
        btns.addWidget(refresh)
        btns.addStretch(1)
        cancel = QPushButton("取消")
        cancel.setObjectName("secondary")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("开始下载")
        ok.setObjectName("primary")
        ok.setFixedWidth(120)
        ok.clicked.connect(self.accept)
        btns.addWidget(cancel)
        btns.addWidget(ok)
        layout.addLayout(btns)

    def selected_group(self) -> DownloadGroup | None:
        for btn, group in zip(self.group_buttons, self.groups[:14], strict=False):
            if btn.isChecked():
                return group
        return None

    def selected_components(self) -> tuple[str, ...]:
        return tuple(c for c in COMPONENT_ORDER if self.comp_checks[c].isChecked())


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMinimumSize(1180, 760)
        self.resize(1320, 840)
        self.settings = QSettings(ORG_NAME, APP_NAME)
        self.worker: DeployWorker | None = None
        self.download_worker: DownloadWorker | None = None
        self.game_download_worker: SptDownloadWorker | None = None
        self.spt_manifest_worker: SptManifestWorker | None = None
        self.installer_worker: InstallerDownloadWorker | None = None
        default_dir = Path(
            os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        ) / "SPT Deploy Studio" / "downloads"
        self.download_dir = default_dir
        self.catalog_worker: CatalogWorker | None = None
        self._download_targets: dict[str, FieldCard] = {}
        self.installed_mods: list[InstalledMod] = []
        self.mod_check_results: list[CheckResult] = []
        self.mod_manifest_path = self._default_mod_manifest_path()
        self.mod_manifest_dirty = False
        self._manifest_load_failed = False
        self._fika_pair_labels: list[QLabel] = []
        self._fika_role_labels: list[QLabel] = []
        self._close_requested = False

        self._build_ui()
        self._connect_signals()
        self._load_settings()
        self._refresh_environment()
        self._on_nav_changed()
        self._load_mod_manifest_into_table()

    # ---------------- UI 构建 ----------------

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(8, 8, 8, 8)

        root = QFrame()
        root.setObjectName("root")
        outer.addWidget(root)
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self.titlebar = TitleBar()
        root_layout.addWidget(self.titlebar)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        root_layout.addLayout(body, 1)

        self.sidebar = Sidebar()
        body.addWidget(self.sidebar)

        content = QFrame()
        content.setObjectName("content")
        body.addWidget(content, 1)
        c_layout = QVBoxLayout(content)
        c_layout.setContentsMargins(18, 14, 18, 14)
        c_layout.setSpacing(12)

        main_row = QHBoxLayout()
        main_row.setSpacing(14)
        c_layout.addLayout(main_row, 1)

        self.pages = QStackedWidget()
        self.pages.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(self.pages)
        main_row.addWidget(scroll, 1)

        self.step_list = StepList()
        self.step_list.setFixedWidth(215)
        main_row.addWidget(self.step_list)

        # 底部操作栏
        action_bar = QHBoxLayout()
        action_bar.setSpacing(12)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setFixedHeight(14)
        self.progress_label = QLabel("准备就绪")
        self.progress_label.setObjectName("statusLabel")
        self.progress_label.setMinimumWidth(280)
        self.cancel_btn = QPushButton("取消")
        self.cancel_btn.setObjectName("danger")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.setFixedWidth(84)
        self.start_btn = QPushButton("开始部署")
        self.start_btn.setObjectName("primary")
        self.start_btn.setFixedWidth(140)
        action_bar.addWidget(self.progress, 1)
        action_bar.addWidget(self.progress_label)
        action_bar.addWidget(self.cancel_btn)
        action_bar.addWidget(self.start_btn)
        c_layout.addLayout(action_bar)

        self.log_console = LogConsole()
        self.log_console.setFixedHeight(155)
        c_layout.addWidget(self.log_console)

        self.resolved_labels: dict[str, QLabel] = {}
        self._build_pages()

    def _add_target_card(self, layout: QVBoxLayout, key: str, card: FieldCard) -> None:
        layout.addWidget(card)
        label = QLabel("实际部署路径：基础路径 \\ <客户端压缩包文件名>")
        label.setObjectName("hint")
        label.setContentsMargins(16, 0, 0, 4)
        label.setWordWrap(True)
        label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(label)
        self.resolved_labels[key] = label

    def _update_resolved_labels(self) -> None:
        for key, target_card, client_card in (
            ("standalone", self.t_standalone, self.c_standalone),
            ("host", self.t_host, self.c_host),
            ("client", self.t_client, self.c_client),
        ):
            label = self.resolved_labels.get(key)
            if not label:
                continue
            existing_cb = self.existing_checkboxes.get(key)
            using_existing = bool(existing_cb and existing_cb.isChecked())
            base, client = target_card.value(), client_card.value()
            if using_existing:
                if base:
                    label.setText(f"实际部署到：{base}（直接使用已有目录：不解压、不按压缩包名建子目录）")
                else:
                    label.setText("已有目录模式：请选择已解压好的 SPT 游戏根目录（含 EscapeFromTarkov.exe）")
            elif base and client:
                label.setText(f"实际部署到：{resolve_target_dir(base, client)}（按客户端文件名区分版本）")
            else:
                label.setText("实际部署路径：基础路径 \\ <客户端压缩包文件名>")
        self._update_sidebar_versions()

    def _on_existing_mode_toggled(self, key: str, checked: bool | None = None) -> None:
        checkbox = self.existing_checkboxes.get(key)
        if checkbox is None:
            return
        using_existing = checkbox.isChecked() if checked is None else checked
        if key == "standalone":
            archive_cards = (self.c_standalone, self.s_standalone)
            target, dir_title, normal_title = self.t_standalone, "已有 SPT 游戏目录", "基础部署目录"
        elif key == "host":
            archive_cards = (self.c_host, self.s_host)
            target, dir_title, normal_title = self.t_host, "已有 SPT 游戏目录", "基础部署目录"
        else:
            archive_cards = (self.c_client, self.s_client)
            target, dir_title, normal_title = self.t_client, "已有游戏客户端目录", "基础部署目录"
        for card in archive_cards:
            card.setVisible(not using_existing)
        target.title_label.setText((dir_title if using_existing else normal_title) + "  *")
        if using_existing:
            existing_hint = (
                "选择已经解压好的 SPT 游戏根目录（含 EscapeFromTarkov.exe 与服务端），不会再解压或按压缩包名创建版本子目录"
                if key in ("standalone", "host")
                else "选择已经解压好的游戏客户端根目录（含 EscapeFromTarkov.exe），不会再解压或按压缩包名创建版本子目录"
            )
        else:
            existing_hint = ""
        if target.hint_label is not None:
            target.hint_label.setText(existing_hint if using_existing else target.default_hint)
        target.line.setPlaceholderText(
            r"如 E:\EFT\1.3.5.1.48982（含 EscapeFromTarkov.exe 的版本根目录）"
            if using_existing
            else target.default_placeholder
        )
        self._update_resolved_labels()

    def _update_sidebar_versions(self) -> None:
        idx = self.pages.currentIndex()
        fika_enabled: bool | None = None
        plug = server = None
        if idx == 0:
            fika_enabled = self.opt_fika_standalone.findChild(QCheckBox, "fika_local_standalone").isChecked()
            client, server = self.c_standalone.value(), self.s_standalone.value()
            plug = self.fika_standalone.value() if fika_enabled else None
            fika_server = self.server_standalone.value() if fika_enabled else None
            base = self.t_standalone.value()
        elif idx == 1 and self.fika_subpages.currentIndex() == 0:
            client, server, plug = self.c_host.value(), self.s_host.value(), self.fika_host.value()
            fika_server = self.server_host.value()
            base = self.t_host.value()
            fika_enabled = True
        elif idx == 1:
            client, server, plug = self.c_client.value(), self.s_client.value(), self.fika_client.value()
            fika_server = None
            base = self.t_client.value()
            fika_enabled = True
        elif idx == 2:
            client = server = plug = fika_server = None
            base = self.mod_dir.value()
            fika_enabled = None
        else:
            client = server = plug = fika_server = None
            base = self.reconf_target.value()

        current_key = {0: "standalone", 1: "host" if self.fika_subpages.currentIndex() == 0 else "client"}.get(idx)
        using_existing = bool(
            current_key
            and self.existing_checkboxes.get(current_key)
            and self.existing_checkboxes[current_key].isChecked()
        )
        if using_existing:
            client = server = None
        deployed = resolve_target_dir(base, client) if base and client else (base or None)
        # 已有目录模式不做版本识别，也不在界面线程递归扫描目录；用户手动选的目录直接使用即可。
        # 归档模式在尚未选齐压缩包时同样不扫描基础目录，避免输入路径/勾选选项时卡顿。
        if using_existing or (idx in (0, 1) and not (base and client)):
            deployed_info = VersionInfo()
        else:
            deployed_info = detect_from_deployment(deployed)
        primary_fika = plug or fika_server
        info = merge_versions(
            detect_from_filename(client, kind="client"),
            detect_from_filename(server, kind="server"),
            detect_from_filename(primary_fika, kind="fika"),
            deployed_info,
        )
        # Fika 版本只认当前页显式选择的 Fika 包，避免从客户端/服务端文件名或旧部署目录误抓
        if fika_enabled is None:
            info.fika = deployed_info.fika
        elif fika_enabled is False:
            info.fika = ""
        else:
            info.fika = ""
            for candidate in (plug, fika_server):
                if candidate:
                    found = inspect_fika_archive(candidate).version
                    if found:
                        info.fika = found
                        break
        self.sidebar.set_version_info(info, fika_enabled=fika_enabled)
        self._update_fika_hints(plug, fika_server)

    def _update_fika_hints(self, plug=None, server=None) -> None:
        if plug and server:
            ok, detail = check_pair_compatibility(plug, server)
            text = ("✓ " if ok else "⚠ ") + detail
            obj = "badgeOk" if ok else "badgeWarn"
        elif plug:
            info = inspect_fika_archive(plug)
            ver = f" · 版本 {info.version}" if info.version else ""
            obj = "badgeOk" if info.kind in ("plug", "combined") else "badgeWarn"
            if info.kind in ("plug", "combined"):
                text = f"✓ 已识别 {info.label}{ver}"
            else:
                text = f"⚠ 此字段应选 Fika Plugin 包，当前识别为 {info.label}{ver}"
        else:
            text = ""
            obj = "hint"
        for label in self._fika_pair_labels:
            label.setText(text)
            label.setObjectName(obj)
            label.style().unpolish(label)
            label.style().polish(label)
        for label in self._fika_role_labels:
            label.setText(text)
            label.setObjectName(obj)
            label.style().unpolish(label)
            label.style().polish(label)

    def _dl_button(self, key: str, *components: str):
        """为 Fika 字段生成「下载」按钮回调。"""
        def callback() -> None:
            self._start_download(key, components)
        return callback

    def _game_fetch_button(self, key: str, kind: str):
        """为游戏/SPT 压缩包字段生成「获取」按钮回调。"""
        def callback() -> None:
            self._on_fetch_game(key, kind)
        return callback

    def _on_fetch_game(self, key: str, kind: str) -> None:
        if kind == "client":
            self._show_official_client_dialog()
            return
        if self._game_download_busy():
            QMessageBox.information(self, "正在下载", "已有一个官方清单查询或下载任务，请稍候。")
            return
        self._start_spt_manifest(key)

    def _game_download_busy(self) -> bool:
        return any(
            w is not None and w.isRunning()
            for w in (self.game_download_worker, self.spt_manifest_worker, self.installer_worker)
        )

    def _start_spt_manifest(self, key: str, *, force_refresh: bool = False) -> None:
        self.progress_label.setText("正在读取 SP-Tushonka 官方 SPT 发布清单 release.json…")
        self.log_console.append("读取官方 SPT Installer 的 release.json（patcher.sp-tushonka.com 等官方主机）…", "info")
        self.spt_manifest_worker = SptManifestWorker(force_refresh=force_refresh, parent=self)
        self.spt_manifest_worker.finished_manifest.connect(
            lambda releases, source, err, k=key: self._on_spt_manifest_ready(k, releases, source, err)
        )
        self.spt_manifest_worker.start()

    def _on_spt_manifest_ready(self, key: str, releases: list, source: str, err: str) -> None:
        self.spt_manifest_worker = None
        if err or not releases:
            msg = err or "官方 SPT 发布清单为空"
            self.progress_label.setText("官方 SPT 清单读取失败")
            self.log_console.append(msg, "error")
            QMessageBox.warning(self, "读取失败", msg)
            return
        client_arch, server_arch = self._current_game_archives()
        _, build, spt = detect_game_identity(client_arch, server_arch)
        dialog = SptReleaseDialog(releases, build, spt, source, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            self.progress_label.setText("已取消下载")
            return
        if dialog.refresh_requested:
            self._start_spt_manifest(key, force_refresh=True)
            return
        release, mirror = dialog.selected_release_mirror()
        if release is None or mirror is None:
            return
        self._start_spt_download(key, release, mirror)

    def _start_spt_download(self, key: str, release: SptRelease, mirror: OfficialMirror) -> None:
        self.game_download_worker = SptDownloadWorker(release, mirror, self.download_dir, self)
        self.game_download_worker.status.connect(lambda p, s: self.progress_label.setText(f"{release.label} · {s}"))
        self.game_download_worker.finished_download.connect(
            lambda path, err, k=key: self._on_game_download_finished(k, path, err)
        )
        self.log_console.append(
            f"开始下载官方 SPT 发布包：{release.label} ← [{mirror.name}] {mirror.url}"
            f"（保存到 {self.download_dir}，校验 {mirror.algorithm or '文件头'}）",
            "info",
        )
        self.game_download_worker.start()

    def _show_official_client_dialog(self) -> None:
        client_arch, server_arch = self._current_game_archives()
        _, build, _ = detect_game_identity(client_arch, server_arch)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle("EFT 游戏客户端 · 官方获取方式")
        box.setText(
            "SP-Tushonka 官方不发布独立的 EFT 客户端 zip 直链：官方 SPT Installer 会复制你本机已安装的正版客户端，"
            "再应用官方补丁降到该版本所需的客户端。BSG 的旧客户端 CDN 链接会随线上版本更新而失效。\n\n"
            "本工具只用官方渠道，不接网盘分流：\n"
            "• 正版客户端：Battlestate Games 官网（登录账号后由官方启动器下载/更新）\n"
            "• SP-Tushonka 官方 SPT Installer：自动完成客户端复制与官方降级补丁，再安装 SPT\n\n"
            f"当前识别 EFT build：{build or '未识别'}。\n"
            "如果你已有客户端压缩包，点「浏览…」选择它即可；若使用官方 SPT Installer 完成客户端准备，则本工具只需再选 SPT 服务端压缩包。"
        )
        bsg_btn = box.addButton("打开 BSG 官方下载页", QMessageBox.ButtonRole.AcceptRole)
        installer_btn = box.addButton("下载官方 SPT 安装器", QMessageBox.ButtonRole.ActionRole)
        box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked is bsg_btn:
            QDesktopServices.openUrl(QUrl(EFT_OFFICIAL_PAGE))
            self.log_console.append(f"已打开 BSG 官方下载页：{EFT_OFFICIAL_PAGE}", "info")
        elif clicked is installer_btn:
            self._start_installer_download()

    def _start_installer_download(self) -> None:
        if self._game_download_busy():
            QMessageBox.information(self, "正在下载", "已有一个官方清单查询或下载任务，请稍候。")
            return
        self.installer_worker = InstallerDownloadWorker(self.download_dir, self)
        self.installer_worker.status.connect(lambda p, s: self.progress_label.setText(s))
        self.installer_worker.finished_download.connect(self._on_installer_download_finished)
        self.log_console.append(f"开始下载 SP-Tushonka 官方 SPT Installer：{SPT_INSTALLER_URL}", "info")
        self.installer_worker.start()

    def _on_installer_download_finished(self, path, err: str) -> None:
        self.installer_worker = None
        if err:
            self.log_console.append(f"官方 SPT Installer 下载失败：{err}", "error")
            QMessageBox.warning(self, "下载失败", err)
            return
        self.log_console.append(
            f"已下载官方 SPT Installer：{path}（来自 sp-mod.com/installer → {SPT_INSTALLER_URL}）", "ok"
        )
        QMessageBox.information(
            self,
            "官方 SPT 安装器已下载",
            f"已保存到：\n{path}\n\n"
            "运行它后选择与你客户端匹配的 SPT 版本，它会复制本机正版客户端并应用官方补丁，再安装 SPT 服务端。\n"
            f"官网说明：{SPT_INSTALLER_PAGE}",
        )

    def _on_game_download_finished(self, key: str, path, err: str) -> None:
        self.game_download_worker = None
        if err:
            self.log_console.append(f"下载失败：{err}", "error")
            QMessageBox.warning(self, "下载失败", err)
            return
        getattr(self, key).set_value(path)
        self.log_console.append(f"已下载并通过官方清单哈希校验，回填 SPT 服务端字段：{path}", "ok")
        self._update_sidebar_versions()

    def _make_page(self, title: str, desc: str) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(4, 2, 10, 6)
        layout.setSpacing(12)
        h = QHBoxLayout()
        h.setSpacing(10)
        t = QLabel(title)
        t.setObjectName("pageTitle")
        h.addWidget(t)
        layout.addLayout(h)
        d = QLabel(desc)
        d.setObjectName("pageDesc")
        d.setWordWrap(True)
        layout.addWidget(d)
        return page, layout

    def _make_subpage(self) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 2, 0, 6)
        layout.setSpacing(12)
        return page, layout

    def _link(self, text: str, url: str) -> QLabel:
        label = QLabel(f'<a href="{url}" style="text-decoration:none;color:#60a5fa">{text}</a>')
        label.setObjectName("link")
        label.setOpenExternalLinks(True)
        label.setCursor(Qt.CursorShape.PointingHandCursor)
        return label

    def _section(self, parent_layout: QVBoxLayout, title: str) -> None:
        label = QLabel(title)
        label.setObjectName("sectionTitle")
        parent_layout.addSpacing(2)
        parent_layout.addWidget(label)

    def _options_card(self, checks: list[tuple[str, str, bool]]) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        layout = QGridLayout(card)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setHorizontalSpacing(22)
        layout.setVerticalSpacing(10)
        for idx, (key, text, default) in enumerate(checks):
            cb = QCheckBox(text)
            cb.setChecked(default)
            cb.setObjectName(key)
            layout.addWidget(cb, idx // 2, idx % 2)
        return card

    def _build_pages(self) -> None:
        ARCHIVE_FILTER = "压缩包 (*.zip *.7z *.rar);;所有文件 (*.*)"
        FIKA_FILTER = "Fika 模组包或安装器 (*.zip *.7z *.rar *.exe);;所有文件 (*.*)"
        self.existing_checkboxes: dict[str, QCheckBox] = {}

        # ---------- 单机 / 本地 Fika ----------
        p, lay = self._make_page("单机离线版部署", "纯单机只需客户端与服务端压缩包；如需本地联机或本地 Headless，可在下方启用「单机版 Fika 配置」。")
        self.source_standalone = self._options_card([
            ("existing_standalone", "使用已经解压好的 SPT 游戏目录（直接安装/更新 Fika 与 Headless，不再解压压缩包）", False),
        ])
        lay.addWidget(self.source_standalone)
        self._section(lay, "归档文件")
        self.c_standalone = FieldCard(
            "游戏客户端压缩包",
            "如 1.3.5.1.48982.zip，解压后应包含 EscapeFromTarkov.exe",
            file_filter=ARCHIVE_FILTER,
            extra_button=("获取", self._game_fetch_button("c_standalone", "client")),
        )
        self.s_standalone = FieldCard(
            "SPT 服务端压缩包",
            "如 SPT-BLEEDINGEDGEMODS-5.0.0-48982-*.zip，解压后应包含 SPT_Runtime\\SPT.Server.exe",
            file_filter=ARCHIVE_FILTER,
            extra_button=("获取", self._game_fetch_button("s_standalone", "server")),
        )
        self.t_standalone = FieldCard(
            "基础部署目录",
            "选择基础目录（如 E:\\EFT），会自动在其下按客户端压缩包名创建版本子目录",
            kind="dir",
            placeholder="选择或输入基础目录，如 E:\\EFT",
        )
        lay.addWidget(self.c_standalone)
        lay.addWidget(self.s_standalone)
        self._add_target_card(lay, "standalone", self.t_standalone)
        self._section(lay, "选项")
        self.opt_standalone = self._options_card([
            ("overwrite_standalone", "覆盖已存在文件（自动备份配置）", True),
            ("start_server_standalone", "部署完成后启动 SPT.Server.exe", False),
        ])
        lay.addWidget(self.opt_standalone)
        lay.addWidget(self._info_card(
            "单机启动顺序",
            "① 运行 SPT_Runtime\\SPT.Server.exe → ② 等待 Server has started → ③ 运行 SPT.Launcher.exe。\n"
            "需安装 .NET 10.0.X + ASP.NET 10.0.X，物理内存 ≥ 32GB，不要开加速器全局模式。",
            ARTICLE_INSTALL_URL,
            "查看 48982 安装帖",
        ))
        self._section(lay, "单机版 Fika 配置（可选 · 后端保持 127.0.0.1，与局域网版不同）")
        self.opt_fika_standalone = self._options_card([
            ("fika_local_standalone", "启用单机版 Fika 配置", False),
            ("local_headless_standalone", "准备本地 Headless（官方支持有限，建议 64GB 内存）", False),
        ])
        self.fika_standalone = FieldCard(
            "Fika Plugin · 客户端插件 zip（单机版）",
            "含 BepInEx\\plugins\\...\\Fika.Core.dll → 合并到游戏根 BepInEx",
            file_filter=FIKA_FILTER,
            required=False,
            extra_button=("下载", self._dl_button("fika_standalone", "plugin")),
        )
        self.server_standalone = FieldCard(
            "Fika Server · 服务端 Mod zip（单机版）",
            "官方 Fika-Server zip（3.x 为 SPT_Runtime\\user\\mods\\fika-server\\FikaServer.dll 等 DLL，旧版可为 package.json）→ 合并到服务端；必须与 Plugin 版本对应",
            file_filter=FIKA_FILTER,
            required=False,
            extra_button=("下载", self._dl_button("server_standalone", "server")),
        )
        self.headless_standalone = FieldCard(
            "Fika Headless · 无头插件 zip（勾选本地 Headless 时必装）",
            "官方 Fika.Headless 是客户端 BepInEx 插件（README: Requires Fika-Plugin），含 Fika.Headless.dll → 只安装到独立无头客户端目录（不是服务端 Mod，不进日常客户端）",
            file_filter=FIKA_FILTER,
            required=False,
            extra_button=("下载", self._dl_button("headless_standalone", "headless")),
        )
        self.manager_standalone = FieldCard(
            "Fika Headless Manager · 无头启动器 zip（勾选本地 Headless 时必装）",
            "含 FikaHeadlessManager.exe → 放到无头客户端根目录，用于启动自动托管战局的无头客户端",
            file_filter=FIKA_FILTER,
            required=False,
            extra_button=("下载", self._dl_button("manager_standalone", "manager")),
        )
        self.headless_dir_standalone = FieldCard(
            "已有独立无头客户端目录（可选）",
            "选择另一个已经解压好的 SPT 客户端根目录（含 EscapeFromTarkov.exe，推荐只装 Fika）；留空会自动创建 <游戏目录>-Headless 副本，"
            "并安装 Fika.Core + Fika.Headless + FikaHeadlessManager.exe。不能与主游戏目录相同或互相包含。",
            kind="dir",
            required=False,
            placeholder="留空：自动创建 ...-Headless",
        )
        self.pair_standalone = QLabel("选择 Plugin 与 Server 后自动校验版本对应")
        self.pair_standalone.setObjectName("hint")
        self._fika_pair_labels.append(self.pair_standalone)
        lay.addWidget(self.opt_fika_standalone)
        lay.addWidget(self.fika_standalone)
        lay.addWidget(self.server_standalone)
        lay.addWidget(self.headless_standalone)
        lay.addWidget(self.manager_standalone)
        lay.addWidget(self.headless_dir_standalone)
        lay.addWidget(self.pair_standalone)
        lay.addStretch(1)
        self.pages.addWidget(p)

        # ---------- Fika 部署（服务端 / 客户端分段切换） ----------
        p, lay = self._make_page(
            "Fika 部署",
            "同一个 Fika 配置入口：先选择「服务端部署」或「客户端部署」，两类配置互不混淆。",
        )
        seg_card = QFrame()
        seg_card.setObjectName("card")
        seg_row = QHBoxLayout(seg_card)
        seg_row.setContentsMargins(12, 10, 12, 10)
        seg_row.setSpacing(10)
        self.fika_role_group = QButtonGroup(self)
        self.fika_role_group.setExclusive(True)
        self.role_host_btn = QPushButton("服务端部署 · PC A（含 Headless）")
        self.role_client_btn = QPushButton("客户端部署 · PC B")
        self.role_host_btn.setToolTip(TOOLTIP_FIKA_HOST)
        self.role_client_btn.setToolTip(TOOLTIP_FIKA_CLIENT)
        for btn in (self.role_host_btn, self.role_client_btn):
            btn.setObjectName("segBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.fika_role_group.addButton(btn)
            seg_row.addWidget(btn)
        seg_row.addStretch(1)
        self.role_host_btn.setChecked(True)
        lay.addWidget(seg_card)

        self.fika_subpages = QStackedWidget()
        lay.addWidget(self.fika_subpages, 1)

        # ---- 子页 1：Fika 服务端 + Headless ----
        p_host, lay = self._make_subpage()
        self.source_host = self._options_card([
            ("existing_host", "使用已经解压好的 SPT 游戏目录（含客户端与服务端；直接部署 Fika / Headless，不再解压）", False),
        ])
        lay.addWidget(self.source_host)
        self._section(lay, "归档文件与目录")
        self.c_host = FieldCard("游戏客户端压缩包", file_filter=ARCHIVE_FILTER, extra_button=("获取", self._game_fetch_button("c_host", "client")))
        self.s_host = FieldCard("SPT 服务端压缩包", file_filter=ARCHIVE_FILTER, extra_button=("获取", self._game_fetch_button("s_host", "server")))
        self.t_host = FieldCard("基础部署目录", "纯英文路径，建议 SSD，预留 ≥ 120GB；实际部署到其下的版本子目录", kind="dir", placeholder="如 E:\\EFT-Headless")
        lay.addWidget(self.c_host)
        lay.addWidget(self.s_host)
        self._add_target_card(lay, "host", self.t_host)

        self._section(lay, "局域网版 · 服务端 + Headless 配置")
        ip_card = QFrame()
        ip_card.setObjectName("card")
        ip_row = QHBoxLayout(ip_card)
        ip_row.setContentsMargins(16, 12, 16, 12)
        ip_row.setSpacing(12)
        ip_label = QLabel("本机局域网 IP")
        ip_label.setObjectName("fieldLabel")
        ip_label.setToolTip(TOOLTIP_RECONF_HOST)
        self.ip_host = QComboBox()
        self.ip_host.setEditable(True)
        self.ip_host.setMinimumWidth(180)
        port_label = QLabel("端口")
        port_label.setObjectName("fieldLabel")
        self.port_host = QSpinBox()
        self.port_host.setRange(1, 65535)
        self.port_host.setValue(DEFAULT_PORT)
        self.ip_hint = QLabel("自动检测；建议路由器绑定静态 IP")
        self.ip_hint.setObjectName("hint")
        self.ip_hint.setWordWrap(True)
        self.ip_hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        ip_row.addWidget(ip_label)
        ip_row.addWidget(self.ip_host)
        ip_row.addWidget(port_label)
        ip_row.addWidget(self.port_host)
        ip_row.addWidget(self.ip_hint, 1)
        lay.addWidget(ip_card)

        self._section(lay, "Fika 三分包（PC A：Plugin + Server 必装；Headless 按需）")
        self.fika_host = FieldCard(
            "① Fika Plugin · 客户端插件 zip（联机必需）",
            "Fika-Plugin 的 zip（含 BepInEx\\plugins\\...\\Fika.Core.dll）→ 合并到游戏根 BepInEx",
            file_filter=FIKA_FILTER,
            required=False,
            extra_button=("下载", self._dl_button("fika_host", "plugin")),
        )
        self.server_host = FieldCard(
            "② Fika Server · 服务端 Mod zip（联机必需）",
            "官方 Fika-Server zip（3.x 为 SPT_Runtime\\user\\mods\\fika-server\\FikaServer.dll 等 DLL + assets，旧版可为 package.json）→ 合并到服务端",
            file_filter=FIKA_FILTER,
            required=False,
            extra_button=("下载", self._dl_button("server_host", "server")),
        )
        self.headless_host = FieldCard(
            "③ Fika Headless · 无头插件 zip（部署 Headless 时必装）",
            "官方 Fika.Headless 是客户端 BepInEx 插件（README: Requires Fika-Plugin），含 Fika.Headless.dll → 默认直接安装到服务端主机的 SPT+Fika 游戏目录作为无头客户端（官方 Remote Headless 方式，不创建副本）",
            file_filter=FIKA_FILTER,
            required=False,
            extra_button=("下载", self._dl_button("headless_host", "headless")),
        )
        self.manager_host = FieldCard(
            "④ Fika Headless Manager · 无头启动器 zip（使用无头端时必需）",
            "含 FikaHeadlessManager.exe → 放到无头客户端根目录（默认就是上面所选的 SPT 游戏目录）；与 Fika-Headless 插件是两个独立官方包",
            file_filter=FIKA_FILTER,
            required=False,
            extra_button=("下载", self._dl_button("manager_host", "manager")),
        )
        self.pair_host = QLabel("Plugin 与 Server 必须为同一 Fika 版本；选择后自动校验")
        self.pair_host.setObjectName("hint")
        self._fika_pair_labels.append(self.pair_host)
        dl_all_row = QHBoxLayout()
        dl_all_row.setSpacing(10)
        self.download_all_btn = QPushButton("一键下载官方匹配组件")
        self.download_all_btn.setObjectName("secondary")
        self.download_all_btn.setToolTip("按当前客户端版本自动下载并校验官方 Fika Plugin / Server / Headless / Headless Manager")
        dl_all_row.addWidget(self.download_all_btn)
        dl_all_row.addStretch(1)
        lay.addLayout(dl_all_row)
        lay.addWidget(self.fika_host)
        lay.addWidget(self.server_host)
        lay.addWidget(self.headless_host)
        lay.addWidget(self.manager_host)
        lay.addWidget(self.pair_host)
        self.opt_host = self._options_card([
            ("headless_host", "部署 Headless 无头端（直接装入服务端主机的 SPT 游戏目录，不创建副本）", True),
            ("bootstrap_server_host", "本机目录自动首启服务端生成配置（网络共享时暂停并提示手动生成）", True),
            ("firewall_host", "本机自动放行防火墙 TCP 6969（网络共享时提示手动设置）", True),
        ])
        lay.addWidget(self.opt_host)
        self.headless_dir_host = FieldCard(
            "无头端改用独立客户端目录（可选，通常留空）",
            "留空：直接使用上面所选的 SPT 游戏目录作为无头客户端（官方 Remote Headless 方式，不创建副本）。"
            "仅当你想让无头端使用另一个已经解压好的 SPT+Fika 客户端根目录时才填写；该目录必须含 EscapeFromTarkov.exe，不能与主目录互相包含。",
            kind="dir",
            required=False,
            placeholder="留空：直接使用服务端主机的 SPT 游戏目录",
        )
        lay.addWidget(self.headless_dir_host)
        alias_row = QHBoxLayout()
        alias_label = QLabel("无头主机显示名")
        alias_label.setObjectName("fieldLabel")
        self.alias_host = QLineEdit("Headless-1")
        self.alias_host.setMaximumWidth(180)
        alias_hint = QLabel("写入 fika.jsonc 的 headless.profiles.aliases")
        alias_hint.setObjectName("hint")
        alias_hint.setWordWrap(True)
        alias_hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        alias_row.addWidget(alias_label)
        alias_row.addWidget(self.alias_host)
        alias_row.addWidget(alias_hint, 1)
        lay.addLayout(alias_row)
        lay.addWidget(self._info_card(
            "服务端启动顺序（推荐远程 Headless）",
            "官方 Remote Headless 方式（PC A 专用服务端主机）：Fika.Headless 是客户端 BepInEx 插件（依赖 Fika-Plugin），直接装进服务端主机的 SPT+Fika 游戏目录，"
            "这个目录本身就是无头客户端，不会再创建 ...-Headless 副本。需要同时具备 Fika.Core.dll、已启用的 Fika.Headless.dll 和 FikaHeadlessManager.exe。\n"
            "服务端主机不要再启动这个目录里的 SPT.Launcher 当日常游戏客户端；日常游玩请在另一台 PC（PC B）用独立客户端进入。"
            "只有单机同一台电脑既玩游戏又跑本地 Headless 时，才需要独立无头客户端目录（在单机页才会自动创建 ...-Headless 副本）。\n"
            "已自动完成：http.json / fika.jsonc（forceIp、amount、generate、别名）/ "
            "无头客户端启用 Fika.Headless.dll / Start_Fika_Server.bat。\n"
            "SPT 数据库文件 database\\server.json 保持官方原件（127.0.0.1）不变，SPT 5.x 会校验其哈希，不能改写。\n"
            "若部署目录在本机且已开启「自动首启服务端」：部署阶段会自动运行一次 SPT.Server.exe 生成 HeadlessConfig.json，"
            "工具会把它复制到游戏根目录（与 FikaHeadlessManager.exe 同目录）、写入局域网 IP 并关闭服务端，同时放行本机防火墙 TCP 6969。\n"
            "若部署目录是网络共享/另一台电脑（如 \\\\192.168.0.106\\...）：本工具不会远程启动对方电脑上的任何程序；"
            "后端 IP 会自动采用共享路径主机（服务端自己的 IP，如 192.168.0.106），不会误用本机的 IP，"
            "已生成的 HeadlessConfig.json 中错误的 BackendUrl 也会自动修正；"
            "部署会暂停并提示你到服务端电脑手动运行一次 SPT.Server.exe。点击「已生成，继续检测」后程序会检查 "
            "HeadlessConfig.json（通常在 assets\\scripts\\<档案UID> 下），并复制到游戏根目录；"
            "未生成会继续暂停并再次提示，检测到后才写入 IP/别名并生成报告。\n"
            "新版官方流程不需要 Start_headless_*.ps1；若旧版目录里存在该脚本，工具仍会兼容更新其 BackendUrl。\n"
            "网络共享/另一台电脑模式下，防火墙以及 Start_Fika_Server.bat 的执行也请在服务端电脑手动操作。\n"
            "之后只需：① 在服务端电脑双击 Start_Fika_Server.bat（脚本会先关旧进程、启动 SPT.Server.exe、等待 15 秒、再启动 FikaHeadlessManager.exe，不要关闭控制台窗口）"
            " → ② 游戏机 SPT.Launcher → ③ Host Raid 勾选 Use Headless Host。",
            WIKI_REMOTE_HEADLESS_URL,
            "Fika 官方远程无头教程",
        ))
        lay.addStretch(1)
        self.fika_subpages.addWidget(p_host)

        # ---- 子页 2：Fika 客户端 ----
        p_client, lay = self._make_subpage()
        self.source_client = self._options_card([
            ("existing_client", "使用已经解压好的游戏客户端目录（直接部署 Fika 客户端插件，不再解压）", False),
        ])
        lay.addWidget(self.source_client)
        self._section(lay, "归档文件与目录")
        self.c_client = FieldCard("游戏客户端压缩包", file_filter=ARCHIVE_FILTER, extra_button=("获取", self._game_fetch_button("c_client", "client")))
        self.s_client = FieldCard(
            "SPT 服务端压缩包（可选）",
            "仅用于提取 SPT.Launcher.exe；若已有启动器可不选",
            file_filter=ARCHIVE_FILTER,
            required=False,
            extra_button=("获取", self._game_fetch_button("s_client", "server")),
        )
        self.t_client = FieldCard("基础部署目录", "纯英文路径；实际部署到其下的版本子目录", kind="dir", placeholder="如 E:\\EFT")
        lay.addWidget(self.c_client)
        lay.addWidget(self.s_client)
        self._add_target_card(lay, "client", self.t_client)

        self._section(lay, "局域网版 · 客户端配置（不启用 Headless）")
        remote_card = QFrame()
        remote_card.setObjectName("card")
        r_row = QHBoxLayout(remote_card)
        r_row.setContentsMargins(16, 12, 16, 12)
        r_row.setSpacing(12)
        r_ip_label = QLabel("服务器局域网 IP")
        r_ip_label.setObjectName("fieldLabel")
        r_ip_label.setToolTip(TOOLTIP_RECONF_CLIENT)
        self.ip_client = QLineEdit()
        self.ip_client.setPlaceholderText("例如 192.168.1.45")
        self.ip_client.setMinimumWidth(180)
        r_port_label = QLabel("端口")
        r_port_label.setObjectName("fieldLabel")
        self.port_client = QSpinBox()
        self.port_client.setRange(1, 65535)
        self.port_client.setValue(DEFAULT_PORT)
        r_hint = QLabel("与 PC A 在同一路由器下，且与主机 Fika.Core.dll 版本一致")
        r_hint.setObjectName("hint")
        r_hint.setWordWrap(True)
        r_hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        r_row.addWidget(r_ip_label)
        r_row.addWidget(self.ip_client)
        r_row.addWidget(r_port_label)
        r_row.addWidget(self.port_client)
        r_row.addWidget(r_hint, 1)
        lay.addWidget(remote_card)

        self._section(lay, "Fika 客户端组件（联机必需 · 与 PC A 同版本）")
        self.fika_client = FieldCard(
            "Fika Plugin · 客户端插件 zip（联机必需）",
            "PC B 只需装 Fika-Plugin 的 zip（含 BepInEx\\plugins\\...\\Fika.Core.dll）；无需 Server 与 Headless 包",
            file_filter=FIKA_FILTER,
            required=False,
            extra_button=("下载", self._dl_button("fika_client", "plugin")),
        )
        self.plug_client_info = QLabel("选择 Plugin 后自动识别版本；必须与 PC A 的 Fika 版本一致")
        self.plug_client_info.setObjectName("hint")
        self._fika_role_labels.append(self.plug_client_info)
        lay.addWidget(self.fika_client)
        lay.addWidget(self.plug_client_info)
        lay.addWidget(self._info_card(
            "客户端验证",
            "若启动器设置页 URL 仍显示 127.0.0.1，请手动改为服务器 IP。进入主菜单后，左下角应显示 FIKA 版本与 Online players 组件。",
            ARTICLE_SPLIT_URL,
            "查看分离部署说明",
        ))
        lay.addStretch(1)
        self.fika_subpages.addWidget(p_client)
        self.pages.addWidget(p)

        # ---------- Mod 清单 ----------
        self._build_mod_page()

        # ---------- 环境检测与工具 ----------
        p, lay = self._make_page(
            "环境检测与工具",
            "缺失的运行库可直接打开官方下载页；下方 IP 工具用于已部署目录重配 IP，无需重新解压。",
        )
        self._section(lay, "运行环境（缺失项可一键打开官方下载）")
        env_card = QFrame()
        env_card.setObjectName("card")
        env_layout = QVBoxLayout(env_card)
        env_layout.setContentsMargins(16, 12, 16, 12)
        env_layout.setSpacing(10)
        self.env_labels: dict[str, QLabel] = {}
        self.env_download_btns: dict[str, QPushButton] = {}
        for key, title, url, btn_text in (
            ("7z", "7-Zip 解压工具", SEVENZIP_DOWNLOAD_URL, "下载"),
            ("dotnet_core", ".NET 10 运行库", DOTNET_10_DOWNLOAD_URL, "下载"),
            ("dotnet_asp", "ASP.NET Core 10 运行库", DOTNET_10_DOWNLOAD_URL, "下载"),
        ):
            row = QHBoxLayout()
            row.setSpacing(12)
            name_lbl = QLabel(title)
            name_lbl.setObjectName("fieldLabel")
            name_lbl.setMinimumWidth(185)
            status_lbl = QLabel("检测中…")
            status_lbl.setObjectName("statusLabel")
            status_lbl.setWordWrap(True)
            btn = QPushButton(btn_text)
            btn.setObjectName("secondary")
            btn.setFixedWidth(90)
            btn.setToolTip(f"打开官方下载页：{title}")
            btn.setVisible(False)
            btn.clicked.connect(lambda _checked=False, u=url: QDesktopServices.openUrl(QUrl(u)))
            row.addWidget(name_lbl, 1)
            row.addWidget(status_lbl, 4)
            row.addWidget(btn)
            env_layout.addLayout(row)
            self.env_labels[key] = status_lbl
            self.env_download_btns[key] = btn
        self.recheck_btn = QPushButton("重新检测")
        self.recheck_btn.setObjectName("ghost")
        self.recheck_btn.clicked.connect(self._refresh_environment)
        env_layout.addWidget(self.recheck_btn, alignment=Qt.AlignmentFlag.AlignRight)
        lay.addWidget(env_card)

        self._section(lay, "下载保存目录")
        self.download_dir_card = FieldCard(
            "所有「下载 / 获取」的 zip 保存位置",
            "Fika 官方组件与配置了直链的游戏/SPT 压缩包都会下载到这里；也可在下载弹窗中临时更改",
            kind="dir",
            placeholder=str(self.download_dir),
        )
        lay.addWidget(self.download_dir_card)

        self._section(lay, "本机 IP 与 IP 重配（已部署目录专用）")
        guide = QLabel("PC A（服务端/无头）填本机 IP；PC B（客户端）填 PC A 的局域网 IP。建议路由器绑定静态 IP。")
        guide.setObjectName("hint")
        guide.setWordWrap(True)
        lay.addWidget(guide)

        ip_chips_card = QFrame()
        ip_chips_card.setObjectName("card")
        chips_row = QHBoxLayout(ip_chips_card)
        chips_row.setContentsMargins(16, 10, 16, 10)
        chips_row.setSpacing(8)
        chips_label = QLabel("检测到的本机 IPv4：")
        chips_label.setObjectName("fieldLabel")
        chips_row.addWidget(chips_label)
        self.ip_chips_layout = QHBoxLayout()
        self.ip_chips_layout.setSpacing(8)
        chips_row.addLayout(self.ip_chips_layout, 1)
        lay.addWidget(ip_chips_card)

        fix_card = QFrame()
        fix_card.setObjectName("card")
        fix_layout = QVBoxLayout(fix_card)
        fix_layout.setContentsMargins(16, 12, 16, 12)
        fix_layout.setSpacing(10)
        self.reconf_target = FieldCard("已部署的游戏目录", "选具体版本目录，如 E:\\EFT\\1.3.5.1.48982", kind="dir", placeholder="如 E:\\EFT\\1.3.5.1.48982")
        role_row = QHBoxLayout()
        role_row.setSpacing(10)
        self.reconf_role_group = QButtonGroup(self)
        self.reconf_role_group.setExclusive(True)
        self.reconf_host_btn = QPushButton("我是服务端 PC A（填本机 IP）")
        self.reconf_client_btn = QPushButton("我是客户端 PC B（填 PC A 的 IP）")
        self.reconf_host_btn.setToolTip(TOOLTIP_RECONF_HOST)
        self.reconf_client_btn.setToolTip(TOOLTIP_RECONF_CLIENT)
        for rb in (self.reconf_host_btn, self.reconf_client_btn):
            rb.setObjectName("segBtn")
            rb.setCheckable(True)
            rb.setCursor(Qt.CursorShape.PointingHandCursor)
            self.reconf_role_group.addButton(rb)
            role_row.addWidget(rb)
        self.reconf_host_btn.setChecked(True)
        role_row.addStretch(1)
        fix_layout.addWidget(self.reconf_target)
        fix_layout.addLayout(role_row)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.reconf_ip_label = QLabel("本机 IP")
        self.reconf_ip_label.setObjectName("fieldLabel")
        self.reconf_ip = QLineEdit()
        self.reconf_ip.setPlaceholderText("如 192.168.1.45")
        self.reconf_ip.setMinimumWidth(180)
        self.reconf_port = QSpinBox()
        self.reconf_port.setRange(1, 65535)
        self.reconf_port.setValue(DEFAULT_PORT)
        self.reconf_btn = QPushButton("应用 IP 配置")
        self.reconf_btn.setObjectName("secondary")
        row.addWidget(self.reconf_ip_label)
        row.addWidget(self.reconf_ip, 1)
        row.addWidget(QLabel("端口"))
        row.addWidget(self.reconf_port)
        row.addWidget(self.reconf_btn)
        fix_layout.addLayout(row)
        lay.addWidget(fix_card)

        self._section(lay, "常用入口与资料")
        links_card = QFrame()
        links_card.setObjectName("card")
        links_layout = QVBoxLayout(links_card)
        links_layout.setContentsMargins(16, 12, 16, 12)
        links_layout.setSpacing(7)
        links_layout.addWidget(self._link("SPT 5.0.0-48982 安装帖（ODDBA）", ARTICLE_INSTALL_URL))
        links_layout.addWidget(self._link("SPT-AKI 服务端与客户端分离部署", ARTICLE_SPLIT_URL))
        links_layout.addWidget(self._link("48982 Fika 3.0 共享测试 Fix1.3", ARTICLE_FIKA_48982_URL))
        links_layout.addWidget(self._link("Fika 官方远程无头客户端教程", WIKI_REMOTE_HEADLESS_URL))
        links_layout.addWidget(self._link("Fika 服务端配置说明", WIKI_SERVER_CONFIG_URL))
        links_layout.addWidget(self._link("Fika-Installer 官方下载", FIKA_INSTALLER_RELEASE_URL))
        open_row = QHBoxLayout()
        self.open_target_btn = QPushButton("打开已部署目录")
        self.open_target_btn.setObjectName("secondary")
        open_row.addWidget(self.open_target_btn)
        open_row.addStretch(1)
        links_layout.addLayout(open_row)
        lay.addWidget(links_card)
        lay.addStretch(1)
        self.pages.addWidget(p)
        self.existing_checkboxes = {
            "standalone": self.source_standalone.findChild(QCheckBox, "existing_standalone"),
            "host": self.source_host.findChild(QCheckBox, "existing_host"),
            "client": self.source_client.findChild(QCheckBox, "existing_client"),
        }

    # ---------------- Mod 清单页 ----------------

    def _default_mod_manifest_path(self) -> Path:
        base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)
        if not base:
            base = str(Path.home() / ".spt_deploy_studio")
        return Path(base) / "SPT Deploy Studio" / "mod_list.json"

    def _new_table(self, headers: tuple[str, ...], *, editable: bool = False) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(list(headers))
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(32)
        table.setAlternatingRowColors(True)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        if editable:
            table.setEditTriggers(
                QAbstractItemView.EditTrigger.DoubleClicked
                | QAbstractItemView.EditTrigger.EditKeyPressed
                | QAbstractItemView.EditTrigger.AnyKeyPressed
            )
        else:
            table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setMinimumHeight(110)
        table.setMaximumHeight(160)
        return table

    def _build_mod_page(self) -> None:
        p, lay = self._make_page(
            "Mod 清单",
            "不自动下载 Mod：维护你喜欢的 Mod 清单，在任意已部署版本中检查是否已安装，并导出清单方便换版本时逐项核对。扫描默认忽略离线版自带的 SPTushonka / BepInEx / Fika 组件，只列出你自己安装的第三方 Mod。",
        )

        def make_btn(text: str, tooltip: str = "") -> QPushButton:
            btn = QPushButton(text)
            btn.setObjectName("secondary")
            if tooltip:
                btn.setToolTip(tooltip)
            return btn

        # 1) 扫描已部署目录
        self._section(lay, "1. 扫描当前部署目录中的 Mod")
        self.mod_dir = FieldCard(
            "已部署的游戏目录",
            "选择具体版本目录，例如 E:\\EFT\\1.3.5.1.48982；会扫描 BepInEx\\plugins 与 SPT\\user\\mods",
            kind="dir",
            placeholder="如 E:\\EFT\\1.3.5.1.48982",
        )
        lay.addWidget(self.mod_dir)

        scan_row = QHBoxLayout()
        scan_row.setSpacing(10)
        self.mod_scan_btn = make_btn("扫描已安装 Mod", "扫描该目录下 BepInEx\\plugins 与 SPT\\user\\mods")
        self.mod_scan_summary = QLabel("尚未扫描")
        self.mod_scan_summary.setObjectName("hint")
        self.mod_scan_summary.setWordWrap(True)
        scan_row.addWidget(self.mod_scan_btn)
        scan_row.addWidget(self.mod_scan_summary, 1)
        lay.addLayout(scan_row)

        self.mod_installed_table = self._new_table(("Mod 名称", "类型", "版本", "安装路径"))
        ih = self.mod_installed_table.horizontalHeader()
        ih.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        ih.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        ih.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        ih.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        self.mod_installed_table.setColumnWidth(1, 78)
        self.mod_installed_table.setColumnWidth(2, 100)
        self.mod_installed_table.setColumnWidth(3, 270)
        lay.addWidget(self.mod_installed_table)

        installed_btns = QHBoxLayout()
        installed_btns.setSpacing(8)
        self.mod_export_installed_json_btn = make_btn("导出为 JSON 清单…", "把当前扫描到的 Mod 导出为可再次导入的清单文件")
        self.mod_export_installed_txt_btn = make_btn("导出为 TXT 清单…", "导出人读文本清单，方便换版本时逐项查找")
        self.mod_adopt_btn = make_btn("设为常用清单", "用当前扫描到的已安装 Mod 替换「我的常用 Mod 清单」")
        installed_btns.addWidget(self.mod_export_installed_json_btn)
        installed_btns.addWidget(self.mod_export_installed_txt_btn)
        installed_btns.addWidget(self.mod_adopt_btn)
        installed_btns.addStretch(1)
        lay.addLayout(installed_btns)

        # 2) 常用清单编辑
        self._section(lay, "2. 我的常用 Mod 清单（手动维护 · 不自动下载）")
        manifest_hint = QLabel(f"本机清单文件：{self.mod_manifest_path}（修改后点「保存清单」）")
        manifest_hint.setObjectName("hint")
        manifest_hint.setWordWrap(True)
        manifest_hint.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(manifest_hint)

        manifest_btns1 = QHBoxLayout()
        manifest_btns1.setSpacing(8)
        self.mod_add_row_btn = make_btn("添加一行")
        self.mod_del_row_btn = make_btn("删除选中")
        self.mod_import_btn = make_btn("导入 JSON…", "导入之前导出的 Mod 清单 JSON")
        self.mod_save_btn = make_btn("保存清单")
        for b in (self.mod_add_row_btn, self.mod_del_row_btn, self.mod_import_btn, self.mod_save_btn):
            manifest_btns1.addWidget(b)
        manifest_btns1.addStretch(1)
        lay.addLayout(manifest_btns1)

        self.mod_manifest_table = self._new_table(
            ("Mod 名称", "需要的端", "期望版本（可选）", "备注 / 来源"), editable=True
        )
        mh = self.mod_manifest_table.horizontalHeader()
        mh.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        mh.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        mh.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        mh.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.mod_manifest_table.setColumnWidth(0, 250)
        self.mod_manifest_table.setColumnWidth(1, 105)
        self.mod_manifest_table.setColumnWidth(2, 135)
        lay.addWidget(self.mod_manifest_table)

        manifest_footer = QHBoxLayout()
        manifest_footer.setSpacing(8)
        self.mod_manifest_summary = QLabel("当前清单：0 条")
        self.mod_manifest_summary.setObjectName("hint")
        manifest_footer.addWidget(self.mod_manifest_summary, 1)
        self.mod_export_manifest_json_btn = make_btn("导出 JSON…")
        self.mod_export_manifest_txt_btn = make_btn("导出 TXT…")
        manifest_footer.addWidget(self.mod_export_manifest_json_btn)
        manifest_footer.addWidget(self.mod_export_manifest_txt_btn)
        lay.addLayout(manifest_footer)

        # 3) 检查安装情况
        self._section(lay, "3. 检查当前安装情况")
        check_row = QHBoxLayout()
        check_row.setSpacing(10)
        self.mod_check_btn = QPushButton("检查当前安装")
        self.mod_check_btn.setObjectName("primary")
        self.mod_check_btn.setToolTip("按「我的常用 Mod 清单」核对当前已部署目录")
        self.mod_check_summary = QLabel("尚未检查")
        self.mod_check_summary.setObjectName("hint")
        self.mod_check_summary.setWordWrap(True)
        check_row.addWidget(self.mod_check_btn)
        check_row.addWidget(self.mod_check_summary, 1)
        lay.addLayout(check_row)

        self.mod_check_table = self._new_table(
            ("Mod 名称", "需要的端", "期望版本", "状态", "已安装版本", "说明")
        )
        ch = self.mod_check_table.horizontalHeader()
        ch.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        ch.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        ch.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        ch.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        ch.setSectionResizeMode(4, QHeaderView.ResizeMode.Interactive)
        ch.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.mod_check_table.setColumnWidth(1, 72)
        self.mod_check_table.setColumnWidth(2, 82)
        self.mod_check_table.setColumnWidth(3, 92)
        self.mod_check_table.setColumnWidth(4, 165)
        lay.addWidget(self.mod_check_table)

        rule = QLabel(
            "匹配规则：名称忽略大小写与标点，支持前缀匹配（如 Fika 可匹配 Fika.Core）；"
            "需要端为「双端」时客户端与服务端都要安装。期望版本留空表示不校验版本。"
        )
        rule.setObjectName("hint")
        rule.setWordWrap(True)
        lay.addWidget(rule)
        lay.addStretch(1)
        self.pages.addWidget(p)

    def _info_card(self, title: str, body: str, url: str, link_text: str) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(6)
        h = QHBoxLayout()
        t = QLabel(title)
        t.setObjectName("fieldLabel")
        h.addWidget(t)
        h.addStretch(1)
        h.addWidget(self._link(link_text, url))
        layout.addLayout(h)
        desc = QLabel(body)
        desc.setObjectName("hint")
        desc.setWordWrap(True)
        layout.addWidget(desc)
        return card

    # ---------------- Mod 清单操作 ----------------

    def _populate_installed_table(self) -> None:
        table = self.mod_installed_table
        table.setRowCount(0)
        for mod in self.installed_mods:
            row = table.rowCount()
            table.insertRow(row)
            values = (mod.name, SIDE_LABELS.get(mod.side, mod.side), mod.version or "未知", mod.path or "")
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                if col == 1:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if col == 3:
                    item.setToolTip(value)
                table.setItem(row, col, item)

    def _on_scan_mods(self) -> list[InstalledMod]:
        path = self.mod_dir.value()
        if not path or not path.is_dir():
            QMessageBox.information(
                self, "请选择目录", "请先选择已部署的游戏版本目录（例如 E:\\EFT\\1.3.5.1.48982）。"
            )
            return []
        try:
            mods = scan_installed_mods(path)
            builtin_count = max(
                0, len(scan_installed_mods(path, include_builtin=True)) - len(mods)
            )
        except Exception as exc:  # 防御异常目录
            QMessageBox.warning(self, "扫描失败", f"扫描 Mod 时出错：{exc}")
            return []
        self.installed_mods = mods
        self._populate_installed_table()
        builtin_note = f"（已自动忽略 {builtin_count} 个离线版自带组件）" if builtin_count else ""
        client_count = sum(1 for m in mods if m.side == "client")
        server_count = len(mods) - client_count
        if mods:
            self.mod_scan_summary.setText(
                f"发现 {len(mods)} 个 Mod：客户端 {client_count} 个，服务端 {server_count} 个{builtin_note}"
            )
            self.log_console.append(
                f"扫描完成：{path} → 客户端 {client_count} 个，服务端 {server_count} 个{builtin_note}",
                "ok",
            )
        else:
            self.mod_scan_summary.setText(
                "未发现第三方 Mod" + builtin_note
                + "（离线版自带的 SPTushonka / BepInEx / Fika 组件已自动过滤，不属于你安装的 Mod）"
            )
            self.log_console.append(
                f"未在 {path} 发现第三方 Mod{builtin_note}（内置组件已自动忽略）", "info"
            )
        self._update_sidebar_versions()
        return mods

    def _insert_manifest_row(self, req: ModRequirement | None = None) -> int:
        table = self.mod_manifest_table
        req = req or ModRequirement("")
        row = table.rowCount()
        table.insertRow(row)
        table.setItem(row, 0, QTableWidgetItem(req.name))
        combo = QComboBox()
        for code in SIDE_ORDER:
            combo.addItem(SIDE_LABELS[code], code)
        idx = combo.findData(normalize_side(req.side))
        combo.setCurrentIndex(max(0, idx))
        combo.currentIndexChanged.connect(self._mark_manifest_dirty)
        table.setCellWidget(row, 1, combo)
        table.setItem(row, 2, QTableWidgetItem(req.version))
        table.setItem(row, 3, QTableWidgetItem(req.note))
        return row

    def _populate_manifest_table(self, mods: list[ModRequirement]) -> None:
        table = self.mod_manifest_table
        table.blockSignals(True)
        try:
            table.setRowCount(0)
            for req in mods:
                self._insert_manifest_row(req)
        finally:
            table.blockSignals(False)
        self.mod_manifest_dirty = False
        self._update_manifest_summary()

    def _collect_manifest_from_table(self) -> list[ModRequirement]:
        reqs: list[ModRequirement] = []
        table = self.mod_manifest_table
        for row in range(table.rowCount()):
            name_item = table.item(row, 0)
            name = name_item.text().strip() if name_item else ""
            if not name:
                continue
            combo = table.cellWidget(row, 1)
            side = combo.currentData() if isinstance(combo, QComboBox) else "any"
            ver_item = table.item(row, 2)
            note_item = table.item(row, 3)
            reqs.append(
                ModRequirement(
                    name=name,
                    side=normalize_side(side or "any"),
                    version=ver_item.text().strip() if ver_item else "",
                    note=note_item.text().strip() if note_item else "",
                )
            )
        return reqs

    def _update_manifest_summary(self) -> None:
        if not hasattr(self, "mod_manifest_summary"):
            return
        count = len(self._collect_manifest_from_table())
        suffix = " · 已修改（未保存）" if self.mod_manifest_dirty else ""
        self.mod_manifest_summary.setText(f"当前清单：{count} 条{suffix}")

    def _mark_manifest_dirty(self, *_args) -> None:
        self.mod_manifest_dirty = True
        self._update_manifest_summary()

    def _on_manifest_item_changed(self, _item=None) -> None:
        self.mod_manifest_dirty = True
        self._update_manifest_summary()

    def _load_mod_manifest_into_table(self) -> None:
        self.mod_manifest_dirty = False
        if not self.mod_manifest_path.is_file():
            self._update_manifest_summary()
            return
        try:
            doc = load_mod_list(self.mod_manifest_path)
        except ValueError as exc:
            self._manifest_load_failed = True
            self.log_console.append(f"读取常用 Mod 清单失败：{exc}", "warn")
            self._update_manifest_summary()
            return
        self._manifest_load_failed = False
        self._populate_manifest_table(doc.mods)
        self.log_console.append(f"已加载常用 Mod 清单：{len(doc.mods)} 条", "info")

    def _save_mod_manifest(self, silent: bool = False) -> bool:
        reqs = self._collect_manifest_from_table()
        game_version, spt_version = "", ""
        if self.mod_dir.value() and self.mod_dir.value().is_dir():
            info = detect_from_deployment(self.mod_dir.value())
            game_version, spt_version = info.game, info.spt
        doc = build_document(reqs, game_version=game_version, spt_version=spt_version)
        try:
            save_mod_list(self.mod_manifest_path, doc)
        except OSError as exc:
            self.log_console.append(f"保存 Mod 清单失败：{exc}", "error")
            if not silent:
                QMessageBox.warning(self, "保存失败", f"无法保存清单：{exc}")
            return False
        self.mod_manifest_dirty = False
        self._manifest_load_failed = False
        self._update_manifest_summary()
        if not silent:
            self.log_console.append(f"已保存常用 Mod 清单：{len(reqs)} 条 → {self.mod_manifest_path}", "ok")
            self.mod_manifest_summary.setText(f"当前清单：{len(reqs)} 条 · 已保存 ✓")
        return True

    def _on_save_manifest(self) -> None:
        self._save_mod_manifest(silent=False)

    def _on_add_mod_row(self) -> None:
        row = self._insert_manifest_row()
        self.mod_manifest_table.scrollToBottom()
        item = self.mod_manifest_table.item(row, 0)
        if item:
            self.mod_manifest_table.editItem(item)
        self.mod_manifest_dirty = True
        self._update_manifest_summary()

    def _on_delete_mod_rows(self) -> None:
        selected = {index.row() for index in self.mod_manifest_table.selectionModel().selectedRows()}
        if not selected:
            return
        for row in sorted(selected, reverse=True):
            self.mod_manifest_table.removeRow(row)
        self.mod_manifest_dirty = True
        self._update_manifest_summary()

    def _on_import_manifest(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "导入 Mod 清单", "", "JSON 清单 (*.json);;所有文件 (*.*)")
        if not path:
            return
        try:
            doc = load_mod_list(path)
        except ValueError as exc:
            QMessageBox.warning(self, "导入失败", str(exc))
            return
        self._populate_manifest_table(doc.mods)
        self._save_mod_manifest(silent=True)
        self.log_console.append(f"已导入 Mod 清单：{len(doc.mods)} 条 ← {path}", "ok")

    def _on_adopt_installed(self) -> None:
        if not self.installed_mods:
            self._on_scan_mods()
        if not self.installed_mods:
            return
        reqs = requirements_from_installed(self.installed_mods)
        existing = self._collect_manifest_from_table()
        if existing:
            answer = QMessageBox.question(
                self,
                "替换常用清单",
                f"当前常用清单有 {len(existing)} 条，是否用扫描到的 {len(reqs)} 个已安装 Mod 覆盖？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self._populate_manifest_table(reqs)
        self.mod_manifest_dirty = True
        self._save_mod_manifest(silent=True)
        self.log_console.append(f"已将 {len(reqs)} 个已安装 Mod 设为常用清单", "ok")

    def _export_requirements(self, reqs: list[ModRequirement], *, json_mode: bool, prefix: str) -> None:
        if not reqs:
            QMessageBox.information(self, "没有可导出的内容", "清单为空，请先扫描已安装 Mod 或添加清单条目。")
            return
        game_version, spt_version = "", ""
        if self.mod_dir.value() and self.mod_dir.value().is_dir():
            info = detect_from_deployment(self.mod_dir.value())
            game_version, spt_version = info.game, info.spt
        doc = build_document(reqs, game_version=game_version, spt_version=spt_version)
        docs_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation) or str(
            Path.home()
        )
        safe_version = game_version or "current"
        if json_mode:
            default_path = str(Path(docs_dir) / f"{prefix}_{safe_version}.json")
            path, _ = QFileDialog.getSaveFileName(self, "导出 Mod 清单", default_path, "JSON 清单 (*.json)")
            if not path:
                return
            if not path.lower().endswith(".json"):
                path += ".json"
            try:
                save_mod_list(path, doc)
            except OSError as exc:
                QMessageBox.warning(self, "导出失败", f"无法写入：{exc}")
                return
        else:
            default_path = str(Path(docs_dir) / f"{prefix}_{safe_version}.txt")
            path, _ = QFileDialog.getSaveFileName(
                self, "导出 Mod 清单", default_path, "文本清单 (*.txt *.md)"
            )
            if not path:
                return
            if not path.lower().endswith((".txt", ".md")):
                path += ".txt"
            try:
                Path(path).write_text(format_mod_list_text(doc), encoding="utf-8")
            except OSError as exc:
                QMessageBox.warning(self, "导出失败", f"无法写入：{exc}")
                return
        self.log_console.append(f"已导出 Mod 清单（{len(reqs)} 条）→ {path}", "ok")
        QMessageBox.information(self, "导出成功", f"已导出 {len(reqs)} 条 Mod 到：\n{path}")

    def _on_export_installed(self, json_mode: bool) -> None:
        if not self.installed_mods:
            self._on_scan_mods()
        if not self.installed_mods:
            QMessageBox.information(self, "没有可导出的内容", "未发现已安装的客户端/服务端 Mod。")
            return
        self._export_requirements(
            requirements_from_installed(self.installed_mods), json_mode=json_mode, prefix="installed_mods"
        )

    def _on_export_manifest(self, json_mode: bool) -> None:
        reqs = self._collect_manifest_from_table()
        if not reqs:
            QMessageBox.information(self, "清单为空", "请先添加或导入「我的常用 Mod 清单」。")
            return
        self._save_mod_manifest(silent=True)
        self._export_requirements(reqs, json_mode=json_mode, prefix="mod_list")

    def _format_found_versions(self, mods: list[InstalledMod]) -> str:
        parts: list[str] = []
        for side in ("client", "server"):
            group = [m for m in mods if m.side == side]
            if group:
                versions = sorted({(m.version or "未知") for m in group})
                parts.append(f"{SIDE_LABELS[side]} {'/'.join(versions)}")
        return "；".join(parts) if parts else "—"

    def _populate_check_table(self) -> None:
        table = self.mod_check_table
        table.setRowCount(0)
        colors = {
            "installed": "#34d399",
            "missing": "#f87171",
            "partial": "#fbbf24",
            "version_mismatch": "#fb923c",
        }
        for res in self.mod_check_results:
            req = res.requirement
            status_text = STATUS_LABELS.get(res.status, res.status)
            detail = res.message if res.message and res.message != status_text else ""
            values = (
                req.name,
                SIDE_LABELS.get(normalize_side(req.side), "任意"),
                req.version or "",
                status_text,
                self._format_found_versions(res.installed),
                detail,
            )
            row = table.rowCount()
            table.insertRow(row)
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                if col in (1, 2, 3):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if col == 3 and res.status in colors:
                    item.setForeground(QBrush(QColor(colors[res.status])))
                table.setItem(row, col, item)

    def _on_check_manifest(self) -> None:
        reqs = self._collect_manifest_from_table()
        if not reqs:
            QMessageBox.information(
                self, "清单为空", "请先在「我的常用 Mod 清单」添加一行，或导入之前导出的 JSON 清单。"
            )
            return
        path = self.mod_dir.value()
        if not path or not path.is_dir():
            QMessageBox.information(self, "请选择目录", "请先选择已部署的游戏版本目录。")
            return
        self._save_mod_manifest(silent=True)
        mods = scan_installed_mods(path)
        self.installed_mods = mods
        self._populate_installed_table()
        client_count = sum(1 for m in mods if m.side == "client")
        self.mod_scan_summary.setText(
            f"发现 {len(mods)} 个 Mod：客户端 {client_count} 个，服务端 {len(mods) - client_count} 个"
        )
        self.mod_check_results = check_requirements(reqs, mods)
        self._populate_check_table()
        summary = summarize_results(self.mod_check_results)
        self.mod_check_summary.setText(
            f"共 {summary['total']} 项：已安装 {summary['installed']} · 未安装 {summary['missing']} · "
            f"部分缺失 {summary['partial']} · 版本不一致 {summary['version_mismatch']}"
        )
        level = "ok" if summary["missing"] == 0 and summary["partial"] == 0 else "warn"
        self.log_console.append(
            f"清单检查完成：已安装 {summary['installed']} / {summary['total']}，"
            f"未安装 {summary['missing']}，部分缺失 {summary['partial']}，版本不一致 {summary['version_mismatch']}",
            level,
        )
        self._update_sidebar_versions()

    # ---------------- 信号连接 ----------------

    def _connect_signals(self) -> None:
        self.titlebar.minimize_clicked.connect(self.showMinimized)
        self.titlebar.maximize_clicked.connect(self._toggle_maximize)
        self.titlebar.close_clicked.connect(self.close)
        self.sidebar.nav_group.idClicked.connect(self._on_nav_id_clicked)
        self.fika_role_group.idClicked.connect(self._on_fika_role_changed)
        self.reconf_role_group.idClicked.connect(self._on_reconf_role_changed)
        self.mod_dir.path_changed.connect(self._update_sidebar_versions)
        self.mod_scan_btn.clicked.connect(self._on_scan_mods)
        self.mod_export_installed_json_btn.clicked.connect(lambda: self._on_export_installed(True))
        self.mod_export_installed_txt_btn.clicked.connect(lambda: self._on_export_installed(False))
        self.mod_adopt_btn.clicked.connect(self._on_adopt_installed)
        self.mod_add_row_btn.clicked.connect(self._on_add_mod_row)
        self.mod_del_row_btn.clicked.connect(self._on_delete_mod_rows)
        self.mod_import_btn.clicked.connect(self._on_import_manifest)
        self.mod_save_btn.clicked.connect(self._on_save_manifest)
        self.mod_export_manifest_json_btn.clicked.connect(lambda: self._on_export_manifest(True))
        self.mod_export_manifest_txt_btn.clicked.connect(lambda: self._on_export_manifest(False))
        self.mod_check_btn.clicked.connect(self._on_check_manifest)
        self.mod_manifest_table.itemChanged.connect(self._on_manifest_item_changed)
        self.start_btn.clicked.connect(self._on_start)
        self.cancel_btn.clicked.connect(self._on_cancel)
        self.reconf_btn.clicked.connect(self._on_reconfigure)
        self.open_target_btn.clicked.connect(self._on_open_target)
        self.download_dir_card.path_changed.connect(self._on_download_dir_changed)
        self.download_all_btn.clicked.connect(
            lambda: self._start_download("all", ("plugin", "server", "headless", "manager"))
        )
        self.ip_host.lineEdit().setPlaceholderText("如 192.168.1.45")
        self.reconf_ip.setPlaceholderText("如 192.168.1.45")
        for card in (
            self.t_standalone, self.c_standalone,
            self.t_host, self.c_host,
            self.t_client, self.c_client,
            self.s_standalone, self.fika_standalone,
            self.s_host, self.fika_host,
            self.s_client, self.fika_client,
            self.server_standalone, self.headless_standalone,
            self.server_host, self.headless_host,
            self.manager_standalone, self.manager_host,
        ):
            card.path_changed.connect(self._update_resolved_labels)
        for cb in (
            self.opt_fika_standalone.findChild(QCheckBox, "fika_local_standalone"),
            self.opt_fika_standalone.findChild(QCheckBox, "local_headless_standalone"),
        ):
            if cb:
                cb.toggled.connect(self._update_sidebar_versions)
        for key, checkbox in self.existing_checkboxes.items():
            if checkbox:
                checkbox.toggled.connect(lambda checked, k=key: self._on_existing_mode_toggled(k, checked))
        local_headless_cb = self.opt_fika_standalone.findChild(QCheckBox, "local_headless_standalone")
        headless_host_cb = self.opt_host.findChild(QCheckBox, "headless_host")
        if local_headless_cb:
            local_headless_cb.toggled.connect(self.headless_dir_standalone.setVisible)
            self.headless_dir_standalone.setVisible(local_headless_cb.isChecked())
        if headless_host_cb:
            headless_host_cb.toggled.connect(self.headless_dir_host.setVisible)
            self.headless_dir_host.setVisible(headless_host_cb.isChecked())

    def _on_download_dir_changed(self) -> None:
        value = self.download_dir_card.value()
        if value:
            self.download_dir = value
            self.settings.setValue("download_dir", str(value))

    def _toggle_maximize(self) -> None:
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def _on_nav_id_clicked(self, _id: int) -> None:
        self._on_nav_changed()

    def _on_fika_role_changed(self, _id: int) -> None:
        self.fika_subpages.setCurrentIndex(0 if self.role_host_btn.isChecked() else 1)
        self._update_sidebar_versions()

    def _on_reconf_role_changed(self, _id: int) -> None:
        host = self.reconf_host_btn.isChecked()
        self.reconf_ip_label.setText("本机 IP" if host else "PC A 的 IP")
        self.reconf_ip.setPlaceholderText("如 192.168.1.45（本机）" if host else "如 192.168.1.45（服务器主机）")
        ips = environment_summary()["local_ips"]
        if host and ips and not self.reconf_ip.text().strip():
            self.reconf_ip.setText(str(ips[0]))
        elif not host and self.reconf_ip.text().strip() in ips:
            self.reconf_ip.clear()

    def _use_detected_ip(self, ip: str) -> None:
        self.reconf_ip.setText(ip)
        clipboard = QApplication.clipboard()
        if clipboard:
            clipboard.setText(ip)
        self.log_console.append(f"已填入并复制本机 IP：{ip}", "ok")

    def _refresh_action_controls(self) -> None:
        """部署页显示进度/步骤；Mod 清单与环境页释放空间，不显示部署控件。"""
        index = self.pages.currentIndex()
        deploy_view = index in (0, 1)
        running = self.worker is not None and self.worker.isRunning()
        visible = deploy_view or running
        for widget in (self.step_list, self.start_btn, self.cancel_btn, self.progress, self.progress_label):
            widget.setVisible(visible)
        self.log_console.setVisible(visible)

    def _update_start_button_state(self) -> None:
        index = self.pages.currentIndex()
        running = self.worker is not None and self.worker.isRunning()
        self.start_btn.setEnabled(index in (0, 1) and not running)

    def _on_nav_changed(self) -> None:
        key = next((k for k, b in self.sidebar.buttons.items() if b.isChecked()), "standalone")
        index = {"standalone": 0, "fika": 1, "mods": 2, "environment": 3}.get(key, 0)
        self.pages.setCurrentIndex(index)
        self._update_start_button_state()
        self.start_btn.setText("单机部署" if index == 0 else "Fika 部署")
        self._refresh_action_controls()
        if key == "environment":
            self._refresh_environment()
        else:
            self._update_sidebar_versions()

    def _refresh_environment(self) -> None:
        info = environment_summary()
        z7 = info["seven_zip"]
        self._set_env_status("7z", f"✓ 已安装：{z7}" if z7 else "✗ 未安装，请点右侧下载", bool(z7))
        core_ok = bool(info["dotnet_core_ok"])
        asp_ok = bool(info["dotnet_asp_ok"])
        self._set_env_status("dotnet_core", "✓ 已安装 .NET 10.0.X" if core_ok else "✗ 未安装，请点右侧下载", core_ok)
        self._set_env_status("dotnet_asp", "✓ 已安装 ASP.NET Core 10.0.X" if asp_ok else "✗ 未安装，请点右侧下载", asp_ok)

        ips = [str(x) for x in info["local_ips"]]
        for i in reversed(range(self.ip_chips_layout.count())):
            item = self.ip_chips_layout.takeAt(i)
            if item.widget():
                item.widget().deleteLater()
        for ip in ips:
            btn = QPushButton(ip)
            btn.setObjectName("secondary")
            btn.setToolTip("点击填入下方 IP 并复制到剪贴板")
            btn.clicked.connect(lambda _checked=False, value=ip: self._use_detected_ip(value))
            self.ip_chips_layout.addWidget(btn)
        if not ips:
            hint = QLabel("未检测到局域网 IP，请检查网络连接")
            hint.setObjectName("hint")
            self.ip_chips_layout.addWidget(hint)

        current_host = self.ip_host.currentText()
        self.ip_host.clear()
        for ip in ips:
            self.ip_host.addItem(ip)
        if current_host in ips:
            self.ip_host.setEditText(current_host)
        elif self.ip_host.count() == 0:
            self.ip_host.setEditText("192.168.1.45")
        if self.reconf_host_btn.isChecked() and ips and not self.reconf_ip.text().strip():
            self.reconf_ip.setText(ips[0])

    def _set_env_status(self, key: str, text: str, ok: bool) -> None:
        lbl = self.env_labels[key]
        lbl.setText(text)
        lbl.setObjectName("badgeOk" if ok else "badgeError")
        lbl.style().unpolish(lbl)
        lbl.style().polish(lbl)
        self.env_download_btns[key].setVisible(not ok)

    # ---------------- 配置收集 ----------------

    def _using_existing_install(self, key: str) -> bool:
        checkbox = self.existing_checkboxes.get(key)
        return bool(checkbox and checkbox.isChecked())

    def _collect_config(self, *, reconfigure: bool = False) -> DeployConfig:
        idx = self.pages.currentIndex()
        if idx == 1:
            mode = Mode.FIKA_HOST if self.fika_subpages.currentIndex() == 0 else Mode.FIKA_CLIENT
        else:
            mode = Mode.STANDALONE
        if reconfigure:
            mode = Mode.FIKA_HOST if self.reconf_host_btn.isChecked() else Mode.FIKA_CLIENT
            return DeployConfig(
                mode=mode,
                target_dir=self.reconf_target.value(),
                lan_ip=self.reconf_ip.text().strip(),
                port=self.reconf_port.value(),
                reconfigure_only=True,
            )

        cfg = DeployConfig(mode=mode, port=DEFAULT_PORT)
        if mode == Mode.STANDALONE:
            cfg.existing_install = self._using_existing_install("standalone")
            if not cfg.existing_install:
                cfg.client_archive = self.c_standalone.value()
                cfg.server_archive = self.s_standalone.value()
            cfg.target_dir = self.t_standalone.value()
            cfg.start_server_after = self.opt_standalone.findChild(QCheckBox, "start_server_standalone").isChecked()
            cfg.overwrite = self.opt_standalone.findChild(QCheckBox, "overwrite_standalone").isChecked()
            cfg.fika_local = self.opt_fika_standalone.findChild(QCheckBox, "fika_local_standalone").isChecked()
            cfg.local_headless = self.opt_fika_standalone.findChild(QCheckBox, "local_headless_standalone").isChecked()
            cfg.headless_dir = self.headless_dir_standalone.value() if cfg.local_headless else None
            cfg.fika_plug = self.fika_standalone.value()
            cfg.fika_server = self.server_standalone.value()
            cfg.fika_headless = self.headless_standalone.value()
            cfg.fika_manager = self.manager_standalone.value()
        elif mode == Mode.FIKA_HOST:
            cfg.existing_install = self._using_existing_install("host")
            if not cfg.existing_install:
                cfg.client_archive = self.c_host.value()
                cfg.server_archive = self.s_host.value()
            cfg.target_dir = self.t_host.value()
            cfg.lan_ip = self.ip_host.currentText().strip()
            cfg.port = self.port_host.value()
            cfg.fika_plug = self.fika_host.value()
            cfg.fika_server = self.server_host.value()
            cfg.fika_headless = self.headless_host.value()
            cfg.fika_manager = self.manager_host.value()
            cfg.headless = self.opt_host.findChild(QCheckBox, "headless_host").isChecked()
            cfg.headless_dir = self.headless_dir_host.value() if cfg.headless else None
            cfg.bootstrap_server = self.opt_host.findChild(QCheckBox, "bootstrap_server_host").isChecked()
            cfg.headless_alias = self.alias_host.text().strip() or "Headless-1"
            cfg.configure_firewall = self.opt_host.findChild(QCheckBox, "firewall_host").isChecked()
        else:
            cfg.existing_install = self._using_existing_install("client")
            if not cfg.existing_install:
                cfg.client_archive = self.c_client.value()
                cfg.server_archive = self.s_client.value()
            cfg.target_dir = self.t_client.value()
            cfg.lan_ip = self.ip_client.text().strip()
            cfg.port = self.port_client.value()
            cfg.fika_plug = self.fika_client.value()
        return cfg

    # ---------------- 部署执行 ----------------

    def _start_worker(self, cfg: DeployConfig) -> None:
        worker = DeployWorker(cfg, self)
        self.worker = worker
        worker.log_signal.connect(self.log_console.append)
        worker.progress_signal.connect(self._on_progress)
        worker.step_signal.connect(self.step_list.set_status)
        worker.finished_signal.connect(self._on_finished)
        worker.confirm_signal.connect(self._on_confirm_requested)
        # QThread.finished 在线程真正退出后触发；只有这时才清空 worker 并恢复开始按钮，
        # 避免取消/失败后旧线程尚未收尾就允许启动新部署，或销毁仍在运行的 QThread。
        worker.finished.connect(lambda w=worker: self._on_worker_thread_finished(w))
        self.start_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.step_list.reset()
        self.progress.setValue(0)
        self.log_console.append("—— 开始部署 ——", "info")
        worker.start()

    def _on_worker_thread_finished(self, worker: DeployWorker) -> None:
        worker.deleteLater()
        if self.worker is worker:
            self.worker = None
        self._update_start_button_state()
        self._refresh_action_controls()
        if self._close_requested:
            self._close_requested = False
            QTimer.singleShot(0, self.close)

    def _on_start(self) -> None:
        self._save_settings()
        self._start_worker(self._collect_config())

    def _on_reconfigure(self) -> None:
        self._save_settings()
        self._start_worker(self._collect_config(reconfigure=True))

    def _on_confirm_requested(self, title: str, message: str) -> None:
        """部署暂停时由主线程显示确认框；后台线程通过 confirm_signal 等待这里的结果。"""
        worker = self.worker
        if worker is None:
            return
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(title or "部署暂停")
        box.setText(message)
        box.setTextFormat(Qt.TextFormat.PlainText)
        continue_btn = box.addButton("已生成，继续检测", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("取消部署", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(continue_btn)
        box.exec()
        worker.submit_confirm(box.clickedButton() is continue_btn)

    def _current_game_archives(self) -> tuple[Path | None, Path | None]:
        idx = self.pages.currentIndex()
        if idx == 0:
            if self._using_existing_install("standalone"):
                return None, None
            return self.c_standalone.value(), self.s_standalone.value()
        if idx == 1 and self.fika_subpages.currentIndex() == 0:
            if self._using_existing_install("host"):
                return None, None
            return self.c_host.value(), self.s_host.value()
        if idx == 1:
            if self._using_existing_install("client"):
                return None, None
            return self.c_client.value(), self.s_client.value()
        return None, None

    def _current_existing_target(self) -> Path | None:
        idx = self.pages.currentIndex()
        if idx == 0 and self._using_existing_install("standalone"):
            return self.t_standalone.value()
        if idx == 1 and self.fika_subpages.currentIndex() == 0 and self._using_existing_install("host"):
            return self.t_host.value()
        if idx == 1 and self.fika_subpages.currentIndex() == 1 and self._using_existing_install("client"):
            return self.t_client.value()
        return None

    def _start_download(self, key: str, components: tuple[str, ...], *, force_refresh: bool = False) -> None:
        if self.download_worker and self.download_worker.isRunning() or self.catalog_worker and self.catalog_worker.isRunning():
            QMessageBox.information(self, "正在下载", "已有一个官方目录查询或下载任务，请稍候。")
            return
        self.progress_label.setText("正在获取 https://github.com/project-fika 官方 Release 目录…")
        self.log_console.append("查询 project-fika 官方 Release 目录…", "info")
        self.catalog_worker = CatalogWorker(force_refresh=force_refresh, parent=self)
        self.catalog_worker.finished_catalog.connect(
            lambda groups, err, k=key, c=components: self._on_catalog_ready(k, c, groups, err)
        )
        self.catalog_worker.start()

    def _on_catalog_ready(self, key: str, components: tuple[str, ...], groups: list, err: str) -> None:
        self.catalog_worker = None
        if err:
            self.progress_label.setText("官方目录查询失败")
            self.log_console.append(f"查询官方 Release 失败：{err}", "error")
            QMessageBox.warning(self, "查询失败", err)
            return
        client_arch, server_arch = self._current_game_archives()
        eft, build, spt = detect_game_identity(client_arch, server_arch)
        # 已有目录模式不在界面线程识别/扫描目录：直接让用户在官方分组列表里自己选
        identity = " / ".join(x for x in (f"EFT {eft}" if eft else "", f"build {build}" if build else "", f"SPT {spt}" if spt else "") if x)
        matched = match_groups(groups, build=build, eft=eft, spt=spt)
        candidates = matched or groups
        dialog = DownloadDialog(candidates, components, identity, self.download_dir, self)
        if not matched:
            if self._current_existing_target():
                hint = (
                    "已有目录模式不自动识别游戏版本：请在对话框中手动选择与当前 SPT/EFT 对应的官方分组；"
                    "不自动下载任何版本"
                )
            else:
                hint = (
                    "未从已选压缩包识别到游戏版本，请在对话框中手动选择与你 SPT/EFT 对应的官方分组；"
                    "不自动下载任何版本"
                )
            self.log_console.append(hint, "warn")
        if dialog.exec() != QDialog.DialogCode.Accepted:
            self.progress_label.setText("已取消下载")
            return
        if dialog.refresh_requested:
            self._start_download(key, components, force_refresh=True)
            return
        self.download_dir = dialog.chosen_dir
        self.settings.setValue("download_dir", str(self.download_dir))
        self.download_dir_card.line.setText(str(self.download_dir))
        group = dialog.selected_group()
        selected = dialog.selected_components()
        if not group or not selected:
            return
        self._run_download(key, group, selected)

    def _run_download(self, key: str, group, components: tuple[str, ...]) -> None:
        self.download_worker = DownloadWorker(group, components, self)
        self.download_worker.dest_dir = self.download_dir
        self.download_worker.status.connect(lambda p, s: self.progress_label.setText(f"{group.title} · {s}"))
        self.download_worker.finished_download.connect(
            lambda paths, err, k=key, g=group: self._on_download_finished(k, g, paths, err)
        )
        self.start_btn.setEnabled(False)
        self.log_console.append(f"开始下载官方分组：{group.title}", "info")
        self.download_worker.start()

    def _on_download_finished(self, key: str, group, paths: dict, err: str) -> None:
        self.download_worker = None
        self._update_start_button_state()
        if err:
            self.progress_label.setText("下载失败")
            self.log_console.append(f"下载官方 Fika 包失败：{err}", "error")
            QMessageBox.warning(self, "下载失败", err)
            return
        # 每个组件只填入自己对应的字段，绝不互相覆盖
        fields = {
            "all": {
                "plugin": ("fika_host", "fika_standalone", "fika_client"),
                "server": ("server_host", "server_standalone"),
                "headless": ("headless_host", "headless_standalone"),
                "manager": ("manager_host", "manager_standalone"),
            },
            "fika_host": {"plugin": "fika_host", "server": "server_host", "headless": "headless_host", "manager": "manager_host"},
            "fika_standalone": {"plugin": "fika_standalone", "server": "server_standalone", "headless": "headless_standalone", "manager": "manager_standalone"},
            "fika_client": {"plugin": "fika_client"},
            "server_host": {"server": "server_host"},
            "server_standalone": {"server": "server_standalone"},
            "headless_host": {"headless": "headless_host", "manager": "manager_host"},
            "headless_standalone": {"headless": "headless_standalone", "manager": "manager_standalone"},
            "manager_host": {"manager": "manager_host"},
            "manager_standalone": {"manager": "manager_standalone"},
        }.get(key, {})
        for comp, path in paths.items():
            target = fields.get(comp)
            if isinstance(target, str):
                getattr(self, target).set_value(path)
            elif isinstance(target, tuple):
                for name in target:
                    getattr(self, name).set_value(path)
            self.log_console.append(f"已下载并校验 {RELEASE_LABELS[comp]} → {path.name}", "ok")
        self.progress_label.setText(f"官方组件已就绪：{group.title}")
        self._update_sidebar_versions()

    def _confirm_cancel(self) -> bool:
        answer = QMessageBox.question(
            self,
            "确认取消部署",
            "确定要取消当前部署吗？\n\n"
            "已经解压或写入的文件会保留，不会删除游戏和 Mod。\n"
            "再次点击「开始部署」会从未完成的步骤继续（同名文件会重新覆盖；单机本地 Headless 自动创建的未完成副本会自动补齐）。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _on_cancel(self) -> None:
        if self.worker and self.worker.isRunning():
            if not self._confirm_cancel():
                return
            self.worker.cancel()
            self.progress_label.setText("正在取消…已完成的文件会保留")
            self.cancel_btn.setEnabled(False)

    def _on_progress(self, pct: float, label: str) -> None:
        self.progress.setValue(int(max(0, min(100, pct))))
        self.progress_label.setText(label)

    def _on_finished(self, result: object) -> None:
        assert isinstance(result, DeployResult)
        self.cancel_btn.setEnabled(False)
        if result.cancelled:
            self.progress_label.setText("已取消 · 可点击「开始部署」继续")
            self.log_console.append("部署已取消；已完成的文件已保留，再次点击「开始部署」可继续", "warn")
            return
        if result.error:
            self.progress_label.setText("部署失败")
            QMessageBox.warning(self, "部署未完成", str(result.error))
            return
        report = result.report
        assert report is not None
        # 汇总提示只在完成前补显示尚未实时打印过的，避免重复刷出已有日志；
        # “部署完成！”始终作为最后一行，避免看起来像部署完成后还有后续动作。
        existing_log = self.log_console.view.toPlainText()
        for warn in report.warnings:
            if warn not in existing_log:
                self.log_console.append(f"提示：{warn}", "warn")
        self.progress.setValue(100)
        self.progress_label.setText(f"部署完成 · 耗时 {report.elapsed_seconds:.1f} 秒")
        self.log_console.append(f"部署完成！说明文件：{report.report_file}", "ok")
        self._update_sidebar_versions()

    def _on_open_target(self) -> None:
        idx = self.pages.currentIndex()
        folder = None
        if idx == 2:
            folder = self.mod_dir.value()
        else:
            folder = self.reconf_target.value()
        if not folder and idx != 2:
            pair = None
            pair_key = ""
            if idx == 0:
                pair = (self.t_standalone, self.c_standalone)
                pair_key = "standalone"
            elif idx == 1:
                if self.fika_subpages.currentIndex() == 0:
                    pair = (self.t_host, self.c_host)
                    pair_key = "host"
                else:
                    pair = (self.t_client, self.c_client)
                    pair_key = "client"
            if pair:
                base, client = pair
                if pair_key and self._using_existing_install(pair_key) and base.value():
                    folder = base.value()
                else:
                    folder = resolve_target_dir(base.value(), client.value()) if base.value() else None
        if folder and folder.is_dir():
            os.startfile(str(folder))  # type: ignore[attr-defined]
        else:
            self.log_console.append("尚未选择有效的部署目录", "warn")

    # ---------------- 设置持久化 ----------------

    def _save_settings(self) -> None:
        s = self.settings
        pairs = {
            "c_standalone": self.c_standalone.text(),
            "s_standalone": self.s_standalone.text(),
            "t_standalone": self.t_standalone.text(),
            "fika_standalone": self.fika_standalone.text(),
            "server_standalone": self.server_standalone.text(),
            "headless_standalone": self.headless_standalone.text(),
            "manager_standalone": self.manager_standalone.text(),
            "headless_dir_standalone": self.headless_dir_standalone.text(),
            "c_host": self.c_host.text(),
            "s_host": self.s_host.text(),
            "t_host": self.t_host.text(),
            "ip_host": self.ip_host.currentText(),
            "port_host": self.port_host.value(),
            "fika_host": self.fika_host.text(),
            "server_host": self.server_host.text(),
            "headless_host": self.headless_host.text(),
            "manager_host": self.manager_host.text(),
            "headless_dir_host": self.headless_dir_host.text(),
            "alias_host": self.alias_host.text(),
            "c_client": self.c_client.text(),
            "s_client": self.s_client.text(),
            "t_client": self.t_client.text(),
            "ip_client": self.ip_client.text(),
            "port_client": self.port_client.value(),
            "fika_client": self.fika_client.text(),
            "reconf_target": self.reconf_target.text(),
            "reconf_ip": self.reconf_ip.text(),
            "mod_dir": self.mod_dir.text(),
            "download_dir": str(self.download_dir),
            "opt_headless_host": self.opt_host.findChild(QCheckBox, "headless_host").isChecked(),
            "bootstrap_server_host": self.opt_host.findChild(QCheckBox, "bootstrap_server_host").isChecked(),
            "firewall_host": self.opt_host.findChild(QCheckBox, "firewall_host").isChecked(),
            "start_server_standalone": self.opt_standalone.findChild(QCheckBox, "start_server_standalone").isChecked(),
            "fika_local_standalone": self.opt_fika_standalone.findChild(QCheckBox, "fika_local_standalone").isChecked(),
            "local_headless_standalone": self.opt_fika_standalone.findChild(QCheckBox, "local_headless_standalone").isChecked(),
            "existing_standalone": self._using_existing_install("standalone"),
            "existing_host": self._using_existing_install("host"),
            "existing_client": self._using_existing_install("client"),
            "fika_role": 0 if self.role_host_btn.isChecked() else 1,
            "reconf_role": 0 if self.reconf_host_btn.isChecked() else 1,
        }
        for key, value in pairs.items():
            s.setValue(key, value)

    def _load_settings(self) -> None:
        s = self.settings
        for key in (
            "c_standalone", "s_standalone", "t_standalone",
            "fika_standalone",
            "server_standalone", "headless_standalone",
            "manager_standalone", "headless_dir_standalone",
            "c_host", "s_host", "t_host", "fika_host",
            "server_host", "headless_host",
            "manager_host", "headless_dir_host",
            "c_client", "s_client", "t_client", "fika_client",
            "reconf_target", "mod_dir",
        ):
            value = s.value(key)
            if isinstance(value, str) and hasattr(self, key):
                getattr(self, key).set_value(value)
        for key in ("ip_client", "reconf_ip", "alias_host"):
            value = s.value(key)
            if isinstance(value, str):
                getattr(self, key).setText(value)
        for key in ("port_host", "port_client", "reconf_port"):
            value = s.value(key)
            if value is not None:
                getattr(self, key).setValue(int(value))
        for key, checkbox in (
            ("opt_headless_host", self.opt_host.findChild(QCheckBox, "headless_host")),
            ("bootstrap_server_host", self.opt_host.findChild(QCheckBox, "bootstrap_server_host")),
            ("firewall_host", self.opt_host.findChild(QCheckBox, "firewall_host")),
            ("start_server_standalone", self.opt_standalone.findChild(QCheckBox, "start_server_standalone")),
            ("fika_local_standalone", self.opt_fika_standalone.findChild(QCheckBox, "fika_local_standalone")),
            ("local_headless_standalone", self.opt_fika_standalone.findChild(QCheckBox, "local_headless_standalone")),
            ("existing_standalone", self.existing_checkboxes["standalone"]),
            ("existing_host", self.existing_checkboxes["host"]),
            ("existing_client", self.existing_checkboxes["client"]),
        ):
            value = s.value(key)
            if value is not None and checkbox:
                checkbox.setChecked(str(value).lower() in ("true", "1"))
        saved_download_dir = s.value("download_dir")
        if isinstance(saved_download_dir, str) and saved_download_dir:
            self.download_dir = Path(saved_download_dir)
            self.download_dir_card.line.setText(str(saved_download_dir))
        saved_ip = s.value("ip_host")
        if isinstance(saved_ip, str) and saved_ip:
            self.ip_host.setEditText(saved_ip)
        role = s.value("fika_role")
        if role is not None and int(role) in (0, 1):
            (self.role_host_btn if int(role) == 0 else self.role_client_btn).setChecked(True)
            self._on_fika_role_changed(int(role))
        reconf_role = s.value("reconf_role")
        if reconf_role is not None and int(reconf_role) in (0, 1):
            (self.reconf_host_btn if int(reconf_role) == 0 else self.reconf_client_btn).setChecked(True)
            self._on_reconf_role_changed(int(reconf_role))
        self._update_resolved_labels()

    def closeEvent(self, event) -> None:  # type: ignore[override]
        if self.worker and self.worker.isRunning():
            # 绝不在界面线程里 wait() 阻塞：请求取消后先忽略这次关闭，等后台线程真正退出再自动关窗。
            self._close_requested = True
            self.worker.cancel()
            self.cancel_btn.setEnabled(False)
            self.progress_label.setText("正在取消部署，完成后自动关闭窗口…")
            event.ignore()
            return
        self._save_settings()
        if not self._manifest_load_failed and (
            self.mod_manifest_table.rowCount() > 0 or self.mod_manifest_path.is_file()
        ):
            self._save_mod_manifest(silent=True)
        super().closeEvent(event)
