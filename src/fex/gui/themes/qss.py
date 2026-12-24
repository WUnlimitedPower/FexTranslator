"""Qt Style Sheet generation from :class:`Tokens`.

Only ``string.Template`` placeholders (``$name``) are used so that QSS braces
need no escaping.  Native widgets (combos, spin boxes, tables, scroll areas,
menus, tooltips, file dialogs that fall back to Qt) are all styled here; the
highly custom widgets in :mod:`fex.gui.widgets` paint themselves with QPainter
using the same tokens.
"""

from __future__ import annotations

from string import Template

from .tokens import Tokens, font_sizes

_QSS = Template(
    r"""
* { outline: none; }
QWidget {
    color: $text;
    font-family: "Vazirmatn", "Noto Sans Arabic", "DejaVu Sans", sans-serif;
    font-size: ${fs_body}px;
}
QMainWindow, QDialog { background-color: $bg; }
QWidget#AppRoot, QWidget#ContentArea { background-color: $bg; }
QWidget#Page { background: transparent; }
QWidget#ScrollBody { background: transparent; }
QWidget#Transparent { background: transparent; }
QScrollArea { background: transparent; border: 0; }
QScrollArea > QWidget > QWidget { background: transparent; }
QLabel { background: transparent; color: $text; }
QLabel[role="h1"] { font-size: ${fs_h1}px; font-weight: 700; color: $text; }
QLabel[role="h2"] { font-size: ${fs_h2}px; font-weight: 600; color: $text; }
QLabel[role="h3"] { font-size: ${fs_h3}px; font-weight: 600; color: $text; }
QLabel[role="body"] { font-size: ${fs_body}px; color: $text; }
QLabel[role="small"] { font-size: ${fs_small}px; color: $muted; }
QLabel[role="muted"] { font-size: ${fs_small}px; color: $muted; }
QLabel[role="caption"] { font-size: ${fs_caption}px; color: $faint; }
QLabel[role="eyebrow"] { font-size: ${fs_caption}px; font-weight: 600; color: $faint; }
QLabel[role="stat"] { font-size: ${fs_stat}px; font-weight: 700; color: $text; }
QLabel[role="stat_sm"] { font-size: ${fs_stat_sm}px; font-weight: 700; color: $text; }
QLabel[role="accent"] { color: $accent_text; font-weight: 600; }
QLabel[role="success"] { color: $success; font-weight: 600; }
QLabel[role="warning"] { color: $warning; font-weight: 600; }
QLabel[role="danger"] { color: $danger; font-weight: 600; }
QLabel[role="error"] { color: $danger; font-weight: 500; }
QLabel[role="mono"] { font-family: "DejaVu Sans Mono", "JetBrains Mono", monospace; font-size: ${fs_small}px; color: $muted; }
QLabel[role="badge"] { font-size: ${fs_tiny}px; font-weight: 600; color: $accent_text; }
QLabel[role="fa"] { font-size: ${fs_editor_fa}px; color: $text; }
QLabel[role="hero"] { font-size: ${fs_h1}px; font-weight: 700; color: $text; }
QLabel[role="brand"] { font-size: ${fs_brand}px; font-weight: 700; color: $text; letter-spacing: 0.2px; }
QLabel[role="value"] { font-size: ${fs_body}px; font-weight: 600; color: $text; }
QLabel[role="page_title"] { font-size: 22px; font-weight: 700; color: $text; }
QLabel[role="page_subtitle"] { font-size: 12px; color: $muted; }
QLabel[role="error"]:disabled { color: $faint; }

QLabel#Badge {
    border-radius: 9px;
    padding: 2px 9px;
    font-size: ${fs_tiny}px;
    font-weight: 600;
    background-color: $accent_soft;
    color: $accent_text;
    border: 1px solid transparent;
}
QLabel#Badge[kind="success"] { background-color: $success_soft; color: $success; }
QLabel#Badge[kind="warning"] { background-color: $warning_soft; color: $warning; }
QLabel#Badge[kind="danger"] { background-color: $danger_soft; color: $danger; }
QLabel#Badge[kind="info"] { background-color: $info_soft; color: $info; }
QLabel#Badge[kind="violet"] { background-color: $violet_soft; color: $violet; }
QLabel#Badge[kind="neutral"] { background-color: $surface3; color: $muted; }

QFrame#Card {
    background-color: $surface;
    border: 1px solid $border;
    border-radius: 18px;
}
QFrame#Card[tone="accent"] { border-color: $accent_ring; }
QFrame#Card[tone="success"] { border-color: $success_soft; }
QFrame#Card[tone="warning"] { border-color: $warning_soft; }
QFrame#Card[tone="danger"] { border-color: $danger_soft; }
QFrame#Card[tone="flat"] { background-color: $surface2; border-color: $border; }
QFrame#Panel {
    background-color: $surface2;
    border: 1px solid $border;
    border-radius: 14px;
}
QFrame#Panel[tone="accent"] { background-color: $accent_soft; border-color: $accent_ring; }
QFrame#Panel[tone="success"] { background-color: $success_soft; border-color: $success_soft; }
QFrame#Panel[tone="warning"] { background-color: $warning_soft; border-color: $warning_soft; }
QFrame#Panel[tone="danger"] { background-color: $danger_soft; border-color: $danger_soft; }
QFrame#Panel[tone="info"] { background-color: $info_soft; border-color: $info_soft; }
QFrame#InfoBanner {
    background-color: $accent_soft;
    border: 1px solid $accent_ring;
    border-radius: 14px;
}
QFrame#InfoBanner[tone="warning"] { background-color: $warning_soft; border-color: $warning_soft; }
QFrame#InfoBanner[tone="danger"] { background-color: $danger_soft; border-color: $danger_soft; }
QFrame#InfoBanner[tone="success"] { background-color: $success_soft; border-color: $success_soft; }
QFrame#InfoBanner QLabel { color: $text; }
QFrame#Divider { background-color: $border; border: 0; max-height: 1px; min-height: 1px; }
QFrame#Row { background-color: transparent; border: 0; border-radius: 12px; }
QFrame#Row:hover { background-color: $surface2; }

QFrame#HistoryRow {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 13px;
}
QFrame#HistoryRow:hover { background-color: $surface2; }
QFrame#HistoryRow[selected="true"] {
    background-color: $accent_soft;
    border: 1px solid $accent_ring;
}

QPushButton {
    background-color: $surface2;
    color: $text;
    border: 1px solid $border;
    border-radius: 10px;
    padding: 7px 14px;
    font-size: ${fs_button}px;
    font-weight: 600;
}
QPushButton:hover { background-color: $surface3; border-color: $border_strong; }
QPushButton:pressed { background-color: $surface3; }
QPushButton:disabled { color: $faint; background-color: $surface2; border-color: $border; }
QPushButton:focus { border-color: $accent; }
QPushButton[kind="danger"] { background-color: $danger_soft; border-color: $danger_soft; color: $danger; }
QPushButton[kind="danger"]:hover { background-color: $danger; border-color: $danger; color: $on_accent; }

QLineEdit, QPlainTextEdit, QTextEdit {
    background-color: $input_bg;
    color: $text;
    border: 1px solid $border;
    border-radius: 11px;
    padding: 9px 12px;
    selection-background-color: $selection;
    selection-color: $text;
}
QLineEdit:hover, QPlainTextEdit:hover, QTextEdit:hover { border-color: $border_strong; }
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus { border-color: $accent; }
QLineEdit:disabled, QPlainTextEdit:disabled, QTextEdit:disabled { color: $faint; background-color: $surface2; }
QTextEdit#EnglishEditor, QTextEdit#PersianEditor {
    border-radius: 14px;
    padding: 14px 16px;
    font-size: ${fs_editor}px;
}
QTextEdit#PersianEditor {
    font-size: ${fs_editor_fa}px;
    padding: 16px 18px;
}
QTextEdit#PersianEditorSmall { font-size: ${fs_editor_fa}px; }
QLineEdit#SearchField { padding-left: 34px; }

QComboBox {
    background-color: $input_bg;
    color: $text;
    border: 1px solid $border;
    border-radius: 11px;
    padding: 8px 34px 8px 12px;
    min-height: 20px;
    font-size: ${fs_button}px;
    font-weight: 500;
}
QComboBox:hover { border-color: $border_strong; }
QComboBox:focus { border-color: $accent; }
QComboBox:disabled { color: $faint; background-color: $surface2; }
QComboBox::drop-down { border: none; background: transparent; width: 30px; }
QComboBox[fex="true"]::down-arrow { image: none; width: 0; height: 0; }
QComboBox[fex="true"]::drop-down { width: 30px; }
QComboBox QAbstractItemView {
    background-color: $surface;
    color: $text;
    border: 1px solid $border_strong;
    border-radius: 10px;
    padding: 6px;
    outline: 0;
    selection-background-color: $accent_soft;
    selection-color: $text;
}
QComboBox QAbstractItemView::item { padding: 7px 10px; min-height: 24px; border-radius: 8px; }
QComboBox QAbstractItemView::item:hover { background-color: $surface2; }
QComboBox QAbstractItemView::item:selected { background-color: $accent_soft; color: $text; }

QSpinBox, QDoubleSpinBox {
    background-color: $input_bg;
    color: $text;
    border: 1px solid $border;
    border-radius: 11px;
    padding: 8px 26px 8px 12px;
    min-height: 20px;
    font-size: ${fs_button}px;
    selection-background-color: $selection;
}
QSpinBox:hover, QDoubleSpinBox:hover { border-color: $border_strong; }
QSpinBox:focus, QDoubleSpinBox:focus { border-color: $accent; }
QSpinBox:disabled, QDoubleSpinBox:disabled { color: $faint; background-color: $surface2; }
QSpinBox::up-button, QSpinBox::down-button,
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {
    subcontrol-origin: border;
    width: 24px;
    background: transparent;
    border: none;
}
QSpinBox::up-button, QDoubleSpinBox::up-button { subcontrol-position: top right; margin-top: 4px; }
QSpinBox::down-button, QDoubleSpinBox::down-button { subcontrol-position: bottom right; margin-bottom: 4px; }
QSpinBox::up-button:hover, QSpinBox::down-button:hover,
QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover { background-color: $surface3; border-radius: 6px; }
QSpinBox[fex="true"]::up-arrow, QSpinBox[fex="true"]::down-arrow,
QDoubleSpinBox[fex="true"]::up-arrow, QDoubleSpinBox[fex="true"]::down-arrow {
    image: none; width: 0; height: 0;
}

QSlider { min-height: 22px; background: transparent; }
QSlider::groove:horizontal { height: 6px; background-color: $surface3; border-radius: 3px; }
QSlider::sub-page:horizontal { background-color: $accent; border-radius: 3px; }
QSlider::add-page:horizontal { background-color: $surface3; border-radius: 3px; }
QSlider::handle:horizontal {
    width: 16px;
    height: 16px;
    margin: -5px 0;
    border-radius: 8px;
    background-color: $surface;
    border: 4px solid $accent;
}
QSlider::handle:horizontal:hover { border-color: $accent_hover; }
QSlider::handle:horizontal:disabled { border-color: $faint; }

QScrollBar:vertical { background: transparent; width: 10px; margin: 3px 2px 3px 2px; }
QScrollBar::handle:vertical { background-color: $scrollbar; border-radius: 3px; min-height: 34px; }
QScrollBar::handle:vertical:hover { background-color: $scrollbar_hover; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; background: none; border: none; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px 3px 2px 3px; }
QScrollBar::handle:horizontal { background-color: $scrollbar; border-radius: 3px; min-width: 34px; }
QScrollBar::handle:horizontal:hover { background-color: $scrollbar_hover; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; background: none; border: none; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }

QTableWidget, QTableView {
    background-color: transparent;
    alternate-background-color: transparent;
    border: none;
    gridline-color: $border;
    color: $text;
    outline: 0;
    selection-background-color: $accent_soft;
    selection-color: $text;
    font-size: ${fs_body}px;
}
QTableWidget::item, QTableView::item {
    padding: 9px 10px;
    border: none;
    border-bottom: 1px solid $border;
    color: $text;
}
QTableWidget::item:hover, QTableView::item:hover { background-color: $surface2; }
QTableWidget::item:selected, QTableView::item:selected { background-color: $accent_soft; color: $text; }
QHeaderView { background-color: transparent; border: none; }
QHeaderView::section {
    background-color: transparent;
    color: $muted;
    border: none;
    border-bottom: 1px solid $border_strong;
    padding: 9px 10px;
    font-size: ${fs_caption}px;
    font-weight: 600;
    text-align: left;
}
QTableCornerButton::section { background-color: transparent; border: none; }

QListWidget { background: transparent; border: none; outline: 0; color: $text; }
QListWidget::item { border-radius: 10px; padding: 8px 10px; }
QListWidget::item:selected { background-color: $accent_soft; color: $text; }
QListWidget::item:hover { background-color: $surface2; }

QMenu {
    background-color: $surface;
    color: $text;
    border: 1px solid $border_strong;
    border-radius: 10px;
    padding: 6px;
}
QMenu::item { padding: 7px 22px 7px 12px; border-radius: 7px; }
QMenu::item:selected { background-color: $accent_soft; }
QMenu::item:disabled { color: $faint; }
QMenu::separator { height: 1px; background: $border; margin: 5px 8px; }

QToolTip {
    background-color: $surface2;
    color: $text;
    border: 1px solid $border_strong;
    padding: 6px 9px;
    font-size: ${fs_caption}px;
}

QMessageBox { background-color: $bg; }
QMessageBox QLabel { color: $text; font-size: ${fs_body}px; }
QMessageBox QPushButton { min-width: 84px; padding: 8px 16px; }

QDialog#FexDialog { background-color: $bg; }
QFileDialog { background-color: $bg; }
QFileDialog QWidget { color: $text; }
QFileDialog QLineEdit, QFileDialog QComboBox, QFileDialog QSpinBox { background-color: $input_bg; }

QSplitter::handle { background: transparent; }

QProgressBar {
    background-color: $surface3;
    border: none;
    border-radius: 4px;
    height: 8px;
    text-align: center;
    color: $muted;
}
QProgressBar::chunk { background-color: $accent; border-radius: 4px; }

QCheckBox { color: $text; spacing: 8px; }
QCheckBox::indicator {
    width: 18px; height: 18px; border-radius: 5px;
    border: 1px solid $border_strong; background-color: $input_bg;
}
QCheckBox::indicator:hover { border-color: $accent; }
QCheckBox::indicator:checked {
    image: url("$check_icon");
    background-color: $accent;
    border-color: $accent;
}

QPushButton[kind="primary"] {
    background-color: $accent;
    color: $on_accent;
    border-color: $accent;
}
QPushButton[kind="primary"]:hover { background-color: $accent_hover; border-color: $accent_hover; }
QPushButton[kind="primary"]:pressed { background-color: $accent_pressed; }
QPushButton[kind="primary"]:disabled { background-color: $surface3; border-color: $surface3; color: $faint; }
QPushButton[kind="ghost"] { background-color: transparent; border-color: transparent; color: $muted; }
QPushButton[kind="ghost"]:hover { background-color: $surface2; border-color: transparent; color: $text; }

QFrame#TopBar { background: transparent; border: 0; border-bottom: 1px solid $border; }
QFrame#SettingRow { background: transparent; border: 0; border-bottom: 1px solid $border; }
QFrame#SettingRow QLabel[role="body"] { font-weight: 600; }
QFrame#SettingRow QLabel[role="caption"] { padding-top: 1px; }
QScrollArea#PageScroll { background: transparent; border: 0; }
QScrollArea#PageScroll > QWidget > QWidget { background: transparent; }
QTextEdit#ReadOnlyText { background-color: $surface2; border-color: $border; }
QTextEdit#CodeEditor, QPlainTextEdit#CodeEditor {
    font-family: "DejaVu Sans Mono", "JetBrains Mono", "Liberation Mono", monospace;
    font-size: ${fs_small}px;
}
QLineEdit#TokenField { letter-spacing: 1.5px; }
QTextEdit#PersianInput { font-size: ${fs_editor_fa}px; }
QLabel#EmptyTitle { font-size: ${fs_h3}px; font-weight: 600; color: $text; }
QLabel#EmptyHint { font-size: ${fs_small}px; color: $muted; }
QWidget#ToastLayer { background: transparent; }
QFrame#Toast { background-color: $surface; }
QFrame#DialogFooter { background: transparent; border: 0; }
QDialog#FexDialog QLabel[role="h2"] { padding-bottom: 2px; }
"""
)

_CHECK_PLACEHOLDER = ""


def _check_icon_path() -> str:
    """Absolute path to the white check mark used inside checkboxes."""
    try:
        from fex.core.paths import resource_dir

        path = resource_dir() / "icons" / "check-white.png"
        if path.is_file():
            return path.as_posix()
    except Exception:
        pass
    return ""


def build_qss(tokens: Tokens, font_scale: float = 1.0) -> str:
    values = tokens.qss_vars()
    for name, size in font_sizes(font_scale).items():
        values[f"fs_{name}"] = str(size)
    values["check_icon"] = _check_icon_path()
    return _QSS.safe_substitute(values)
