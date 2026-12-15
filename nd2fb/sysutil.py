"""Small platform helpers so that DOMA behaves natively on Windows and macOS (and Linux)."""

import os
import re
import subprocess
import sys
import threading
import traceback
from pathlib import Path

IS_WIN = os.name == "nt"
IS_MAC = sys.platform == "darwin"
FILE_MANAGER = "Finder" if IS_MAC else "File Explorer" if IS_WIN else "file manager"

# macOS renders Qt point sizes at 72 dpi, Windows at 96 dpi: 10 pt on Windows looks like 13 pt on
# a Mac.  Font sizes in the style sheet are scaled so that DOMA looks the same on both.
FONT_SCALE = 1.3 if IS_MAC else 1.0


def pt(size):
    """Font size in points, adjusted for the platform."""
    return round(size * FONT_SCALE, 1)


def scale_style(css):
    """Scales every 'N pt' font size of a Qt style sheet (macOS)."""
    if FONT_SCALE == 1.0:
        return css
    return re.sub(r"(\d+(?:\.\d+)?)pt\b", lambda m: f"{pt(float(m.group(1))):g}pt", css)


def keys(text):
    """Keyboard hints for the platform: on macOS Ctrl becomes ⌘ (Qt maps Ctrl shortcuts to the
    Command key there), Shift ⇧ and Alt ⌥."""
    if not IS_MAC or not text or "Ctrl" not in text and "Alt+" not in text:
        return text
    # only real key combinations: 'Ctrl' alone or 'Ctrl+DrugA' are sample names (control)
    t = re.sub(r"Ctrl ?\+ ?(?=" + _MOUSE + ")", "⌘ + ", text)
    t = re.sub(r"Ctrl\+Shift\+(?=" + _KEY + ")", "⇧⌘", t)
    t = re.sub(r"Ctrl\+Alt\+(?=" + _KEY + ")", "⌥⌘", t)
    t = re.sub(r"Ctrl\+(?=" + _KEY + ")", "⌘", t)
    return re.sub(r"\bAlt\+(?=" + _KEY + ")", "⌥", t)


_MOUSE = r"(?:[Ww]heel|[Mm]ouse|[Cc]lick|[Dd]rag|[Ss]croll)"
_KEY = (r"(?:[A-Z0-9](?![A-Za-z0-9])|F\d{1,2}(?!\d)|Enter|Return|Space|Tab|Up\b|Down\b|Left\b|"
        r"Right\b|Home\b|End\b|PgUp|PgDown|Delete|Backspace|Esc\b|[+\-=,.;/\[\]]|" + _MOUSE + ")")


def open_path(path):
    """Opens a file with its default program, or a folder in the file manager."""
    try:
        if IS_WIN:
            os.startfile(str(path))
        elif IS_MAC:
            subprocess.Popen(["open", str(path)])
        else:
            from PySide6 import QtCore, QtGui
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(path)))
    except Exception:
        traceback.print_exc()


def reveal(path):
    """Shows the file selected in File Explorer / Finder (a folder is simply opened)."""
    path = Path(path)
    try:
        if path.is_dir():
            open_path(path)
        elif IS_WIN:
            subprocess.Popen(["explorer", "/select,", str(path)])
        elif IS_MAC:
            subprocess.Popen(["open", "-R", str(path)])
        else:
            open_path(path.parent)
    except Exception:
        traceback.print_exc()


def is_cloud_only(path):
    """True for OneDrive / iCloud 'online-only' files (reading them would download the file)."""
    try:
        st = os.stat(path)
    except Exception:
        return False
    if IS_WIN:
        attrs = getattr(st, "st_file_attributes", 0)
        return bool(attrs & (0x00400000 | 0x00040000 | 0x00001000))   # recall on access/open, offline
    if IS_MAC:
        return bool(getattr(st, "st_flags", 0) & 0x40000000)            # SF_DATALESS (File Provider)
    return False


# --------------------------------------------------------------------------
# path checks that never freeze DOMA
# --------------------------------------------------------------------------
# On Windows, asking whether a path on an unreachable network share (\\server\share, a mapped
# network drive) exists blocks for 20-60 s. The checks below run in a helper thread and give up
# after a short time; a drive that did not answer is remembered as 'not reachable' until its
# pending check has finished, so DOMA never waits for the same dead drive twice.
_PROBE_LOCK = threading.Lock()
_PROBE_SLOW = {}            # drive / share -> the check that is still waiting for it


def path_root(path):
    """Drive or network share a path is on ('c:', '//server/share', '/')."""
    s = str(path).replace("\\", "/")
    if s.startswith("//"):
        parts = [p for p in s[2:].split("/") if p]
        return ("//" + "/".join(parts[:2])).lower()
    drive = os.path.splitdrive(str(path))[0]
    return (drive or "/").lower()


def _probe(fn, path, timeout):
    root = path_root(path)
    with _PROBE_LOCK:
        pending = _PROBE_SLOW.get(root)
        if pending is not None:
            if not pending["done"].is_set():
                return None                  # this drive still does not answer
            _PROBE_SLOW.pop(root, None)
    res = {"value": False, "done": threading.Event()}

    def run():
        try:
            res["value"] = bool(fn(str(path)))
        except Exception:
            res["value"] = False
        res["done"].set()
    threading.Thread(target=run, daemon=True, name="path-check").start()
    if res["done"].wait(timeout):
        return res["value"]
    with _PROBE_LOCK:
        _PROBE_SLOW[root] = res
    return None


def drive_kind(path):
    """'network' (\\\\server\\share or a mapped network drive), 'local', 'none' (drive letter
    not present) - read from Windows without touching the drive itself, so it is instant even
    when the drive is busy or the server does not answer. Other systems: 'local' for local
    paths, 'network' for // paths."""
    s = str(path).replace("/", "\\")
    if s.startswith("\\\\"):
        return "network"
    if sys.platform != "win32":
        return "local"
    drive = os.path.splitdrive(s)[0]
    if not drive:
        return "local"
    try:
        import ctypes
        kind = ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(drive + "\\"))
    except Exception:
        return "local"
    return {1: "none", 4: "network"}.get(kind, "local")


def probe_exists(path, timeout=0.8):
    """os.path.exists with a time limit: True / False, or None if the drive did not answer
    in time (network share not reachable)."""
    if not path:
        return False
    return _probe(os.path.exists, path, timeout)


def probe_isdir(path, timeout=0.8):
    """os.path.isdir with a time limit (None: the drive did not answer)."""
    if not path:
        return False
    return _probe(os.path.isdir, path, timeout)


def probe_isfile(path, timeout=0.8):
    """os.path.isfile with a time limit (None: the drive did not answer)."""
    if not path:
        return False
    return _probe(os.path.isfile, path, timeout)


def support_dir():
    """Per-user folder for DOMA's own files (build environment, update information)."""
    if IS_WIN:
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "DOMA"
    if IS_MAC:
        return Path.home() / "Library" / "Application Support" / "DOMA"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "DOMA"


def fix_texts(root):
    """macOS: Ctrl in tooltips, placeholders and labels of a window -> the Mac key symbols."""
    if not IS_MAC:
        return
    from PySide6 import QtGui, QtWidgets
    for w in [root] + root.findChildren(QtWidgets.QWidget):
        t = w.toolTip()
        if t and "Ctrl" in t:
            w.setToolTip(keys(t))
        if isinstance(w, QtWidgets.QLineEdit) and "Ctrl" in w.placeholderText():
            w.setPlaceholderText(keys(w.placeholderText()))
        if isinstance(w, QtWidgets.QLabel) and "Ctrl" in w.text():
            w.setText(keys(w.text()))
    for a in root.findChildren(QtGui.QAction):
        for get, put in ((a.toolTip, a.setToolTip), (a.statusTip, a.setStatusTip)):
            t = get()
            if t and "Ctrl" in t:
                put(keys(t))


# --------------------------------------------------------------------------
# memory (to keep DOMA from running out of memory with very large images)
# --------------------------------------------------------------------------
def mem_info():
    """(total, available) memory in bytes; (None, None) if unknown."""
    try:
        if IS_WIN:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            st = MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return int(st.ullTotalPhys), int(st.ullAvailPhys)
            return None, None
        if os.path.exists("/proc/meminfo"):
            vals = {}
            with open("/proc/meminfo") as f:
                for line in f:
                    k, v = line.split(":", 1)
                    vals[k] = int(v.split()[0]) * 1024
            return vals.get("MemTotal"), vals.get("MemAvailable", vals.get("MemFree"))
        if IS_MAC:
            total = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True,
                                       text=True, timeout=2).stdout.strip() or 0) or None
            out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=2).stdout
            page = 4096
            m = re.search(r"page size of (\d+)", out)
            if m:
                page = int(m.group(1))
            free = 0
            for key in ("Pages free", "Pages inactive", "Pages speculative", "Pages purgeable"):
                m = re.search(key + r":\s+(\d+)", out)
                if m:
                    free += int(m.group(1)) * page
            return total, (free or None)
    except Exception:
        pass
    return None, None


def mem_available():
    return mem_info()[1]


def fmt_gb(n):
    return f"{(n or 0) / 1e9:.1f} GB"


def enough_memory(need_bytes, reserve=0.6e9):
    """True if about need_bytes can be allocated without pushing the computer to its limit
    (unknown: True)."""
    avail = mem_available()
    return avail is None or need_bytes + reserve <= avail


def process_rss():
    """Memory used by DOMA itself (bytes) or None."""
    try:
        if IS_WIN:
            import ctypes
            from ctypes import wintypes

            class PMC(ctypes.Structure):
                _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                            ("PeakWorkingSetSize", ctypes.c_size_t),
                            ("WorkingSetSize", ctypes.c_size_t),
                            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                            ("PagefileUsage", ctypes.c_size_t),
                            ("PeakPagefileUsage", ctypes.c_size_t)]
            pmc = PMC()
            pmc.cb = ctypes.sizeof(PMC)
            h = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
                return int(pmc.WorkingSetSize)
            return None
        if os.path.exists("/proc/self/status"):
            with open("/proc/self/status") as f:
                for line in f:
                    if line.startswith("VmRSS"):
                        return int(line.split()[1]) * 1024
        import resource
        return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    except Exception:
        return None


# ------------------------------------------------------------------ garbage collection
# Python's automatic garbage collection runs in whichever thread happens to allocate memory -
# also in the image loading threads. If it then frees Qt objects (widgets, table items, images
# held in reference cycles), Qt is used from the wrong thread and Windows ends DOMA with an
# 'access violation'. So automatic collection is switched off and the same collection runs
# from a timer in the GUI thread instead (the method pyqtgraph recommends).
_GC_TIMER = None


def install_gui_gc(app, interval_ms=1000):
    import gc
    from PySide6 import QtCore
    global _GC_TIMER
    gc.disable()

    def check():
        th, c = gc.get_threshold(), gc.get_count()
        if c[0] > th[0]:
            gc.collect(0)
            if c[1] > th[1]:
                gc.collect(1)
                if c[2] > th[2]:
                    gc.collect(2)

    _GC_TIMER = QtCore.QTimer(app)
    _GC_TIMER.setInterval(interval_ms)
    _GC_TIMER.timeout.connect(check)
    _GC_TIMER.start()


def collect_garbage():
    """gc.collect() - only in the GUI thread (never from a worker thread, see above)."""
    import gc
    import threading
    if threading.current_thread() is threading.main_thread():
        gc.collect()
