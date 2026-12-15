"""Dark theme: palette + style sheet."""

from PySide6 import QtGui

STYLE = """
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
QMenu::icon { padding-left: 6px; }
QFrame#palette { background: #2a2b2f; border: 1px solid #4a4d55; }
QFrame#palette QLineEdit { padding: 6px 6px; font-size: 11pt; }
QFrame#palette QListWidget { border: none; background: transparent; }
QToolBar#main_toolbar { background: #26272b; border: none; border-bottom: 1px solid #1a1b1e;
                        padding: 3px 6px; spacing: 2px; }
QToolBar::separator { width: 1px; background: #3c3e44; margin: 5px 6px; }
QToolBar QToolButton { padding: 4px 6px; border-radius: 5px; border: 1px solid transparent; }
QToolBar QToolButton:hover { background: #34363c; border-color: #44464d; }
QToolBar QToolButton:pressed, QToolBar QToolButton:checked { background: #3a3d44; }
QToolBar QToolButton:disabled { color: #6c6f76; }
QToolBar QToolButton#tb_add { color: #c9f1d4; font-weight: 600; }
QToolBar QToolButton#tb_add:hover { background: #2c4a35; border-color: #3a6146; }
QToolBar QToolButton#tb_export { background: #2c5d8f; color: white; font-weight: 600;
                                 padding: 4px 12px; }
QToolBar QToolButton#tb_export:hover { background: #3772ad; }
QToolBar QToolButton#tb_export:disabled { background: #33404f; color: #8a96a3; }
QToolButton[popupMode="1"] { padding-right: 16px; }
QTabWidget::pane { border: none; }
QTabBar::tab { padding: 5px 12px; margin-right: 2px; border-bottom: 2px solid transparent;
               color: #b9bcc3; }
QTabBar::tab:selected { color: white; border-bottom: 2px solid #4f8fd8; }
QTabBar::tab:hover { color: white; }
QTreeView, QListWidget { border: 1px solid #303136; border-radius: 4px; }
QTreeView::item, QListWidget::item { padding: 2px 2px; }
QStatusBar { background: #1f2023; }
QLabel#excl { background: #7a1f2b; color: white; padding: 5px 8px; border-radius: 4px; font-weight: 600; }
QLabel#loading { color: #ffb454; font-weight: 600; }
QLabel#hint { color: palette(placeholder-text); font-size: 9pt; }
QLabel#colhead { color: palette(placeholder-text); font-size: 8.5pt; }
QLabel#sechead { color: #8fa3bf; font-size: 8.5pt; font-weight: 700; letter-spacing: 1px; }
QLabel#emptytitle { font-size: 26pt; font-weight: 700; color: #e8eaee; letter-spacing: 4px; }
QLabel#emptysub { font-size: 11pt; color: #8fa3bf; margin-bottom: 6px; }
QFrame#secline { background: palette(mid); border: none; }
QPushButton { padding: 4px 10px; border-radius: 4px; border: 1px solid #44464d;
              background: #323439; }
QPushButton:hover { background: #3a3d44; }
QPushButton:disabled { color: #777; }
QPushButton#btn_pdf_side { background: #2c5d8f; color: white; font-weight: 600;
                           border: none; padding: 4px 10px; }
QPushButton#btn_pdf_side:hover { background: #3772ad; }
QPushButton#btn_pdf_side:disabled { background: #33404f; color: #8a96a3; }
QPushButton#bigbtn { padding: 9px 18px; font-size: 10.5pt; }
QToolButton { padding: 2px 6px; }
QToolButton#btn_sec { color: #ffd75e; font-weight: 600; }
QSplitter::handle { background: palette(window); }
QSplitter::handle:hover { background: palette(mid); }
QLabel#classhead { font-size: 10.5pt; color: #e8eaee; }
QLabel#classmsg { color: #ffb454; font-weight: 600; }
QPushButton#catbtn { padding: 8px 14px; font-size: 10.5pt; font-weight: 600; border: none; }
QPushButton#navbtn { padding: 8px 12px; }
QToolButton#tb_mode { font-weight: 600; padding: 3px 10px; }
QToolButton#tb_mode:checked { background: #2c5d8f; color: white; border-radius: 4px; }
QTreeWidget#explorer::item { padding: 1px 0; }
QLabel#value { font-weight: 600; color: #e8eaee; }
QToolButton#tile { padding: 4px 2px; border: 1px solid #3c3e44; border-radius: 6px;
                   background: #2b2c31; color: #d6d8dd; }
QToolButton#tile:hover { background: #34363c; border-color: #4f8fd8; }
QToolButton#tile:checked { background: #2c5d8f; border-color: #4f8fd8; color: white;
                           font-weight: 600; }
QToolButton#step { padding: 2px 4px; color: #8a8d93; border: none; }
QToolButton#step[done="true"] { color: #9fc9f0; }
QToolButton#step:checked { color: white; font-weight: 700; background: #34557f;
                           border-radius: 4px; }
QLabel#tasktitle { font-size: 11pt; font-weight: 700; color: #e8eaee; margin-top: 4px; }
QLabel#stephint { color: #c9ccd2; font-size: 9pt; background: #2a2f38; border-radius: 4px;
                  padding: 6px 8px; }
QLabel#bigvalue { font-weight: 700; color: #ffffff; font-size: 11pt; }
QToolButton#viewtool { padding: 3px 6px; border-radius: 4px; border: 1px solid transparent; }
QToolButton#viewtool:hover { background: #34363c; border-color: #44464d; }
QToolButton#viewtool:checked { background: #2c5d8f; color: white; border-color: #4f8fd8; }
QToolButton#tb_update { color: #1b1b1b; background: #ffc35c; border-radius: 4px; font-weight: 600; }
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
