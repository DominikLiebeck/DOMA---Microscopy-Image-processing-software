"""Application entry point."""
from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path

from . import APP_ID, APP_NAME, APP_VERSION


def resource(name):
    """PLATO's pictures: assets/plato inside DOMA, assets in a PLATO folder of its own."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    p = base / "assets" / "plato" / name
    return p if p.parent.is_dir() else base / "assets" / name


def selftest():
    """Headless check used by the installer: parse a synthetic export, compute everything, draw graphs."""
    import tempfile

    import matplotlib
    matplotlib.use("Agg")
    import numpy as np
    import pandas as pd
    from matplotlib.figure import Figure

    from . import plotting
    from .export import export_excel
    from .model import Project

    rng = np.random.default_rng(0)
    rows = [["", "", "Ch 1", "Ch 1", "Ch 1", "Ch 1"], ["Section", "Target", "DxA - Levels x µm2", "Area - µm2",
                                                      "Object size", "Count"]]
    for r in "AB":
        for c in range(1, 4):
            for f in range(1, 4):
                for t in range(1, rng.integers(2, 6)):
                    a = float(rng.integers(50000, 400000))
                    rows.append([f"{r} - {c} (fld {f})", t, a * 9000, a, a, 1])
    tmp = Path(tempfile.mkdtemp())
    src = tmp / "R1_test.csv"
    pd.DataFrame(rows).to_csv(src, index=False, header=False, sep="\t")
    p = Project()
    d = p.add_file(src, name="R1")
    p.assign(d, [w for w in d.imaged_wells if w[0] == "A"], "WT")
    p.assign(d, [w for w in d.imaged_wells if w[0] == "B"], "KO")
    p.control = "WT"
    m = p.default_measure()
    assert p.summary("Groups per data set", m, ["N", "Median"]).shape[0] == 2
    for t in plotting.GRAPH_TYPES:
        plotting.render(Figure(), p, m, {"type": t, "sig_test": "auto"})
    export_excel(p, tmp / "out.xlsx", m)
    p.save(tmp / "t.plato")
    Project.load(tmp / "t.plato")
    from PySide6 import QtWidgets  # noqa: F401  (Qt plugins present)
    if sys.stdout:
        print("selftest ok")
    return 0


def selftest_gui():
    """Used by the installer on the built PLATO.exe: Qt platform plugin, style and main window load."""
    from PySide6 import QtWidgets
    app = QtWidgets.QApplication(sys.argv[:1])
    app.setOrganizationName(APP_ID + "_selftest")
    from .ui.mainwindow import MainWindow
    w = MainWindow([])
    w.graph.ensure()                       # loads matplotlib + graph panel
    w.dirty = False
    w.close()
    selftest()
    return 0


def _log_path():
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    p = Path(base) / APP_ID / "plato.log"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _show_fatal(msg):
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, msg[-3000:], f"{APP_NAME} - start failed", 0x10)
            return
        except Exception:
            pass
    sys.stderr.write(msg)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--selftest-gui" in argv:
        try:
            return selftest_gui()
        except Exception:
            try:
                Path(_log_path()).with_name("selftest_error.log").write_text(traceback.format_exc(), encoding="utf-8")
            except Exception:
                pass
            return 3
    if "--selftest" in argv:
        return selftest()
    # windowed builds have no console: send output and hard crashes (faulthandler) to a log file
    log = None
    try:
        log = open(_log_path(), "w", encoding="utf-8", buffering=1)
        if sys.stdout is None or getattr(sys, "frozen", False):
            sys.stdout = log
        if sys.stderr is None or getattr(sys, "frozen", False):
            sys.stderr = log
        import faulthandler
        faulthandler.enable(file=log)
        import platform
        log.write(f"{APP_NAME} {APP_VERSION} | Python {platform.python_version()} | {platform.platform()} | "
                  f"frozen={getattr(sys, 'frozen', False)}\n")
    except Exception:
        pass
    try:
        return _run(argv)
    except BaseException as e:
        if isinstance(e, SystemExit):
            raise
        msg = "".join(traceback.format_exception(type(e), e, e.__traceback__))
        if log:
            log.write(msg)
        _show_fatal(f"PLATO could not start:\n\n{msg}\n\nLog: {_log_path()}")
        return 1


def _run(argv):
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(f"Liebeck.{APP_ID}.{APP_VERSION}")
        except Exception:
            pass
    import time
    t0 = time.perf_counter()

    def tick(what):
        print(f"{time.perf_counter() - t0:6.2f} s  {what}", flush=True)

    from PySide6 import QtCore, QtGui, QtWidgets
    tick("Qt loaded")

    QtWidgets.QApplication.setHighDpiScaleFactorRoundingPolicy(
        QtCore.Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QtWidgets.QApplication(sys.argv[:1])
    app.setOrganizationName(APP_ID)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setStyle("Fusion")
    from .ui.style import dark_palette, qss
    app.setPalette(dark_palette())
    app.setStyleSheet(qss(resource("x").parent))
    ico = resource("plato.ico")
    if ico.exists():
        app.setWindowIcon(QtGui.QIcon(str(ico)))
    splash = _splash(QtCore, QtGui, QtWidgets)
    tick("splash shown")

    def excepthook(t, v, tb):
        msg = "".join(traceback.format_exception(t, v, tb))
        sys.stderr.write(msg)
        try:
            QtWidgets.QMessageBox.critical(None, APP_NAME, f"Unexpected error:\n\n{v}\n\n"
                                           "The program keeps running. Details:\n" + msg[-1500:])
        except Exception:
            pass
    sys.excepthook = excepthook

    from .ui.mainwindow import MainWindow
    tick("modules loaded")
    files = [a for a in argv if not a.startswith("--")]
    w = MainWindow(files)
    w.show()
    splash.finish(w)
    tick("main window shown")
    return app.exec()


def _splash(QtCore, QtGui, QtWidgets):
    """Small start screen, shown before the heavy libraries are loaded."""
    W, H = 420, 210
    ratio = QtWidgets.QApplication.primaryScreen().devicePixelRatio() if QtWidgets.QApplication.primaryScreen() else 1
    pm = QtGui.QPixmap(int(W * ratio), int(H * ratio))
    pm.setDevicePixelRatio(ratio)
    pm.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(pm)
    p.setRenderHint(QtGui.QPainter.Antialiasing)
    p.setBrush(QtGui.QColor(37, 38, 41))
    p.setPen(QtGui.QPen(QtGui.QColor("#3c3e44"), 1))
    p.drawRoundedRect(QtCore.QRectF(0.5, 0.5, W - 1, H - 1), 12, 12)
    cols = ["#3B6FB6", "#E07B39", "#4C9A5B", "#C8443F"]
    for j in range(3):
        for i in range(4):
            c = QtGui.QColor(cols[(i + j) % 4] if (i + j) % 3 else "#4a4c52")
            p.setBrush(c)
            p.setPen(QtCore.Qt.NoPen)
            p.drawEllipse(QtCore.QRectF(34 + i * 30, 52 + j * 30, 22, 22))
    f = QtGui.QFont(QtWidgets.QApplication.font())      # system UI font: no slow font lookup
    f.setPointSize(26)
    f.setBold(True)
    p.setFont(f)
    p.setPen(QtGui.QColor("#e8eaee"))
    p.drawText(QtCore.QRectF(170, 46, 240, 44), QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, APP_NAME)
    f = QtGui.QFont(QtWidgets.QApplication.font())
    f.setPointSize(10)
    p.setFont(f)
    p.setPen(QtGui.QColor("#8fa3bf"))
    p.drawText(QtCore.QRectF(172, 92, 240, 22), QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, "Plate Analysis Tool")
    p.setPen(QtGui.QColor("#8c8c8c"))
    p.drawText(QtCore.QRectF(172, 114, 240, 22), QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
               f"Version {APP_VERSION}  ·  loading …")
    p.end()
    sp = QtWidgets.QSplashScreen(pm, QtCore.Qt.WindowStaysOnTopHint)
    sp.show()
    QtWidgets.QApplication.processEvents()
    return sp
