"""可复用自定义控件。"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QDragEnterEvent, QDropEvent, QMouseEvent
from PyQt6.QtWidgets import (
    QButtonGroup,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from spt_deploy_studio.constants import APP_NAME, APP_SUBTITLE, APP_VERSION, STEP_LABELS
from spt_deploy_studio.core.archive import archive_info
from spt_deploy_studio.core.environment import is_ascii_path
from spt_deploy_studio.core.version_detect import VersionInfo


class TitleBar(QFrame):
    minimize_clicked = pyqtSignal()
    maximize_clicked = pyqtSignal()
    close_clicked = pyqtSignal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("titlebar")
        self.setFixedHeight(52)
        self._drag_pos = None

        row = QHBoxLayout(self)
        row.setContentsMargins(18, 6, 12, 6)
        row.setSpacing(10)

        logo = QLabel("S")
        logo.setFixedSize(30, 30)
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo.setStyleSheet(
            "background: qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #3b82f6,stop:1 #22d3ee);"
            "color: white; font-weight: 800; font-size: 15pt; border-radius: 8px;"
        )
        title = QLabel(APP_NAME)
        title.setObjectName("winTitle")
        sub = QLabel(APP_SUBTITLE)
        sub.setObjectName("brandSub")
        text_col = QVBoxLayout()
        text_col.setSpacing(0)
        text_col.addWidget(title)
        text_col.addWidget(sub)

        row.addWidget(logo)
        row.addLayout(text_col)
        row.addStretch(1)

        for text, obj in (("─", "winBtn"), ("□", "winBtn"), ("✕", "winBtnClose")):
            btn = QPushButton(text)
            btn.setObjectName(obj)
            btn.setToolTip({"─": "最小化", "□": "最大化/还原", "✕": "关闭"}[text])
            btn.clicked.connect(
                {
                    "─": self.minimize_clicked,
                    "□": self.maximize_clicked,
                    "✕": self.close_clicked,
                }[text]
            )
            row.addWidget(btn)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.window().frameGeometry().topLeft()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.window().move(event.globalPosition().toPoint() - self._drag_pos)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._drag_pos = None
        super().mouseReleaseEvent(event)


class Sidebar(QFrame):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setFixedWidth(218)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 18, 14, 16)
        layout.setSpacing(6)

        caption = QLabel("部署模式")
        caption.setObjectName("hint")
        caption.setContentsMargins(10, 0, 0, 6)
        layout.addWidget(caption)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.buttons: dict[str, QPushButton] = {}
        for key, text in (
            ("standalone", "  单机部署"),
            ("fika", "  Fika 部署"),
            ("environment", "  环境检测与工具"),
        ):
            btn = QPushButton(text)
            btn.setObjectName("nav")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.nav_group.addButton(btn)
            layout.addWidget(btn)
            self.buttons[key] = btn
        self.buttons["standalone"].setChecked(True)

        layout.addStretch(1)

        self.version_game = QLabel("EFT：待识别")
        self.version_spt = QLabel("SPT：待识别")
        self.version_fika = QLabel("Fika：未选择")
        tips = QLabel("纯英文路径 · 32GB+ 内存\n.NET 10 + ASP.NET 10")
        for lbl in (self.version_game, self.version_spt, self.version_fika, tips):
            lbl.setObjectName("hint")
            lbl.setContentsMargins(10, 0, 0, 0)
            lbl.setWordWrap(True)
            layout.addWidget(lbl)

        ver = QLabel(f"v{APP_VERSION} · Poetry + PyQt6")
        ver.setObjectName("hint")
        ver.setContentsMargins(10, 8, 0, 0)
        layout.addWidget(ver)

    def set_version_info(self, info: VersionInfo, *, fika_enabled: bool | None = None) -> None:
        build = f" ({info.build})" if info.build and info.build not in info.game else ""
        self.version_game.setText(f"EFT：{info.game}{build}" if info.game else "EFT：待识别")
        self.version_spt.setText(f"SPT：{info.spt}" if info.spt else "SPT：待识别")
        if fika_enabled is False:
            self.version_fika.setText("Fika：未启用")
        elif info.fika:
            self.version_fika.setText(f"Fika：{info.fika}")
        else:
            self.version_fika.setText("Fika：未安装")


class PathLineEdit(QLineEdit):
    """支持拖入文件或目录的 QLineEdit。"""

    def __init__(self, placeholder: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setPlaceholderText(placeholder)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        urls = event.mimeData().urls()
        if urls:
            self.setText(urls[0].toLocalFile())
            event.acceptProposedAction()


class FieldCard(QFrame):
    """带拖拽选择、状态提示的文件/目录选择卡片。"""

    path_changed = pyqtSignal()

    def __init__(
        self,
        label: str,
        hint: str = "",
        *,
        kind: str = "file",
        file_filter: str = "压缩包 (*.zip *.7z *.rar);;所有文件 (*.*)",
        placeholder: str = "点击浏览，或直接将文件拖到此处",
        required: bool = True,
        extra_button: tuple[str, object] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self.setMinimumWidth(0)
        self.kind = kind
        self.file_filter = file_filter
        self.required = required
        self.default_hint = hint
        self.default_placeholder = placeholder
        self.hint_label: QLabel | None = None
        self.setAcceptDrops(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(7)

        head = QHBoxLayout()
        title = QLabel(label + ("  *" if required else ""))
        title.setObjectName("fieldLabel")
        self.title_label = title
        self.badge = QLabel("")
        self.badge.setObjectName("hint")
        self.badge.setMinimumWidth(0)
        self.badge.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(self.badge)
        layout.addLayout(head)

        if hint:
            desc = QLabel(hint)
            desc.setObjectName("hint")
            desc.setWordWrap(True)
            desc.setMinimumWidth(0)
            desc.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            self.hint_label = desc
            layout.addWidget(desc)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.line = PathLineEdit(placeholder)
        self.line.setMinimumWidth(0)
        self.line.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.line.textChanged.connect(self._on_text_changed)
        browse = QPushButton("浏览…")
        browse.setObjectName("secondary")
        browse.setFixedWidth(70)
        browse.clicked.connect(self._browse)
        if extra_button:
            btn_text, callback = extra_button
            extra = QPushButton(btn_text)
            extra.setObjectName("secondary")
            extra.setFixedWidth(56)
            extra.setToolTip("从官方 Release 下载与当前版本匹配的压缩包（仍可手动选择本地文件）")
            extra.clicked.connect(callback)
            row.addWidget(extra)
        row.addWidget(self.line, 1)
        row.addWidget(browse)
        layout.addLayout(row)

    def _set_badge(self, text: str, obj_name: str = "hint") -> None:
        self.badge.setText(text)
        self.badge.setObjectName(obj_name)
        self.badge.style().unpolish(self.badge)
        self.badge.style().polish(self.badge)

    def _browse(self) -> None:
        current = self.text()
        start_dir = str(Path(current).parent) if current and Path(current).parent.is_dir() else ""
        if self.kind == "dir":
            path = QFileDialog.getExistingDirectory(self, "选择目录", start_dir)
        else:
            path, _ = QFileDialog.getOpenFileName(self, "选择文件", start_dir, self.file_filter)
        if path:
            self.set_value(Path(path))

    def set_value(self, path: Path | str) -> None:
        self.line.setText(str(path))

    def value(self) -> Path | None:
        text = self.text()
        return Path(text) if text else None

    def text(self) -> str:
        return self.line.text().strip().strip('"')

    def _on_text_changed(self) -> None:
        self.validate()
        self.path_changed.emit()

    def validate(self) -> bool:
        path = self.value()
        if not path:
            self._set_badge("未选择" if self.required else "可选", "badgeWarn" if self.required else "hint")
            return False
        if not path.exists():
            self._set_badge("路径不存在", "badgeError")
            return False
        if self.kind == "dir":
            if not path.is_dir():
                self._set_badge("不是文件夹", "badgeError")
                return False
            if not is_ascii_path(path):
                self._set_badge("⚠ 含中文路径，SPT 可能异常", "badgeWarn")
                return True
            self._set_badge("✓ 目录有效", "badgeOk")
            return True
        if not path.is_file():
            self._set_badge("不是文件", "badgeError")
            return False
        info = archive_info(path)
        self._set_badge(f"✓ {info}" if info else "✓ 文件有效", "badgeOk")
        return True

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        urls = event.mimeData().urls()
        if urls:
            self.set_value(Path(urls[0].toLocalFile()))
            event.acceptProposedAction()


class StepList(QFrame):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(4)
        self.rows: list[QLabel] = []
        for label in STEP_LABELS:
            row = QLabel(f"○  {label}")
            row.setObjectName("statusLabel")
            layout.addWidget(row)
            self.rows.append(row)
        self.set_status(0, "pending")

    def set_status(self, index: int, status: str) -> None:
        if 0 <= index < len(self.rows):
            icon = {"pending": "○", "running": "◉", "done": "✓", "skipped": "—", "error": "✕", "cancelled": "⏸"}.get(status, "○")
            color = {
                "pending": "#6f819e",
                "running": "#60a5fa",
                "done": "#34d399",
                "skipped": "#5b6a84",
                "error": "#f87171",
                "cancelled": "#fbbf24",
            }.get(status, "#6f819e")
            self.rows[index].setText(f"{icon}  {STEP_LABELS[index]}")
            self.rows[index].setStyleSheet(f"color: {color}; font-size: 9pt;")

    def reset(self) -> None:
        for i in range(len(self.rows)):
            self.set_status(i, "pending")


class LogConsole(QFrame):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("logCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)

        head = QHBoxLayout()
        title = QLabel("部署日志")
        title.setObjectName("fieldLabel")
        self.clear_btn = QPushButton("清空")
        self.clear_btn.setObjectName("ghost")
        self.clear_btn.clicked.connect(self.clear)
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(self.clear_btn)
        layout.addLayout(head)

        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setMaximumBlockCount(800)
        layout.addWidget(self.view)

    def append(self, message: str, level: str = "info") -> None:
        colors = {
            "info": "#c9d6ec",
            "ok": "#34d399",
            "warn": "#fbbf24",
            "error": "#f87171",
        }
        color = colors.get(level, colors["info"])
        ts = datetime.now().strftime("%H:%M:%S")
        safe = message.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        self.view.appendHtml(f'<span style="color:#5e708f">[{ts}]</span> <span style="color:{color}">{safe}</span>')

    def clear(self) -> None:
        self.view.clear()
