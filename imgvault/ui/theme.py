from __future__ import annotations

from dataclasses import asdict, dataclass
from string import Template

from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication


@dataclass(frozen=True, slots=True)
class ThemePalette:
    key: str
    name: str
    bg: str
    sidebar: str
    surface: str
    surface_alt: str
    elevated: str
    border: str
    border_strong: str
    text: str
    muted: str
    faint: str
    accent: str
    accent_hover: str
    accent_soft: str
    accent_text: str
    selection: str
    danger: str
    danger_hover: str
    danger_soft: str
    warning: str
    success: str
    log_bg: str
    shadow: str


DARK = ThemePalette(
    key="dark",
    name="深色",
    bg="#0e1218",
    sidebar="#0a0e14",
    surface="#151b23",
    surface_alt="#1b232d",
    elevated="#222c38",
    border="#27313c",
    border_strong="#35424f",
    text="#e9eff5",
    muted="#93a2b1",
    faint="#66737f",
    accent="#38d6a4",
    accent_hover="#55e6b8",
    accent_soft="rgba(56, 214, 164, 0.14)",
    accent_text="#04140e",
    selection="#1e3a32",
    danger="#f07777",
    danger_hover="#ff8f8f",
    danger_soft="rgba(240, 119, 119, 0.14)",
    warning="#e9bb62",
    success="#4ad99b",
    log_bg="#0a0e13",
    shadow="rgba(0, 0, 0, 0.35)",
)

LIGHT = ThemePalette(
    key="light",
    name="浅色",
    bg="#f4f6f9",
    sidebar="#fbfcfd",
    surface="#ffffff",
    surface_alt="#f3f6f9",
    elevated="#eaf0f5",
    border="#dfe6ec",
    border_strong="#c7d2dc",
    text="#1c2733",
    muted="#5f6f7e",
    faint="#8896a3",
    accent="#0c9d75",
    accent_hover="#0bb183",
    accent_soft="rgba(12, 157, 117, 0.12)",
    accent_text="#ffffff",
    selection="#d9f4ea",
    danger="#d45454",
    danger_hover="#e46565",
    danger_soft="rgba(212, 84, 84, 0.12)",
    warning="#b47a1c",
    success="#0c9d75",
    log_bg="#f6f8fa",
    shadow="rgba(30, 50, 70, 0.12)",
)

THEMES = {DARK.key: DARK, LIGHT.key: LIGHT}
DEFAULT_THEME = DARK.key


QSS_TEMPLATE = Template(
    r"""
* {
    outline: none;
}
QWidget {
    color: $text;
    font-family: "Microsoft YaHei UI", "Segoe UI", "PingFang SC";
    font-size: 13px;
}
QMainWindow, QDialog {
    background-color: $bg;
}
QWidget#Root {
    background-color: $bg;
}
QWidget#Sidebar {
    background-color: $sidebar;
    border-right: 1px solid $border;
}
QLabel#LogoMark {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 $accent, stop:1 #2aa88d);
    color: $accent_text;
    border-radius: 11px;
    font-size: 18px;
    font-weight: 800;
}
QLabel#LogoTitle {
    font-size: 16px;
    font-weight: 700;
    letter-spacing: 0.4px;
}
QLabel#LogoSub {
    color: $faint;
    font-size: 11px;
}
QPushButton#NavButton {
    text-align: left;
    padding: 10px 14px;
    border: 1px solid transparent;
    border-radius: 9px;
    background: transparent;
    color: $muted;
    font-weight: 600;
}
QPushButton#NavButton:hover {
    background-color: $surface;
    color: $text;
}
QPushButton#NavButton:checked {
    background-color: $accent_soft;
    color: $accent;
    border: 1px solid rgba(56, 214, 164, 0.25);
}
QFrame#VaultCard {
    background-color: $surface;
    border: 1px solid $border;
    border-radius: 11px;
}
QLabel#VaultLabel {
    color: $faint;
    font-size: 10px;
    font-weight: 700;
}
QLabel#VaultRoot {
    color: $text;
    font-weight: 600;
}
QLabel#VaultHint {
    color: $faint;
    font-size: 11px;
}
QLabel#HeaderTitle {
    font-size: 23px;
    font-weight: 700;
}
QLabel#HeaderSubtitle {
    color: $muted;
    font-size: 12px;
}
QLabel#StatusChip {
    background-color: $surface_alt;
    color: $muted;
    border: 1px solid $border;
    border-radius: 11px;
    padding: 4px 12px;
    font-size: 11px;
    font-weight: 600;
}
QLabel#StatusChip[tone="active"] {
    background-color: $accent_soft;
    color: $accent;
    border-color: rgba(56, 214, 164, 0.35);
}
QLabel#StatusChip[tone="warning"] {
    background-color: rgba(233, 187, 98, 0.12);
    color: $warning;
    border-color: rgba(233, 187, 98, 0.35);
}
QLabel#StatusChip[tone="danger"] {
    background-color: $danger_soft;
    color: $danger;
    border-color: rgba(240, 119, 119, 0.35);
}
QFrame#Card {
    background-color: $surface;
    border: 1px solid $border;
    border-radius: 13px;
}
QFrame#InsetCard {
    background-color: $surface_alt;
    border: 1px solid $border;
    border-radius: 10px;
}
QFrame#Divider {
    background-color: $border;
    max-height: 1px;
    border: none;
}
QLabel#SectionTitle {
    font-size: 15px;
    font-weight: 700;
}
QLabel#CardTitle {
    color: $muted;
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.3px;
}
QLabel#StatValue {
    font-size: 23px;
    font-weight: 700;
}
QLabel#StatValue[tone="accent"] { color: $accent; }
QLabel#StatValue[tone="danger"] { color: $danger; }
QLabel#StatValue[tone="warning"] { color: $warning; }
QLabel#StatValue[tone="muted"] { color: $muted; }
QLabel#StatHint {
    color: $faint;
    font-size: 11px;
}
QLabel#Muted {
    color: $muted;
}
QLabel#Faint {
    color: $faint;
    font-size: 11px;
}
QLabel#HelperText {
    color: $faint;
    font-size: 11px;
}
QLabel#HelpIcon {
    background-color: $surface_alt;
    color: $muted;
    border: 1px solid $border;
    border-radius: 8px;
    font-size: 10px;
    font-weight: 700;
}
QLabel#HelpIcon:hover {
    color: $accent;
    border-color: $accent;
}
QFrame#HelpPopover {
    background-color: $surface;
    border: 1px solid $border_strong;
    border-radius: 10px;
}
QLabel#HelpPopoverTitle {
    color: $text;
    font-size: 12px;
    font-weight: 700;
}
QLabel#HelpPopoverBody {
    color: $muted;
    font-size: 12px;
}
QLabel#ImageThumb {
    background-color: $surface_alt;
    border: 2px solid $border;
    border-radius: 9px;
    color: $faint;
    font-size: 11px;
}
QLabel#ImageThumb:hover {
    border-color: $border_strong;
}
QLabel#ImageThumb[selected="true"] {
    border: 2px solid #4a9eff;
    background-color: $elevated;
}
QLabel#PreviewMain {
    background-color: $surface_alt;
    border: 2px solid $border;
    border-radius: 10px;
    color: $faint;
    font-size: 11px;
}
QLabel#PreviewMain:hover {
    border-color: #4a9eff;
}
QLabel#PreviewCaption {
    color: $muted;
    font-size: 11px;
}
QDialog#Lightbox {
    background-color: $bg;
}
QLabel#LightboxTitle {
    color: $text;
    font-size: 16px;
    font-weight: 700;
}
QLabel#LightboxMeta {
    color: $muted;
    font-size: 11px;
}
QLabel#LightboxCounter {
    color: $accent;
    font-size: 12px;
    font-weight: 700;
}
QLabel#LightboxImage {
    background-color: $log_bg;
    border: 1px solid $border;
    border-radius: 12px;
    color: $faint;
}
QLabel#LightboxHint {
    color: $faint;
    font-size: 11px;
}
QLabel#Mono {
    font-family: "Cascadia Mono", "Consolas", monospace;
    color: $muted;
    font-size: 11px;
}
QLabel#Badge {
    background-color: $surface_alt;
    color: $muted;
    border: 1px solid $border;
    border-radius: 8px;
    padding: 2px 8px;
    font-size: 10px;
    font-weight: 700;
}
QLabel#Badge[tone="accent"] {
    background-color: $accent_soft;
    color: $accent;
    border-color: rgba(56, 214, 164, 0.3);
}
QLabel#Badge[tone="danger"] {
    background-color: $danger_soft;
    color: $danger;
    border-color: rgba(240, 119, 119, 0.3);
}
QLabel#Badge[tone="warning"] {
    background-color: rgba(233, 187, 98, 0.12);
    color: $warning;
    border-color: rgba(233, 187, 98, 0.3);
}
QPushButton {
    background-color: $surface_alt;
    color: $text;
    border: 1px solid $border;
    border-radius: 8px;
    padding: 8px 16px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: $elevated;
    border-color: $border_strong;
}
QPushButton:pressed {
    background-color: $surface;
}
QPushButton:disabled {
    color: $faint;
    background-color: $surface;
    border-color: $border;
}
QPushButton:focus {
    border-color: $accent;
}
QPushButton[variant="primary"] {
    background-color: $accent;
    color: $accent_text;
    border: 1px solid $accent;
}
QPushButton[variant="primary"]:hover {
    background-color: $accent_hover;
    border-color: $accent_hover;
}
QPushButton[variant="primary"]:pressed {
    background-color: $accent;
}
QPushButton[variant="primary"]:disabled {
    background-color: $surface_alt;
    color: $faint;
    border-color: $border;
}
QPushButton[variant="secondary"] {
    background-color: transparent;
    color: $muted;
}
QPushButton[variant="secondary"]:hover {
    background-color: $surface_alt;
    color: $text;
}
QPushButton[variant="ghost"] {
    background-color: transparent;
    border-color: transparent;
    color: $muted;
    padding: 6px 10px;
}
QPushButton[variant="ghost"]:hover {
    background-color: $surface_alt;
    color: $text;
}
QPushButton[variant="danger"] {
    background-color: $danger;
    color: #ffffff;
    border: 1px solid $danger;
}
QPushButton[variant="danger"]:hover {
    background-color: $danger_hover;
    border-color: $danger_hover;
}
QPushButton[variant="danger"]:disabled {
    background-color: $surface_alt;
    color: $faint;
    border-color: $border;
}
QLineEdit, QSpinBox, QComboBox {
    background-color: $surface_alt;
    color: $text;
    border: 1px solid $border;
    border-radius: 8px;
    padding: 7px 10px;
    selection-background-color: $accent;
    selection-color: $accent_text;
}
QLineEdit:hover, QSpinBox:hover, QComboBox:hover {
    border-color: $border_strong;
}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {
    border-color: $accent;
}
QLineEdit:disabled, QSpinBox:disabled, QComboBox:disabled {
    color: $faint;
}
QLineEdit::placeholder {
    color: $faint;
}
QComboBox::drop-down {
    border: none;
    width: 22px;
}
QComboBox QAbstractItemView {
    background-color: $surface;
    border: 1px solid $border_strong;
    border-radius: 8px;
    color: $text;
    selection-background-color: $accent_soft;
    selection-color: $accent;
    padding: 4px;
    outline: none;
}
QSpinBox::up-button, QSpinBox::down-button {
    width: 16px;
    background: transparent;
    border: none;
}
QCheckBox {
    spacing: 8px;
    color: $text;
}
QCheckBox::indicator {
    width: 17px;
    height: 17px;
    border-radius: 5px;
    border: 1px solid $border_strong;
    background-color: $surface_alt;
}
QCheckBox::indicator:hover {
    border-color: $accent;
}
QCheckBox::indicator:checked {
    background-color: $accent;
    border-color: $accent;
}
QSlider::groove:horizontal {
    height: 6px;
    background: $surface_alt;
    border-radius: 3px;
}
QSlider::sub-page:horizontal {
    background: $accent;
    border-radius: 3px;
}
QSlider::handle:horizontal {
    width: 18px;
    height: 18px;
    margin: -7px 0;
    border-radius: 9px;
    background: $text;
    border: 3px solid $accent;
}
QSlider::handle:horizontal:hover {
    background: $accent_hover;
}
QProgressBar {
    height: 8px;
    background-color: $surface_alt;
    border: none;
    border-radius: 4px;
    text-align: center;
    color: transparent;
}
QProgressBar::chunk {
    background-color: $accent;
    border-radius: 4px;
}
QPlainTextEdit#LogView {
    background-color: $log_bg;
    color: $muted;
    border: 1px solid $border;
    border-radius: 10px;
    padding: 8px;
    font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 11px;
    selection-background-color: $selection;
}
QTableView {
    background-color: $surface;
    alternate-background-color: $surface_alt;
    border: 1px solid $border;
    border-radius: 11px;
    gridline-color: transparent;
    color: $text;
    selection-background-color: $selection;
    selection-color: $text;
    outline: none;
}
QTableView::item {
    padding: 7px 8px;
    border: none;
}
QTableView::item:selected {
    background-color: $selection;
}
QHeaderView::section {
    background-color: $bg;
    color: $muted;
    padding: 9px 10px;
    border: none;
    border-bottom: 1px solid $border;
    font-size: 11px;
    font-weight: 700;
}
QTableCornerButton::section {
    background-color: $bg;
    border: none;
}
QScrollBar:vertical {
    background: transparent;
    width: 10px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: $border_strong;
    border-radius: 4px;
    min-height: 28px;
}
QScrollBar::handle:vertical:hover {
    background: $faint;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
}
QScrollBar:horizontal {
    background: transparent;
    height: 10px;
    margin: 2px;
}
QScrollBar::handle:horizontal {
    background: $border_strong;
    border-radius: 4px;
    min-width: 28px;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0;
}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    background: transparent;
}
QScrollArea {
    background: transparent;
    border: none;
}
QScrollArea > QWidget > QWidget {
    background: transparent;
}
QSplitter::handle {
    background: transparent;
}
QSplitter::handle:horizontal {
    width: 10px;
}
QToolTip {
    background-color: $elevated;
    color: $text;
    border: 1px solid $border_strong;
    border-radius: 6px;
    padding: 5px 8px;
}
QMenu {
    background-color: $surface;
    border: 1px solid $border_strong;
    border-radius: 8px;
    padding: 5px;
}
QMenu::item {
    padding: 7px 18px;
    border-radius: 5px;
}
QMenu::item:selected {
    background-color: $accent_soft;
    color: $accent;
}
QMessageBox {
    background-color: $bg;
}
QMessageBox QLabel {
    color: $text;
}
QFrame#DropZone {
    background-color: $surface;
    border: 2px dashed $border_strong;
    border-radius: 16px;
}
QFrame#DropZone:hover {
    background-color: $surface_alt;
    border-color: $accent;
}
QLabel#DropTitle {
    font-size: 17px;
    font-weight: 700;
}
QLabel#DropHint {
    color: $muted;
    font-size: 12px;
}
QLabel#EmptyTitle {
    font-size: 18px;
    font-weight: 700;
    color: $muted;
}
QLabel#EmptyHint {
    color: $faint;
    font-size: 12px;
}
QLabel#GroupBase {
    color: $accent;
    font-weight: 700;
    font-size: 11px;
}
QTextBrowser, QTextEdit {
    background-color: $log_bg;
    color: $text;
    border: 1px solid $border;
    border-radius: 9px;
    padding: 8px;
}
"""
)


def build_qss(palette: ThemePalette) -> str:
    return QSS_TEMPLATE.substitute(asdict(palette))


def apply_theme(app: QApplication, key: str) -> ThemePalette:
    palette = THEMES.get(key, DARK)
    app.setStyleSheet(build_qss(palette))
    qt_palette = QPalette()
    qt_palette.setColor(QPalette.ColorRole.Window, QColor(palette.bg))
    qt_palette.setColor(QPalette.ColorRole.WindowText, QColor(palette.text))
    qt_palette.setColor(QPalette.ColorRole.Base, QColor(palette.surface))
    qt_palette.setColor(QPalette.ColorRole.AlternateBase, QColor(palette.surface_alt))
    qt_palette.setColor(QPalette.ColorRole.Text, QColor(palette.text))
    qt_palette.setColor(QPalette.ColorRole.Button, QColor(palette.surface_alt))
    qt_palette.setColor(QPalette.ColorRole.ButtonText, QColor(palette.text))
    qt_palette.setColor(QPalette.ColorRole.Highlight, QColor(palette.accent))
    qt_palette.setColor(QPalette.ColorRole.HighlightedText, QColor(palette.accent_text))
    app.setPalette(qt_palette)
    return palette


def ui_font() -> QFont:
    font = QFont("Microsoft YaHei UI", 10)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return font
