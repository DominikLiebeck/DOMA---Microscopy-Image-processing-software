"""Dark theme – same palette and look as DOMA (Fusion style + dark palette + style sheet)."""
from PySide6 import QtGui

ACCENT = "#2c5d8f"

QSS_TEMPLATE = """
QWidget { font-size: 10pt; }
QMainWindow::separator { width: 1px; background: palette(mid); }
QMenuBar { background: #1f2023; padding: 2px 4px; }
QMenuBar::item { padding: 4px 10px; border-radius: 4px; }
QMenuBar::item:selected { background: #34363c; }
QMenu { background: #2a2b2f; border: 1px solid #3c3e44; padding: 4px; }
QMenu::item { padding: 5px 26px 5px 10px; border-radius: 4px; }
QMenu::item:selected { background: #34557f; }
QMenu::item:disabled { color: #6c6f76; }
QMenu::separator { height: 1px; background: #3c3e44; margin: 4px 6px; }
QToolBar { background: #26272b; border: none; border-bottom: 1px solid #1a1b1e; padding: 3px 6px; spacing: 2px; }
QToolBar::separator { width: 1px; background: #3c3e44; margin: 5px 6px; }
QToolBar QToolButton { padding: 4px 8px; border-radius: 5px; border: 1px solid transparent; }
QToolBar QToolButton:hover { background: #34363c; border-color: #44464d; }
QToolBar QToolButton:pressed, QToolBar QToolButton:checked { background: #3a3d44; }
QToolBar QToolButton:disabled { color: #6c6f76; }
QToolBar QLabel { color: #8fa3bf; padding-left: 6px; }
QDockWidget::title { background: #26272b; padding: 5px 8px; border-bottom: 1px solid #1a1b1e;
                     color: #8fa3bf; font-weight: 700; }
QTabWidget::pane { border: none; }
QTabBar::tab { padding: 6px 14px; margin-right: 2px; border-bottom: 2px solid transparent; color: #b9bcc3; }
QTabBar::tab:selected { color: white; border-bottom: 2px solid #4f8fd8; }
QTabBar::tab:hover { color: white; }
QGroupBox { border: 1px solid #303136; border-radius: 5px; margin-top: 14px; padding: 8px 6px 6px 6px; }
QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 4px; color: #8fa3bf;
                   font-size: 8.5pt; font-weight: 700; letter-spacing: 1px; }
QTreeView, QListWidget { border: 1px solid #303136; border-radius: 4px; }
QTreeView::item, QListWidget::item { padding: 3px 2px; }
QTableView { border: 1px solid #303136; gridline-color: #303136; }
QHeaderView::section { background: #2a2b2f; color: #c9ccd2; border: none; border-right: 1px solid #1f2023;
                       border-bottom: 1px solid #1f2023; padding: 4px 6px; font-weight: 600; }
QTableCornerButton::section { background: #2a2b2f; border: none; }
QStatusBar { background: #1f2023; }
QLabel#hint { color: palette(placeholder-text); font-size: 9pt; }
QLabel#h2 { font-size: 10.5pt; font-weight: 600; color: #e8eaee; }
QPushButton { padding: 4px 10px; border-radius: 4px; border: 1px solid #44464d; background: #323439; }
QPushButton:hover { background: #3a3d44; }
QPushButton:disabled { color: #777; }
QPushButton#primary { background: #2c5d8f; color: white; font-weight: 600; border: none; padding: 4px 12px; }
QPushButton#primary:hover { background: #3772ad; }
QToolButton { padding: 2px 6px; }
QSplitter::handle { background: palette(window); }
QSplitter::handle:hover { background: palette(mid); }
QScrollArea { border: none; }
QToolButton#tb_update { color: #1b1b1b; background: #ffc35c; border-radius: 4px; font-weight: 600; padding: 2px 10px; }
QFrame#banner { background: #24344a; border: 1px solid #34557f; border-radius: 6px; }
QFrame#banner QLabel { color: #d6e2f3; }
QLabel#bannerIcon { color: #6aa8ff; font-size: 14pt; font-weight: 700; padding-right: 4px; }
QPushButton#dropzone { border: 2px dashed #4f8fd8; border-radius: 10px; background: #1f2a38; color: #b9d3f5;
                       font-size: 11pt; font-weight: 600; }
QPushButton#dropzone:hover { background: #26354a; }
QListWidget#nav { border: none; background: transparent; }
QListWidget#nav::item { padding: 4px 6px; border-radius: 5px; }
QListWidget#nav::item:selected { background: #2c5d8f; color: white; }
QListWidget#nav::item:hover:!selected { background: #34363c; }
QToolTip { color: #e6e6e6; background: #2f3035; border: 1px solid #4a4c52; padding: 4px; }
"""


def dark_palette():
    p = QtGui.QPalette()
    c = QtGui.QColor
    roles = {QtGui.QPalette.Window: c(37, 38, 41), QtGui.QPalette.WindowText: c(225, 225, 225),
             QtGui.QPalette.Base: c(28, 29, 32), QtGui.QPalette.AlternateBase: c(44, 45, 49),
             QtGui.QPalette.ToolTipBase: c(50, 50, 55), QtGui.QPalette.ToolTipText: c(230, 230, 230),
             QtGui.QPalette.Text: c(225, 225, 225), QtGui.QPalette.Button: c(50, 52, 56),
             QtGui.QPalette.ButtonText: c(225, 225, 225), QtGui.QPalette.Highlight: c(52, 110, 180),
             QtGui.QPalette.HighlightedText: c(255, 255, 255), QtGui.QPalette.Mid: c(70, 72, 78),
             QtGui.QPalette.Midlight: c(62, 64, 70), QtGui.QPalette.PlaceholderText: c(140, 140, 140),
             QtGui.QPalette.Link: c(110, 170, 240)}
    for r, col in roles.items():
        p.setColor(r, col)
    for r in (QtGui.QPalette.Text, QtGui.QPalette.ButtonText, QtGui.QPalette.WindowText):
        p.setColor(QtGui.QPalette.Disabled, r, c(120, 120, 120))
    return p


def qss(asset_dir=None) -> str:
    return QSS_TEMPLATE
