"""PLATO - Plate Analysis Tool for InCell Developer object measurements (part of DOMA)."""
APP_NAME = "PLATO"
APP_FULL_NAME = "PLATO - Plate Analysis Tool"
APP_VERSION = "1.1.1"
APP_ID = "PLATO"
PROJECT_EXT = ".plato"


def qsettings():
    """PLATO's own settings (also when it runs inside DOMA)."""
    from PySide6 import QtCore
    return QtCore.QSettings(APP_ID, APP_NAME)
