"""Program start: command line, Qt application, main window."""

import argparse
import os
import sys
from pathlib import Path

from . import APP_ID, APP_NAME, APP_VERSION, ORG_NAME


def parse_args(argv=None):
    ap = argparse.ArgumentParser(prog=APP_NAME, description=APP_NAME)
    ap.add_argument("inputs", nargs="*", help="ND2 files, folders or a figure_session.json")
    ap.add_argument("--out", default=None,
                    help="output folder (default: Output/<project name> in the DOMA folder)")
    ap.add_argument("--bf-channel", type=int, default=None, help="index of the brightfield channel")
    ap.add_argument("--workers", type=int, default=max(1, min(4, (os.cpu_count() or 2) - 1)),
                    help="CPU threads for the PDF export")
    ap.add_argument("--fresh", action="store_true",
                    help="ignore an existing project in the output folder")
    ap.add_argument("--no-restore", action="store_true",
                    help="start empty instead of reopening the last project")
    ap.add_argument("--selftest", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--version", action="version", version=f"{APP_NAME} {APP_VERSION}")
    # options of earlier versions (accepted, now set inside the program)
    for opt in ("--landscape", "--pdf-smooth", "--scalebar-all", "--save-crops"):
        ap.add_argument(opt, action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--rows-per-page", type=int, default=0, help=argparse.SUPPRESS)
    return ap.parse_args(argv)


def selftest():
    """Checks that all parts work (used to verify the installed / packaged program)."""
    import tempfile
    import threading
    import numpy as np
    import nd2           # noqa: F401
    import nd2._readers  # noqa: F401
    import dask.array    # noqa: F401
    import resource_backed_dask_array  # noqa: F401   (used by nd2 for lazy reading)
    assert hasattr(nd2, "ND2File")
    import tifffile      # noqa: F401
    import readlif.reader  # noqa: F401
    import czifile       # noqa: F401
    import imagecodecs   # noqa: F401
    from PySide6 import QtWidgets
    from . import core
    from .icons import app_icon, icon
    from .readers import SeriesInfo
    from . import exporter, explorer, classify, export_dialog, analyze, preview, view3d, tables, decon_dialog, classify_report, contacts, palette  # noqa: F401
    from . import samples, plate, counting, graphs, tour, guide, labstore, labbook, slides  # noqa: F401
    from . import lbmode, entries, platolink, crashlog, elab, helptips, helptexts, chcolors, analysis3d  # noqa: F401
    from . import annotate, projlib, projlib_ui, legal, sections, layout, pptx_export  # noqa: F401
    from . import metaview, clips  # noqa: F401
    import pptx          # noqa: F401   (PowerPoint export, needs its bundled template)
    # PLATO (IN Cell plate analysis, part of DOMA): import, statistics, graphs, Excel
    import plato.ui.mainwindow  # noqa: F401
    from plato.main import selftest as plato_selftest
    plato_selftest()
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg  # noqa: F401
    from . import analysis
    import scipy.ndimage  # noqa: F401
    import scipy.stats  # noqa: F401

    class FakeReader:
        def __init__(self, path):
            self.path = Path(path)
            self.stem = self.path.stem
            self.n_series, self.n_z, self.n_ch, self.h, self.w = 1, 3, 3, 256, 256
            self.vx = self.vy = 0.1
            self.lock = threading.RLock()

        def series(self, p):
            return SeriesInfo(n_z=3, n_ch=3, h=256, w=256, dtype=np.dtype(np.uint16),
                              names=["DAPI", "A", "B"], vx=0.1, vy=0.1)

        def get_plane(self, p, z, t=0):
            yy, xx = np.mgrid[0:256, 0:256]
            return np.stack([((np.sin(xx / (9 + c)) + 1) * 1000 + z).astype(np.uint16)
                             for c in range(3)])

    pool = core.ReaderPool()
    pool.reader_cls = FakeReader
    spec = dict(file="selftest.nd2", series=0, z_mode="mip", z=1, zmin=0, zmax=2,
                ranges=[[0, 2000]] * 3, colors=[[1, 0, 0], [0, 1, 0], [0, 0.4, 1]],
                comp=[True] * 3, single=[False, True, True], names=["DAPI", "A", "B"],
                roi={"cx": 128, "cy": 128, "side_um": 10}, px_um=0.1, caption="Self test",
                scalebar={"on": True, "um": 2, "pos": "lr", "color": "white"},
                title_color=True, comp_title="Merge",
                annots=[{"type": t, "pts": [[90, 90], [120, 125]], "color": "yellow",
                         "size": 1.0, "dash": t == "rect", "on": "all", "text": "*"}
                        for t in ("arrow", "head", "line", "rect", "ellipse", "text")],
                zoom={"cx": 120, "cy": 120, "side_um": 3, "color": "yellow", "box": "merge"})
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "selftest.pdf"
        core.build_pdf([{"_section": "Control"}, spec, spec], pool, out, title="Self test",
                       min_dpi=600, crops_dir=Path(d) / "crops")
        assert out.stat().st_size > 1000, "PDF too small"
        assert len(list((Path(d) / "crops" / "01_Control").glob("*.tif"))) == 2, \
            "TIFF crops missing (one folder per section)"
        from .readers import open_image as _oi
        _c = sorted((Path(d) / "crops" / "01_Control").glob("*.tif"))[0]
        _cr = _oi(_c)
        try:
            _ci = _cr.series(0)
        finally:
            _cr.close()                     # Windows: an open file cannot be deleted
        assert not _ci.names[0].startswith("Channel "), "crop lost its channel names"
        # PowerPoint: same pages, editable (pictures, texts, grouped scale bar / annotations)
        ppt = Path(d) / "selftest.pptx"
        pptx_export.build_pptx([{"_section": "Control"}, spec, spec], pool, ppt,
                               slide_format="16:9", title="Self test")
        from pptx import Presentation
        prs = Presentation(str(ppt))
        assert len(prs.slides) == 1 and len(prs.slides[0].shapes) > 8, "PowerPoint export"
        # free layout: auto arrangement like the PDF, exported as PDF and PowerPoint
        srcs = layout.PanelSources()
        sp2 = dict(spec, uid=1)
        rendered = layout.render_sources([sp2], pool, None, None)
        for pn in rendered[0]:
            pn["scalebar_spec"] = layout._sb_spec(sp2, pn)
        srcs.set([sp2], rendered)
        lay = layout.default_layout()
        lay["items"] = layout.auto_arrange([sp2], srcs, lay)
        assert sum(it["type"] == "panel" for it in lay["items"]) == 4, "layout panels"
        layout.export_layout(lay, srcs, "pdf", Path(d) / "layout.pdf", {})
        layout.export_layout(lay, srcs, "pptx", Path(d) / "layout.pptx", {})
        assert (Path(d) / "layout.pdf").stat().st_size > 1000, "layout PDF"
        assert len(Presentation(str(Path(d) / "layout.pptx")).slides) == 1, "layout PowerPoint"
        # microscope type / metadata tree of a file without such metadata
        import tifffile
        tp = Path(d) / "meta.tif"
        tifffile.imwrite(str(tp), np.zeros((2, 16, 16), np.uint16), imagej=True,
                         metadata={"axes": "CYX"})
        from .readers import TIFFReader, nd2_technique, summarize_techniques
        tr = TIFFReader(tp)
        assert not tr.acquisition(0)["known"] and "TIFF tags (first page)" in tr.metadata_tree(0)
        tr.close()
        # clips: Z fly-through with stamp and scale bar, as GIF and MP4 (bundled ffmpeg)
        rd = pool.get(spec["file"])
        mk = clips.ClipMaker(rd, spec, rd.series(0), None,
                             {"axis": "z", "start": 0, "end": 2, "step": 1, "content": "row",
                              "stamp": True, "scalebar": True, "scale": 2, "title": "Test",
                              "corner": "tl", "font_pct": 6, "color": "white"})
        fr = mk.render(1)
        assert fr.ndim == 3 and fr.shape[2] == 3, "clip frame"
        clips.write_clip(mk, Path(d) / "clip.gif", "gif", 5)
        clips.write_clip(mk, Path(d) / "clip.mp4", "mp4", 5)
        assert (Path(d) / "clip.mp4").stat().st_size > 1000, "MP4 clip"
        assert clips.fmt_time(95, "mm:ss") == "01:35" and clips.fmt_time(5400, "h", 1) == "1.5 h"
        assert summarize_techniques([nd2_technique(["fluorescence", "spinningDiskConfocal"]),
                                     nd2_technique(["brightfield"])])["technique"] == "spinning"
        files = exporter.export_image(FakeReader("selftest.nd2"), 0, exporter.ExportSpec("mip"),
                                      Path(d) / "tif")
        assert files and tifffile.imread(files[0]).shape[-2:] == (256, 256), "TIFF export"
    # analysis: known colocalization / mask results on a synthetic image
    rng = np.random.default_rng(0)
    yy, xx = np.mgrid[0:200, 0:200]
    cells = (xx - 60) ** 2 + (yy - 60) ** 2 < 30 ** 2
    a = rng.normal(100, 10, (200, 200))
    a[cells] += 1000
    b = a * 0.8 + rng.normal(0, 10, (200, 200))
    r = analysis.colocalization(a, b)
    assert r["pearson"] > 0.99 and r["manders_m1"] > 0.95, f"colocalization {r}"
    m, _ = analysis.make_mask(a, "otsu")
    assert abs(int(m.sum()) - int(cells.sum())) < 60, "mask"
    lab, n = analysis.label_objects(m)
    assert n == 1, "objects"
    from . import updater
    assert updater.check()["status"] in ("source", "unknown", "missing", "current", "update")
    ok, err = view3d.gl_available()
    assert ok, f"OpenGL: {err}"
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    assert not app_icon().isNull() and not icon("export_pdf").isNull()
    f = Path(tempfile.mkdtemp()) / "t.csv"
    f.write_text("Sample;Area\nA;1,5\nB;2,5\n", encoding="utf-8")
    cols, rows = tables.read_csv(f)
    tm = tables.TableModel()
    tm.set_table(cols, rows)
    assert cols == ["Sample", "Area"] and tm.is_numeric(1) and tm.num[1][1] == 2.5, "tables"
    # counting over time + plate plan
    yy, xx = np.mgrid[0:64, 0:64]
    spots = sum(1000 * np.exp(-((yy - y) ** 2 + (xx - x) ** 2) / 8.0) for y, x in ((16, 16), (40, 44)))
    res = counting.detect(np.stack([spots + 50, spots * 0 + 50]).astype(np.float32),
                          dict(counting.DEFAULTS), 0.5)
    assert res["n"] == 2, "counting"
    mp = plate.quick_fill_map(["A01", "A02", "B01"], ["x", "y"], "rows")
    assert mp == {"A01": "x", "A02": "x", "B01": "y"}, "plate"
    assert samples.parse_well("Well B03_0001") == "B03" and samples.parse_time("P1_48hpi") == 48
    from . import deconv
    psf = deconv.model_psf((5, 15, 15), 0.1, 0.3, deconv.Optics("confocal"), 520, 488)
    g = rng.poisson(100, (4, 32, 32)).astype(np.float32)
    res, _ = deconv.deconvolve(g, psf, deconv.Params("rltv", 2), 100.0)
    assert res.shape == g.shape and np.isfinite(res).all() and abs(psf.sum() - 1) < 1e-4, "decon"
    from . import contacts, palette
    img = rng.poisson(50, (40, 40)).astype(np.uint16)
    img[10:20, 10:20] += 1000
    m, _ = contacts.ij_mask(img, "Otsu")
    assert 90 <= m.sum() <= 110, "ij threshold"
    assert contacts.subtract_background(img, 5, 16).shape == img.shape, "rolling ball"
    cres = contacts.analyze(img, img, "Otsu", "Huang", 0, 1.0, (0.3, 0.1, 0.1))
    crow, _ = contacts.quantify(cres["mask_a"], cres["mask_b"], None, 3, cres["unit"])
    assert crow["n_contact_sites"] == 1, "contact sites"
    assert palette.norm("\u00dcberlappung") == palette.norm("uberlappung"), "palette"
    from . import macapp, sysutil
    assert "pt" in sysutil.scale_style("QWidget { font-size: 10pt; }"), "style"
    assert macapp.info_plist("1")["CFBundleIdentifier"] == macapp.BUNDLE_ID, "mac bundle"
    from . import classify3d as c3d
    pl = (np.arange(3 * 8 * 8, dtype=np.uint16).reshape(3, 8, 8))
    red = c3d.reduce_planes(pl, 2)
    assert red.shape == (3, 4, 4) and red.dtype == np.uint16 and red[0, 0, 0] == 4, "3D reduce"
    assert [g[2] for g in c3d.channel_groups(5)] == [4, 1], "3D channel groups"
    assert c3d.reduction(2048, 1024, 512) == 4 and c3d.reduction(300, 300, 0, 256) == 2, "3D size"
    vl = c3d.VolumeLoader(pool)
    vl._want = ("selftest.nd2", 0, 0)
    vr = vl._load(vl._want, vl._gen)
    assert vr["dims"] == (256, 256, 3) and vr["comps"] == [4] and vr["mip"].shape == (3, 256, 256)
    assert vr["groups"][0].max() >= 32768, "3D: data use the 16-bit range"
    from .readers import _czi_channel_meta
    from .chcolors import auto_colors, BLUE, RED
    xml = ('<Dimensions><Channels><Channel Id="Channel:0" Name="ChS1-T1"></Channel>'
           '<Channel Id="Channel:1" Name="Ch2-T2"></Channel></Channels></Dimensions>'
           '<DisplaySetting><Channels><Channel Id="Channel:1" Name="Ch2-T2"><DyeName>DAPI'
           '</DyeName><Color>#FF0000FF</Color></Channel><Channel Id="Channel:0" Name="ChS1-T1">'
           '<DyeName>AF568</DyeName><Color>#FFFF0000</Color></Channel></Channels>'
           '</DisplaySetting>')
    cm = _czi_channel_meta(xml)
    assert [i for i, _s in auto_colors(["ChS1-T1", "Ch2-T2"], cm)] == [RED, BLUE], "CZI colours"
    print("SELFTEST OK")
    return 0


def _migrate_settings():
    """First start under the current name: take over settings of the previous names
    (old organisation name, ND2 Figure Builder 2 / ND2 Figure Builder) and remove
    the old entries."""
    from PySide6 import QtCore
    from . import APP_ID, LEGACY_APP_IDS, LEGACY_ORG_NAMES, ORG_NAME
    new = QtCore.QSettings(ORG_NAME, APP_ID)
    have = bool(new.allKeys())
    for org in (ORG_NAME,) + tuple(LEGACY_ORG_NAMES):
        for app_id in (APP_ID,) + tuple(LEGACY_APP_IDS):
            if (org, app_id) == (ORG_NAME, APP_ID):
                continue
            old = QtCore.QSettings(org, app_id)
            keys = old.allKeys()
            if not keys:
                continue
            if not have:
                for k in keys:
                    new.setValue(k, old.value(k))
                new.setValue("migrated_from", f"{org}/{app_id}")
                new.sync()
                have = True
            if org in LEGACY_ORG_NAMES and app_id == APP_ID:     # DOMA's old entry disappears
                old.clear()
                old.sync()
                _remove_registry_key(org, app_id)


def _remove_registry_key(org, app_id):
    if os.name != "nt":
        return
    try:
        import winreg
        for sub in (f"Software\\{org}\\{app_id}", f"Software\\{org}"):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)     # only when empty
            except OSError:
                pass
    except Exception:
        pass


def _open_inputs(win, inputs, fresh):
    """Files / folders given on the command line or opened from the Finder."""
    from .core import SESSION_FILE
    sessions = [x for x in inputs if Path(x).name == SESSION_FILE
                or Path(x).suffix.lower() == ".doma"]
    if sessions:
        win.load_project(sessions[0])
    else:
        win._silent_restore = not fresh
        win.add_files(inputs)
        win._silent_restore = False


def _file_open_filter():
    """macOS: files opened from the Finder (double-click, 'Open With', dropped on the Dock
    icon) arrive as FileOpen events instead of command-line arguments."""
    from PySide6 import QtCore

    class FileOpenFilter(QtCore.QObject):
        def __init__(self):
            super().__init__()
            self.pending, self.handler = [], None

        def eventFilter(self, obj, ev):
            if ev.type() == QtCore.QEvent.FileOpen:
                p = ev.file() or ev.url().toLocalFile()
                if p:
                    if self.handler is not None:
                        self.handler([p])
                    else:
                        self.pending.append(p)
                return True
            return False
    return FileOpenFilter()


def _single_instance(paths):
    """Only one DOMA per user. A second start hands its files to the running DOMA, which
    comes to the front, and quits - two DOMAs would block each other (settings, the
    installer cannot replace a running program). Returns the server, or None = quit."""
    import getpass
    import json
    import re
    from PySide6 import QtNetwork
    if os.environ.get("DOMA_MULTI"):
        return True
    try:
        user = getpass.getuser()
    except Exception:
        user = "user"
    name = "DOMA-" + re.sub(r"[^A-Za-z0-9_.-]", "_", user)
    sock = QtNetwork.QLocalSocket()
    sock.connectToServer(name)
    if sock.waitForConnected(700):
        data = json.dumps([str(Path(p).resolve()) for p in paths if p]).encode("utf-8")
        sock.write(data)
        sock.flush()
        sock.waitForBytesWritten(1500)
        sock.disconnectFromServer()
        return None
    server = QtNetwork.QLocalServer()
    server.setSocketOptions(QtNetwork.QLocalServer.UserAccessOption)
    if not server.listen(name):
        QtNetwork.QLocalServer.removeServer(name)      # stale socket after a crash (macOS)
        server.listen(name)
    server.inbox = []                                    # (paths) before the window exists
    server.deliver = None

    def incoming():
        conn = server.nextPendingConnection()
        if conn is None:
            return
        buf = bytearray()

        def read():
            buf.extend(bytes(conn.readAll()))

        def done():
            read()
            try:
                got = [p for p in json.loads(bytes(buf).decode("utf-8") or "[]") if p]
            except ValueError:
                got = []
            conn.deleteLater()
            if server.deliver is not None:
                server.deliver(got)
            else:
                server.inbox.append(got)
        conn.readyRead.connect(read)
        conn.disconnected.connect(done)
    server.newConnection.connect(incoming)
    return server


def _bring_to_front(win):
    from PySide6.QtCore import Qt
    if win.isMinimized():
        win.showNormal()
    win.show()
    win.setWindowState((win.windowState() & ~Qt.WindowMinimized) | Qt.WindowActive)
    win.raise_()
    win.activateWindow()
    for w in _modal_dialogs():
        w.raise_()
        w.activateWindow()


def _modal_dialogs():
    from PySide6 import QtWidgets
    return [w for w in QtWidgets.QApplication.topLevelWidgets()
            if isinstance(w, QtWidgets.QDialog) and w.isVisible() and w.isModal()]


def main(argv=None):
    args = parse_args(argv)
    prev_crash = None
    if not args.selftest:
        from . import crashlog
        prev_crash = crashlog.install(APP_VERSION)
    if args.selftest:
        # the packaged program has no console: write the result to a log file as well
        import tempfile
        import traceback
        log = Path(os.environ.get("ND2FB_SELFTEST_LOG",
                                  Path(tempfile.gettempdir()) / "nd2fb_selftest.log"))
        try:
            rc = selftest()
            log.write_text("SELFTEST OK\n", encoding="utf-8")
            return rc
        except Exception:
            log.write_text("SELFTEST FAILED\n" + traceback.format_exc(), encoding="utf-8")
            print(traceback.format_exc())
            return 1

    from PySide6 import QtCore, QtGui, QtWidgets
    from PySide6.QtCore import Qt

    if hasattr(Qt, "HighDpiScaleFactorRoundingPolicy"):
        QtGui.QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    if os.name == "nt":
        try:   # own taskbar icon instead of the Python icon
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(f"{ORG_NAME}.{APP_ID}")
        except Exception:
            pass
    # all OpenGL views (3D windows) share shaders and textures - see view3d.reset_stale_shaders
    QtCore.QCoreApplication.setAttribute(Qt.AA_ShareOpenGLContexts, True)
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setOrganizationName(ORG_NAME)
    app.setStyle("Fusion")
    from .sysutil import install_gui_gc
    install_gui_gc(app)             # garbage collection only in the GUI thread (no crashes)
    instance = True
    if not args.selftest:
        instance = _single_instance(args.inputs)
        if instance is None:
            crashlog.note("handed over to the DOMA that is already running")
            return 0
        from . import crashlog
        QtCore.qInstallMessageHandler(crashlog.qt_message_handler)
    from .sysutil import IS_MAC, scale_style
    fopen = _file_open_filter()
    app.installEventFilter(fopen)

    import pyqtgraph as pg
    from .theme import STYLE, dark_palette
    from .mainwindow import MainWindow, settings
    from .icons import app_icon
    from .core import SESSION_FILE

    app.setPalette(dark_palette())
    app.setStyleSheet(scale_style(STYLE))
    app.setWindowIcon(app_icon())
    pg.setConfigOptions(imageAxisOrder="row-major", antialias=False)

    _migrate_settings()
    win = MainWindow(args)
    try:                                    # explanations on hover (Help menu switches them)
        from . import helptips
        helptips.install(app, win, win.act_explain.isChecked())
        helptips.show_menu_tooltips(win.menuBar())
    except Exception as e:
        print("Explanations on hover not available:", e)
    win.show()

    def _from_second_start(paths):
        _bring_to_front(win)
        if not paths:
            return
        if fopen.handler is not None:
            fopen.handler(paths)
        else:
            fopen.pending.extend(paths)
    if instance not in (None, True):
        instance.deliver = _from_second_start
        for paths in instance.inbox:
            _from_second_start(paths)
        instance.inbox = []
    # terms of use / disclaimer: confirmed once
    from . import legal
    from .mainwindow import settings as _settings
    if not legal.first_start(win, _settings()):
        win._testing = True                 # nothing to ask on the way out
        win.close()
        return 0
    app.processEvents()

    def startup():
        inputs = [x for x in args.inputs if x] + fopen.pending
        fopen.pending = []
        if inputs:
            _open_inputs(win, inputs, args.fresh)
        elif not args.no_restore:
            last = settings().value("last_session")
            if last and os.path.exists(str(last)):
                win.load_project(str(last))
        # files opened later (Finder) go into the current project, a .doma opens it
        fopen.handler = lambda paths: _open_inputs(win, paths, True)
        if prev_crash:
            QtCore.QTimer.singleShot(1200, lambda: win.show_crash_notice(prev_crash))

    if IS_MAC:
        # the Finder delivers the files that started DOMA right after the event loop starts
        QtCore.QTimer.singleShot(400, startup)
    else:
        startup()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
