"""现代化暗色主题（QSS）。"""

from __future__ import annotations

from PyQt6.QtWidgets import QApplication

DARK_QSS = """
QWidget {
    background: #0f141f;
    color: #e6edf9;
    font-family: "Microsoft YaHei UI", "Segoe UI Without Emoji", "Segoe UI", sans-serif;
    font-size: 10pt;
}
QFrame#root {
    background: #0f141f;
    border: 1px solid #27334b;
    border-radius: 16px;
}
QFrame#sidebar {
    background: #131b2a;
    border: 0 solid transparent;
    border-top-left-radius: 16px;
    border-bottom-left-radius: 16px;
    border-right: 1px solid #222e44;
}
QFrame#titlebar {
    background: #131b2a;
    border: 0 solid transparent;
    border-top-left-radius: 16px;
    border-top-right-radius: 16px;
}
QFrame#content {
    background: #0f141f;
    border: 0 solid transparent;
}
QFrame#card {
    background: #182133;
    border: 1px solid #27344c;
    border-radius: 12px;
}
QFrame#card:hover {
    border: 1px solid #35476a;
}
QFrame#logCard {
    background: #0c121d;
    border: 1px solid #223049;
    border-radius: 10px;
}

QLabel#brand {
    font-size: 17pt;
    font-weight: 700;
    color: #f2f6ff;
}
QLabel#brandSub {
    font-size: 8pt;
    color: #7f91b3;
}
QLabel#pageTitle {
    font-size: 18pt;
    font-weight: 700;
    color: #f5f8ff;
}
QLabel#pageDesc {
    font-size: 9pt;
    color: #8c9dbb;
}
QLabel#sectionTitle {
    font-size: 11pt;
    font-weight: 600;
    color: #d9e4fa;
}
QLabel#fieldLabel {
    font-size: 9.5pt;
    font-weight: 600;
    color: #c6d4ee;
}
QLabel#hint {
    font-size: 8.5pt;
    color: #7d8ea9;
}
QLabel#link {
    color: #60a5fa;
    font-size: 9pt;
}
QLabel#link:hover {
    color: #93c5fd;
    text-decoration: underline;
}
QLabel#badgeOk { color: #34d399; font-size: 9pt; font-weight: 600; }
QLabel#badgeWarn { color: #fbbf24; font-size: 9pt; font-weight: 600; }
QLabel#badgeError { color: #f87171; font-size: 9pt; font-weight: 600; }
QLabel#statusLabel { color: #9fb0cf; font-size: 9pt; }
QLabel#winTitle { font-size: 10pt; font-weight: 600; color: #dce6fa; }

QPushButton {
    border: 1px solid #33445f;
    background: #212d44;
    color: #e2eaf9;
    border-radius: 8px;
    padding: 7px 14px;
    min-height: 20px;
}
QPushButton:hover { background: #2a3955; border-color: #435978; }
QPushButton:pressed { background: #1b2538; }
QPushButton:disabled { background: #1a2232; color: #5d6b82; border-color: #253044; }

QPushButton#primary {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #3b82f6, stop:1 #2563eb);
    border: 1px solid #4b8dff;
    color: #ffffff;
    font-weight: 700;
    font-size: 10.5pt;
    border-radius: 10px;
    padding: 10px 24px;
}
QPushButton#primary:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #5091ff, stop:1 #3472f5);
}
QPushButton#primary:disabled {
    background: #283854;
    border-color: #314361;
    color: #6f819e;
}

QPushButton#danger {
    background: #3a202b;
    border: 1px solid #6b3346;
    color: #fca5a5;
}
QPushButton#danger:hover { background: #4b2635; }

QPushButton#secondary {
    background: #1b273c;
    border: 1px solid #31435f;
    color: #cddcf6;
}
QPushButton#secondary:hover { background: #24334d; }

QPushButton#ghost {
    background: transparent;
    border: 0 solid transparent;
    color: #8ea2c3;
    padding: 6px 10px;
}
QPushButton#ghost:hover { background: #1f2b40; color: #e5eefc; }

QPushButton#segBtn {
    background: #1b273c;
    border: 1px solid #31435f;
    color: #9fb0cf;
    font-weight: 600;
    border-radius: 8px;
    padding: 9px 18px;
    min-width: 190px;
}
QPushButton#segBtn:hover { background: #25344f; color: #e5eefc; }
QPushButton#segBtn:checked {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #3b82f6, stop:1 #2563eb);
    border: 1px solid #4b8dff;
    color: #ffffff;
}
QPushButton#segBtn:disabled,
QPushButton#segBtn:checked:disabled {
    background: #121a28;
    border: 1px solid #202b3d;
    color: #46546b;
}
QPushButton#secondary:disabled { background: #121a28; border-color: #202b3d; color: #46546b; }
QFrame#card:disabled { background: #0d1420; border-color: #1b2537; }
QLabel:disabled { color: #46546b; }
QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled {
    background: #111827;
    color: #46546b;
    border-color: #1f2a3d;
}

QPushButton#nav {
    background: transparent;
    border: 0 solid transparent;
    border-left: 3px solid transparent;
    text-align: left;
    color: #9fb0cf;
    border-radius: 8px;
    padding: 10px 14px;
    font-size: 10pt;
}
QPushButton#nav:hover { background: #1a2539; color: #e6edf9; }
QPushButton#nav:checked {
    background: #1e2e4a;
    border-left: 3px solid #4f8cff;
    color: #ffffff;
    font-weight: 600;
}

QPushButton#winBtn {
    background: transparent;
    border: 0 solid transparent;
    color: #93a4c2;
    border-radius: 6px;
    padding: 4px;
    font-size: 11pt;
    min-width: 28px;
    max-width: 28px;
    min-height: 26px;
    max-height: 26px;
}
QPushButton#winBtn:hover { background: #26334c; color: #ffffff; }
QPushButton#winBtnClose:hover { background: #c0392b; color: #ffffff; }

QLineEdit, QComboBox, QSpinBox {
    background: #111827;
    border: 1px solid #2b3952;
    border-radius: 8px;
    padding: 7px 11px;
    color: #e6edf9;
    selection-background-color: #2563eb;
    min-height: 22px;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {
    border: 1px solid #4f8cff;
    background: #131d2d;
}
QLineEdit:read-only { color: #96a8c6; }
QComboBox::drop-down { border: 0; width: 24px; }
QComboBox::down-arrow {
    image: none;
    border-left: 5px solid transparent;
    border-right: 5px solid transparent;
    border-top: 6px solid #8ea2c3;
    margin-right: 8px;
}
QComboBox QAbstractItemView {
    background: #162033;
    border: 1px solid #32425e;
    border-radius: 8px;
    selection-background-color: #2563eb;
    color: #e6edf9;
    padding: 4px;
}

QCheckBox { color: #c7d5ee; spacing: 8px; font-size: 9.5pt; }
QCheckBox::indicator {
    width: 17px; height: 17px;
    border: 1px solid #3a4b68;
    border-radius: 5px;
    background: #111827;
}
QCheckBox::indicator:checked {
    background: #3b82f6;
    border-color: #60a5fa;
}
QCheckBox::indicator:hover { border-color: #6383b8; }
QCheckBox:disabled { color: #46546b; }
QCheckBox::indicator:disabled { background: #0d1320; border-color: #253147; }
QCheckBox::indicator:disabled:checked { background: #263754; border-color: #324668; }

QProgressBar {
    background: #1a2436;
    border: 1px solid #283650;
    border-radius: 7px;
    height: 14px;
    text-align: center;
    color: #dce8ff;
    font-size: 8pt;
}
QProgressBar::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #3b82f6, stop:1 #22d3ee);
    border-radius: 6px;
}

QPlainTextEdit, QTextEdit {
    background: #0b101a;
    border: 1px solid #223049;
    border-radius: 8px;
    color: #c9d6ec;
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 8.5pt;
    padding: 8px;
}
QScrollArea { border: 0 solid transparent; background: transparent; }
QScrollBar:vertical {
    background: #0f141f;
    border: 0 solid transparent;
    width: 8px;
    margin: 4px 2px 4px 0;
}
QScrollBar::handle:vertical {
    background: #334463;
    border: 0 solid transparent;
    border-radius: 4px;
    min-height: 24px;
}
QScrollBar::handle:vertical:hover { background: #48608a; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: #0f141f; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; background: transparent; }
QScrollBar:horizontal { height: 8px; background: #0f141f; border: 0; }
QScrollBar::handle:horizontal { background: #334463; border: 0; border-radius: 4px; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: #0f141f; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; background: transparent; }

QSpinBox::up-button, QSpinBox::down-button {
    background: #1c2940;
    border: 0 solid transparent;
    border-radius: 3px;
    subcontrol-origin: border;
    width: 16px;
}
QSpinBox::up-button { subcontrol-position: top right; top: 2px; right: 2px; }
QSpinBox::down-button { subcontrol-position: bottom right; bottom: 2px; right: 2px; }
QSpinBox::up-arrow { image: none; border-left: 4px solid transparent; border-right: 4px solid transparent; border-bottom: 5px solid #9fb0cf; }
QSpinBox::down-arrow { image: none; border-left: 4px solid transparent; border-right: 4px solid transparent; border-top: 5px solid #9fb0cf; }

QToolTip {
    background: #1c2940;
    color: #e6edf9;
    border: 1px solid #3a4e70;
    padding: 6px 8px;
    border-radius: 6px;
}

QTableWidget {
    background: #0b101a;
    alternate-background-color: #0e1624;
    gridline-color: #1f2c43;
    border: 1px solid #223049;
    border-radius: 8px;
    color: #d3def2;
    selection-background-color: #1d3b5f;
    selection-color: #ffffff;
}
QTableWidget::item {
    padding: 4px 7px;
}
QHeaderView::section {
    background: #172135;
    color: #9fb0cf;
    border: 0 solid transparent;
    border-bottom: 1px solid #2a3a56;
    border-right: 1px solid #223049;
    padding: 6px 8px;
    font-weight: 600;
}
QTableCornerButton::section {
    background: #172135;
    border: 0 solid transparent;
}
"""


def apply_theme(app: QApplication) -> None:
    app.setStyleSheet(DARK_QSS)
