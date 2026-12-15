"""Project library: a copy of every project in DOMA's own folder.

The working project stays where it always was (figure_session.json in the output folder next
to the images). In addition, DOMA keeps a copy of every project in one place on this computer:

    Windows:  %LOCALAPPDATA%\\DOMA\\Projects\\<date>_<name>.doma
    macOS:    ~/Library/Application Support/DOMA/Projects/<date>_<name>.doma

(changeable under File > Project Library > Change Folder). The folder is not touched by
installing, updating or uninstalling DOMA. library.json lists the projects with the drive
their images are on, so DOMA can say "drive 'T7' is not connected" instead of losing the
project from the list, open it anyway (figure list, labels, results, lab book) and pick the
images up as soon as the drive is back - also when Windows gave it another drive letter."""

import json
import os
import shutil
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

from PySide6 import QtCore

from .core import load_session, safe_name, save_session
from .sysutil import probe_exists

INDEX = "library.json"
EXT = ".doma"
WIN = sys.platform.startswith("win")


def default_dir():
    env = os.environ.get("DOMA_PROJECTS")
    if env:
        return Path(env)
    if WIN:
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "DOMA" / "Projects"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "DOMA" / "Projects"
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "DOMA" / "Projects"


def _norm(p):
    s = str(p).replace("\\", "/").rstrip("/")
    return s.lower() if WIN else s


def _now():
    return datetime.now().isoformat(timespec="seconds")


def volume_of(path):
    """{"root": "E:/", "label": "T7 Shield"} of the drive a path is on (None if unknown).
    For a path that does not exist, the nearest existing parent is used."""
    if sys.platform == "win32":
        return _win_volume_of(path)          # never waits for the drive (see below)
    key = _norm(path)
    hit = _VOL_OF.get(key)
    if hit is not None and time.monotonic() - hit[0] < 120:
        return hit[1]                        # saved again and again: ask the drive rarely
    res = _volume_of(path)
    if res is not None:
        _VOL_OF[key] = (time.monotonic(), res)
    return res


_VOL_OF = {}


def _volume_of(path):
    p = Path(str(path))
    probe = p
    while probe_exists(probe, 0.3) is not True and probe.parent != probe:
        probe = probe.parent
    if probe_exists(probe, 0.3) is not True:
        return None
    try:
        st = QtCore.QStorageInfo(str(probe))
        if not st.isValid():
            return None
        root = st.rootPath()
        label = st.name() or ""
        if not label:
            dn = st.displayName()
            label = "" if _norm(dn) == _norm(root) else dn
        return {"root": root, "label": label}
    except Exception:
        return None


_VOLS = {"t": 0.0, "list": [], "job": None}
_VOLS_LOCK = threading.Lock()
VOLS_MAX_AGE = 5.0


# ------------------------------------------------------------------ Windows drives
# Qt's QStorageInfo asks every drive for its name - also mapped network drives, which can block
# for a minute when the server is not reachable, and Qt does that WITHOUT letting other Python
# threads run, so all of DOMA froze. On Windows the drives are read with the Windows API instead
# (ctypes lets Python run on while Windows waits), and network drives are never asked for
# their name.
DRIVE_REMOVABLE, DRIVE_FIXED, DRIVE_REMOTE, DRIVE_CDROM, DRIVE_RAMDISK = 2, 3, 4, 5, 6


def _win_k32():
    import ctypes
    k32 = ctypes.windll.kernel32
    try:        # no "There is no disk in the drive" message boxes from this thread
        k32.SetThreadErrorMode(0x0001 | 0x8000, None)
    except Exception:
        pass
    return ctypes, k32


def _win_label(ctypes, k32, root):
    buf = ctypes.create_unicode_buffer(261)
    ok = k32.GetVolumeInformationW(ctypes.c_wchar_p(root), buf, 261, None, None, None, None, 0)
    return buf.value if ok else None


def _win_read_volumes():
    import string
    ctypes, k32 = _win_k32()
    out = []
    mask = k32.GetLogicalDrives()
    for i, letter in enumerate(string.ascii_uppercase):
        if not (mask >> i) & 1:
            continue
        root = f"{letter}:\\"
        kind = k32.GetDriveTypeW(ctypes.c_wchar_p(root))
        if kind == DRIVE_REMOTE:
            out.append({"root": f"{letter}:/", "label": ""})      # never ask the server
            continue
        if kind not in (DRIVE_REMOVABLE, DRIVE_FIXED, DRIVE_CDROM, DRIVE_RAMDISK):
            continue
        label = _win_label(ctypes, k32, root)
        if label is None:
            continue                                  # card reader / drive without a medium
        out.append({"root": f"{letter}:/", "label": label})
    return out


_WIN_LABELS = {}            # 'E:\\' -> (time, label): the name of a drive rarely changes


_WIN_ASKING = set()


def _win_label_async(root):
    if root in _WIN_ASKING:
        return
    _WIN_ASKING.add(root)

    def run():
        try:
            ctypes, k32 = _win_k32()
            _WIN_LABELS[root] = (time.monotonic(), _win_label(ctypes, k32, root))
        except Exception:
            pass
        finally:
            _WIN_ASKING.discard(root)

    threading.Thread(target=run, daemon=True, name="drive-name").start()


def _win_volume_of(path):
    """volume_of for Windows: drive root and name from the drive letter - the path itself is
    never touched, so a busy drive (large copy) or a server that does not answer costs nothing."""
    try:
        s = str(path).replace("/", "\\")
        if s.startswith("\\\\"):
            parts = [x for x in s[2:].split("\\") if x]
            if len(parts) < 2:
                return None
            return {"root": "//" + "/".join(parts[:2]) + "/", "label": ""}
        drive = os.path.splitdrive(s)[0]
        if not drive:
            return None
        root = drive.upper() + "\\"
        ctypes, k32 = _win_k32()
        kind = k32.GetDriveTypeW(ctypes.c_wchar_p(root))
        if kind == 1:
            return None                               # this drive letter is not there
        if kind == DRIVE_REMOTE:
            return {"root": root.replace("\\", "/"), "label": ""}
        hit = _WIN_LABELS.get(root)
        if hit is None or time.monotonic() - hit[0] > 60:
            if threading.current_thread() is threading.main_thread():
                # a sleeping USB disk can take 30 s and more to tell its name: ask in the
                # background, use the last known name meanwhile (None the very first time)
                _win_label_async(root)
                if hit is None:
                    return None
            else:
                hit = (time.monotonic(), _win_label(ctypes, k32, root))
                _WIN_LABELS[root] = hit
        if hit[1] is None:
            return None                               # no medium
        return {"root": root.replace("\\", "/"), "label": hit[1]}
    except Exception:
        traceback.print_exc()
        return None


def _read_volumes():
    if sys.platform == "win32":
        try:
            return _win_read_volumes()
        except Exception:
            traceback.print_exc()
            return []
    out = []
    try:
        for st in QtCore.QStorageInfo.mountedVolumes():
            if st.isValid() and st.isReady():
                out.append({"root": st.rootPath(), "label": st.name() or ""})
    except Exception:
        traceback.print_exc()
    return out


def mounted_volumes(timeout=1.5):
    """The connected drives. Windows asks every drive (also network drives that do not
    answer), which can take long - so this runs in a helper thread, gives up after timeout
    (the last list is used then) and is reused for a few seconds."""
    with _VOLS_LOCK:
        if time.monotonic() - _VOLS["t"] < VOLS_MAX_AGE:
            return list(_VOLS["list"])
        job = _VOLS["job"]
        if job is not None and not job["done"].is_set():
            return list(_VOLS["list"])       # still waiting for a drive: do not wait again
        job = {"done": threading.Event(), "list": None}
        _VOLS["job"] = job

        def run(job=job):
            job["list"] = _read_volumes()
            with _VOLS_LOCK:
                _VOLS["list"], _VOLS["t"] = job["list"], time.monotonic()
            job["done"].set()
        threading.Thread(target=run, daemon=True, name="drives").start()
    if job["done"].wait(timeout):
        return list(job["list"] or [])
    with _VOLS_LOCK:
        return list(_VOLS["list"])


def drive_text(vol):
    """'T7 Shield' (E:)  /  E:  /  /Volumes/T7"""
    if not vol:
        return "the drive"
    root = str(vol.get("root") or "").rstrip("/\\")
    label = vol.get("label") or ""
    if WIN and len(root) == 2 and root[1] == ":":
        return f"'{label}' ({root})" if label else root
    return f"'{label}'" if label else (root or "the drive")


def remap_path(s, old_root, new_root):
    """A path on old_root as the same path on new_root (or s unchanged)."""
    if not isinstance(s, str) or not s:
        return s
    o = _norm(old_root)
    t = _norm(s)
    if t == o or t.startswith(o + "/"):
        n = len(str(old_root).replace("\\", "/").rstrip("/"))
        rest = s[n:]
        return str(new_root).rstrip("/\\") + rest
    return s


def remap(obj, old_root, new_root):
    """Every path (values and keys) in a project on old_root moved to new_root."""
    if isinstance(obj, dict):
        return {remap_path(k, old_root, new_root) if isinstance(k, str) else k:
                remap(v, old_root, new_root) for k, v in obj.items()}
    if isinstance(obj, list):
        return [remap(v, old_root, new_root) for v in obj]
    if isinstance(obj, str):
        return remap_path(obj, old_root, new_root)
    return obj


def _localize(e):
    """A library entry written on another computer: its OneDrive paths as paths here."""
    try:
        from .core import localize
        return localize(e)
    except Exception:
        return e


class ProjectLibrary:
    def __init__(self, folder=None):
        self.folder = Path(folder) if folder else default_dir()
        self.entries = []
        self._dropped = set()       # files removed / renamed here (not merged back in)
        self._refreshed = 0.0
        self._status_cache = {}
        self._status_lock = threading.Lock()
        self.load()

    # ---- index
    def load(self):
        self.entries = []
        f = self.folder / INDEX
        try:
            if f.exists():
                d = json.loads(f.read_text(encoding="utf-8"))
                self.entries = [_localize(e) for e in d.get("projects", [])
                                if isinstance(e, dict)]
        except Exception:
            traceback.print_exc()
        known = {_norm(e.get("file", "")) for e in self.entries}
        try:                    # .doma files put into the folder by hand
            for p in sorted(self.folder.glob(f"*{EXT}")):
                if _norm(p) not in known:
                    self._adopt_file(p)
        except Exception:
            traceback.print_exc()
        self.entries = [e for e in self.entries if Path(e.get("file", "")).exists()]
        return self.entries

    def _adopt_file(self, p):
        try:
            sess = load_session(p)
        except Exception:
            return None
        ui = sess.get("ui") or {}
        out_dir = ui.get("out_dir") or ""
        e = {"file": str(p), "name": _name_from_file(p), "out_dir": out_dir,
             "created": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds"),
             "saved": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds")}
        e.update(_summary(sess))
        self.entries.append(e)
        return e

    def merge_from_disk(self):
        """Adds projects that another computer (shared folder, e.g. OneDrive) put into the
        library since it was read - without replacing the entries known here."""
        known = {_norm(e.get("file", "")) for e in self.entries} | self._dropped
        added = False
        f = self.folder / INDEX
        try:
            if f.exists():
                d = json.loads(f.read_text(encoding="utf-8"))
                for e in d.get("projects", []):
                    if not isinstance(e, dict):
                        continue
                    e = _localize(e)
                    k = _norm(e.get("file", ""))
                    if k and k not in known and Path(e["file"]).exists():
                        self.entries.append(e)
                        known.add(k)
                        added = True
        except Exception:
            traceback.print_exc()
        try:
            for p in sorted(self.folder.glob(f"*{EXT}")):
                if _norm(p) not in known:
                    added = self._adopt_file(p) is not None or added
        except Exception:
            traceback.print_exc()
        return added

    def refresh(self, min_interval=4.0):
        """merge_from_disk at most every few seconds (lists, start screen)."""
        import time as _t
        if _t.monotonic() - self._refreshed < min_interval:
            return False
        self._refreshed = _t.monotonic()
        return self.merge_from_disk()

    def save_index(self):
        self.merge_from_disk()          # never drop what another computer added
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            tmp = self.folder / (INDEX + ".tmp")
            tmp.write_text(json.dumps({"version": 1, "projects": self.entries}, indent=1),
                           encoding="utf-8")
            os.replace(tmp, self.folder / INDEX)
        except Exception:
            traceback.print_exc()

    def set_folder(self, folder, move=True):
        """Another library folder; with move the projects come along."""
        new = Path(folder)
        new.mkdir(parents=True, exist_ok=True)
        if move and _norm(new) != _norm(self.folder):
            for e in self.entries:
                src = Path(e["file"])
                if src.exists():
                    dst = _unique(new / src.name)   # never over a project of another PC
                    shutil.move(str(src), str(dst))
                    self._dropped.add(_norm(src))
                    e["file"] = str(dst)
            old_index = self.folder / INDEX
            self.folder = new
            self.save_index()
            try:
                if old_index.exists():
                    old_index.unlink()
            except Exception:
                pass
        else:
            self.folder = new
            self.load()

    # ---- projects
    def find(self, out_dir):
        n = _norm(out_dir)
        for e in self.entries:
            if _norm(e.get("out_dir", "")) == n:
                return e
        return None

    def recent(self, n=None):
        self.refresh()
        lst = sorted(self.entries, key=lambda e: e.get("saved", ""), reverse=True)
        return lst[:n] if n else lst

    def store(self, out_dir, name, kwargs, paths=()):
        """Saves the copy of a project (creates its entry the first time)."""
        e = self.find(out_dir)
        if e is None:
            created = datetime.now()
            base = f"{safe_name(name, 80) or 'Project'}{EXT}"
            self.folder.mkdir(parents=True, exist_ok=True)
            e = {"file": str(_unique(self.folder / base)), "name": name or "Project",
                 "out_dir": str(out_dir), "created": created.isoformat(timespec="seconds")}
            self.entries.append(e)
        f = Path(e["file"])
        f.parent.mkdir(parents=True, exist_ok=True)
        save_session(f, **kwargs)
        e["saved"] = _now()
        e["out_dir"] = str(out_dir)
        paths = [str(p) for p in paths if p]
        if paths:
            vols = []
            old = {_norm(x.get("root", "")): x for x in e.get("media") or []}
            for p in paths:
                v = volume_of(p)
                if v is None:       # name not known yet (asked in the background): keep the old
                    v = old.get(_norm(os.path.splitdrive(str(p))[0] + "/"))
                if v and all(_norm(v["root"]) != _norm(x["root"]) for x in vols):
                    vols.append(v)
            e["paths"] = paths
            if vols or not e.get("media"):
                e["media"] = vols
        sess = {"specs": kwargs.get("specs") or [], "files": kwargs.get("files") or [],
                "classify": kwargs.get("classify") or {}, "analyze": kwargs.get("analyze") or {},
                "figures": kwargs.get("figures") or []}
        e.update(_summary(sess))
        self.save_index()
        return e

    def rename(self, e, name):
        name = (name or "").strip()
        if not name:
            return e
        e["name"] = name
        old = Path(e["file"])
        self._dropped.add(_norm(old))
        new = _unique(old.parent / f"{safe_name(name, 80) or 'Project'}{EXT}", old)
        try:
            if old.exists() and _norm(old) != _norm(new):
                os.replace(old, new)
                e["file"] = str(new)
        except Exception:
            traceback.print_exc()
        self.save_index()
        return e

    def remove(self, e):
        """Takes a project out of the library (the copy goes to 'Removed'; the working
        project next to the images is not touched)."""
        f = Path(e["file"])
        self._dropped.add(_norm(f))
        try:
            if f.exists():
                d = self.folder / "Removed"
                d.mkdir(parents=True, exist_ok=True)
                shutil.move(str(f), str(_unique(d / f.name)))
        except Exception:
            traceback.print_exc()
        self.entries = [x for x in self.entries if x is not e]
        self.save_index()

    def remap_entry(self, e, old_root, new_root):
        """The images of a project are on another drive letter now: rewrite its paths."""
        f = Path(e["file"])
        d = json.loads(f.read_text(encoding="utf-8"))
        d = remap(d, old_root, new_root)
        tmp = Path(str(f) + ".tmp")
        tmp.write_text(json.dumps(d), encoding="utf-8")
        os.replace(tmp, f)
        e["out_dir"] = remap_path(e.get("out_dir", ""), old_root, new_root)
        e["paths"] = [remap_path(p, old_root, new_root) for p in e.get("paths", [])]
        for v in e.get("media", []):
            if _norm(v.get("root", "")) == _norm(old_root):
                v["root"] = new_root
        self.save_index()
        return e

    # ---- availability of the images
    def status(self, e):
        """(state, text, (old_root, new_root) or None)
        state: 'ok' | 'offline' (drive not connected) | 'moved' (same drive, other letter /
        mount point) | 'missing' (drive there, folder gone)"""
        res = self._status(e)
        with self._status_lock:
            self._status_cache[_norm(e.get("file", ""))] = res
        return res

    def cached_status(self, e):
        """The result of the last status check of this project (None: not checked yet) -
        for lists that must appear at once; status_checker() brings them up to date."""
        with self._status_lock:
            return self._status_cache.get(_norm(e.get("file", "")))

    def _status(self, e):
        paths = [p for p in e.get("paths", []) if p]
        if not paths:
            out = e.get("out_dir")
            paths = [str(Path(out).parent)] if out else []
        found = {p: probe_exists(p) for p in paths}
        missing = [p for p, ok in found.items() if ok is not True]
        if not missing:
            return "ok", "images available", None
        if all(found[p] is None for p in missing):
            # the drive / network share did not answer in time (e.g. no VPN connection)
            return "offline", f"{_place_text(missing[0], e.get('media'))} not reachable", None
        media = e.get("media") or []
        vols = mounted_volumes()
        for p in missing:
            vol = next((v for v in media if _norm(p).startswith(_norm(v.get("root", ""))
                                                               .rstrip("/") + "/")
                        or _norm(p) == _norm(v.get("root", ""))), None)
            if vol is None:
                continue
            root_ok = probe_exists(vol["root"]) is True
            if root_ok and _same_label(vol, vols):
                continue        # the drive is there - the folder itself is missing
            if vol.get("label"):
                for v in vols:
                    if v["label"] == vol["label"] and _norm(v["root"]) != _norm(vol["root"]):
                        if probe_exists(remap_path(p, vol["root"], v["root"])) is True:
                            return ("moved", f"drive {drive_text(vol)} is now "
                                    f"{drive_text(v)}", (vol["root"], v["root"]))
            if not root_ok or not _same_label(vol, vols):
                return "offline", f"drive {drive_text(vol)} not connected", None
        if any(found[p] is None for p in missing):
            return "offline", f"{_place_text(missing[0], media)} not reachable", None
        return "missing", "image folder not found (moved or renamed?)", None

    def status_checker(self, parent=None):
        """A StatusChecker for this library (checks in the background)."""
        return StatusChecker(self, parent)


class StatusChecker(QtCore.QObject):
    """Checks the availability of projects in a background thread, so that menus and lists
    appear at once even when a drive or network share does not answer.
    done(dict file -> (state, text, fix)) arrives in the thread of the checker (GUI)."""
    done = QtCore.Signal(object)

    def __init__(self, lib, parent=None):
        super().__init__(parent)
        self.lib = lib
        self._busy = False
        self._again = None
        self._finished.connect(self._on_finished)     # queued: back in the GUI thread

    def check(self, entries):
        entries = list(entries)
        if self._busy:
            self._again = entries
            return
        self._busy = True
        sig = self._finished

        def run():
            out = {}
            for e in entries:
                try:
                    out[e.get("file", "")] = self.lib.status(e)
                except Exception:
                    traceback.print_exc()
            try:
                sig.emit(out)
            except RuntimeError:
                pass                        # the window was closed meanwhile
        threading.Thread(target=run, daemon=True, name="library-status").start()

    _finished = QtCore.Signal(object)

    def _on_finished(self, out):
        self._busy = False
        self.done.emit(out)
        if self._again is not None:
            again, self._again = self._again, None
            self.check(again)


def _place_text(path, media=None):
    """'network share \\\\server\\share' / drive 'T7' (E:) of a path, for messages."""
    s = str(path).replace("/", "\\")
    if s.startswith("\\\\"):
        parts = [p for p in s[2:].split("\\") if p]
        return "network share \\\\" + "\\".join(parts[:2])
    for v in media or []:
        if _norm(path).startswith(_norm(v.get("root", "")).rstrip("/") + "/"):
            return "drive " + drive_text(v)
    anchor = Path(str(path)).anchor
    return f"drive {anchor.rstrip(chr(92) + '/')}" if anchor else "the drive"


def _same_label(vol, vols):
    """Is the drive mounted at vol['root'] still the drive with this label?"""
    if not vol.get("label"):
        return True
    for v in vols:
        if _norm(v["root"]) == _norm(vol["root"]):
            return v["label"] == vol["label"] or not v["label"]
    return True


def _summary(sess):
    specs = sess.get("specs") or []
    n_fig = sum(len(f.get("specs") or []) for f in (sess.get("figures") or [])) or len(specs)
    files = sess.get("files") or []
    cls = sess.get("classify") or {}
    ana = sess.get("analyze") or {}
    return {"n_images": len(files), "n_panels": n_fig,
            "n_labels": len(cls.get("labels") or {}),
            "n_results": len(ana.get("results") or [])}


def _name_from_file(p):
    stem = Path(p).stem
    if len(stem) > 11 and stem[4] == "-" and stem[7] == "-" and stem[10] == "_":
        return stem[11:]
    return stem


def _unique(path, own=None):
    path = Path(path)
    if not path.exists() or (own is not None and _norm(path) == _norm(own)):
        return path
    k = 2
    while True:
        cand = path.with_name(f"{path.stem} ({k}){path.suffix}")
        if not cand.exists() or (own is not None and _norm(cand) == _norm(own)):
            return cand
        k += 1
