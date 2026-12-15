"""Personal lab data of DOMA in ONE file (by default in OneDrive, so it is the same on every
computer): the virtual slide storage and the library.

    boxes       [{uid, name, location, slots, cols, color, notes}]
    slides      [{uid, label, box, slot, date, capacity, medium, notes, exp_uid, exp_title}]
                box None = on the bench (not stored yet); slot 0-based
    coverslips  [{uid, label, slide, pos, exp_uid, exp_title, exp_date, plate_uid, plate,
                  well, s, c, t, s_color, c_color, t_color, stain, notes, created}]
                slide None = not mounted yet ("to mount")
    library     {"steps": [{name, text, auto}], "stainings": [{name, color, items}]}
    settings    {"prefix", "capacity", "medium", "author"}

Coverslips are made from wells of a plate plan and stay linked to it (experiment uid +
plate uid + well): sample, condition and staining follow the plan whenever that plan is
open (sync_plan)."""

import copy
import json
import os
import re
import shutil
import uuid
from datetime import date, datetime
from pathlib import Path

from PySide6 import QtCore
from PySide6.QtCore import Signal

from .samples import well_name, well_rc

FILE_NAME = "DOMA_lab_storage.json"
MEDIA = ["ProLong Gold", "ProLong Glass", "ProLong Diamond", "Fluoromount-G", "Mowiol",
         "Vectashield", "DAKO mounting medium"]
STAIN_KINDS = ["Primary antibody", "Secondary antibody", "Dye", "Fluorescent protein"]
BOX_COLORS = ["#3d7bd9", "#d9643d", "#3fa86b", "#c9a227", "#8b5fd1", "#2fa3a0", "#d14f8e",
              "#6c7a89"]
DEFAULT_STEPS = [
    {"name": "Seed cells", "text": "Cells seeded on coverslips: … cells / well", "auto": "samples"},
    {"name": "Transfection", "text": "", "auto": ""},
    {"name": "Infection", "text": "… per well", "auto": ""},
    {"name": "Medium change", "text": "", "auto": ""},
    {"name": "Treatment", "text": "", "auto": "conditions"},
    {"name": "Fixation", "text": "4 % PFA in PBS, 20 min, RT", "auto": ""},
    {"name": "Permeabilization", "text": "0.1 % Triton X-100 in PBS, 10 min", "auto": ""},
    {"name": "Blocking", "text": "10 % FCS in PBS, 1 h, RT", "auto": ""},
    {"name": "Primary antibodies", "text": "1 h, RT", "auto": "primary"},
    {"name": "Secondary antibodies", "text": "1 h, RT, dark", "auto": "secondary"},
    {"name": "Nuclear stain", "text": "", "auto": "dye"},
    {"name": "Mounting", "text": "", "auto": "mount"},
    {"name": "Imaging", "text": "Microscope: …", "auto": ""},
    {"name": "Note", "text": "", "auto": ""},
]
_FLUOR_COLORS = (       # (pattern, colour) – the first match wins
    (r"dapi|hoechst|405|bfp|alexa\s*350|pacific", "#4f6bff"),
    (r"cy5|647|633|640|far.?red|680|750|irfp", "#d04cff"),
    (r"594|texas|mcherry|rfp|568|tdtomato|cy3\.5|610", "#ff4d5e"),
    (r"cy3|546|555|tritc|rhodamine|orange|561", "#ffa53a"),
    (r"gfp|488|fitc|alexa\s*green|egfp|mneon|yfp|514|cy2", "#45d35a"),
)


def fluor_color(text):
    """Display colour of a fluorophore ('Alexa 488' -> green, 'Hoechst' -> blue)."""
    t = str(text or "").lower()
    for pat, col in _FLUOR_COLORS:
        if re.search(pat, t):
            return col
    return "#c8c8c8"


def short_well(w):
    """'A01' -> 'A1'."""
    rc = well_rc(w)
    return f"{chr(65 + rc[0])}{rc[1] + 1}" if rc else str(w or "")


def initials(name):
    parts = [p for p in re.split(r"[\s\-_.]+", str(name or "")) if p]
    return "".join(p[0].upper() for p in parts[:3])


def _norm(p):
    return os.path.normcase(os.path.abspath(str(p)))


def is_work_cloud(path):
    """Is the path inside a work / university OneDrive ("OneDrive - <organisation>",
    SharePoint)? The lab book is personal - it never goes there."""
    p = _norm(path)
    biz = os.environ.get("OneDriveCommercial")
    if biz and (p == _norm(biz) or p.startswith(_norm(biz) + os.sep)):
        return True
    for part in Path(path).parts:
        low = part.lower()
        if low.startswith("onedrive - ") or low.startswith("sharepoint"):
            return True
        if low.startswith("onedrive-") and low != "onedrive-personal":     # macOS
            return True
    return False


def personal_onedrive():
    """The private OneDrive folder (never the work / university one) or None."""
    cands = [os.environ.get("OneDriveConsumer"), os.environ.get("OneDrive"),
             str(Path.home() / "OneDrive")]
    cloud = Path.home() / "Library" / "CloudStorage"
    if cloud.is_dir():
        cands.append(str(cloud / "OneDrive-Personal"))
    for c in cands:
        if c and Path(c).is_dir() and not is_work_cloud(c):
            return Path(c)
    return None


def default_store_path():
    """<private OneDrive>/DOMA/DOMA_lab_storage.json (Documents/DOMA if there is none).
    The lab book (Labbook/) and the backups sit next to that file."""
    env = os.environ.get("DOMA_LABSTORE")
    if env:
        return Path(env)
    od = personal_onedrive()
    if od is not None:
        return od / "DOMA" / FILE_NAME
    docs = QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.DocumentsLocation)
    return Path(docs or Path.home()) / "DOMA" / FILE_NAME


def legacy_work_paths():
    """Where DOMA up to 3.20 put the lab storage when the default OneDrive was a work one."""
    out = []
    for key in ("OneDrive", "OneDriveCommercial"):
        v = os.environ.get(key)
        if v and is_work_cloud(v):
            f = Path(v) / "DOMA" / FILE_NAME
            if (f.exists() or (f.parent / "Labbook").is_dir()) and f not in out:
                out.append(f)
    cloud = Path.home() / "Library" / "CloudStorage"
    if cloud.is_dir():
        for d in sorted(cloud.glob("OneDrive*")):
            f = d / "DOMA" / FILE_NAME
            if is_work_cloud(d) and (f.exists() or (f.parent / "Labbook").is_dir()):
                out.append(f)
    return out


def _same_file(a, b):
    import hashlib

    def h(p):
        d = hashlib.sha256()
        with open(p, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                d.update(chunk)
        return d.digest()
    return a.stat().st_size == b.stat().st_size and h(a) == h(b)


def relocate_from_work_cloud(path):
    """The lab storage file (+ Labbook/ and backups/ next to it) lies in a work /
    university OneDrive -> moved to the private OneDrive. Returns (path to use, message,
    ok); message is None when nothing had to be done. Nothing is deleted before every file was
    copied and checked; files that already exist at the new place are kept when newer."""
    import shutil
    path = Path(path)
    if not is_work_cloud(path):
        return path, None, True
    new = default_store_path()
    if is_work_cloud(new):
        docs = QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.DocumentsLocation)
        new = Path(docs or Path.home()) / "DOMA" / FILE_NAME
    old_dir, new_dir = path.parent, new.parent
    items = [(path, new)] + [(old_dir / d, new_dir / d) for d in ("Labbook", "backups")]
    pairs = []
    for src, dst in items:
        if src.is_file():
            pairs.append((src, dst))
        elif src.is_dir():
            for f in src.rglob("*"):
                if f.is_file():
                    pairs.append((f, dst / f.relative_to(src)))
    if not pairs:
        return new, None, True
    try:
        for src, dst in pairs:
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.exists() and dst.stat().st_mtime >= src.stat().st_mtime:
                continue                                 # the copy there is newer: keep it
            shutil.copy2(src, dst)
            if not _same_file(src, dst):
                raise OSError(f"copy of {src.name} differs")
    except Exception as e:
        return path, (f"The lab book could not be moved out of the work OneDrive ({e}). "
                      f"It stays in {old_dir} for now - nothing was deleted; DOMA tries "
                      "again at the next start."), False
    # everything is there: remove it from the work OneDrive
    for src, _ in items:
        try:
            if src.is_dir():
                shutil.rmtree(src)
            elif src.is_file():
                src.unlink()
        except OSError:
            pass
    try:
        if old_dir.is_dir() and not any(old_dir.iterdir()):
            old_dir.rmdir()
    except OSError:
        pass
    return new, (f"Lab book moved from the work OneDrive to your private OneDrive: {new_dir} "
                 f"({len(pairs)} files)."), True


def _uid():
    return uuid.uuid4().hex[:10]


def _now():
    return datetime.now().isoformat(timespec="minutes")


class LabStore(QtCore.QObject):
    changed = Signal()

    def __init__(self, path=None):
        super().__init__()
        self.path = Path(path) if path else None
        self.boxes, self.slides, self.coverslips = [], [], []
        self.library = {"steps": copy.deepcopy(DEFAULT_STEPS), "stainings": []}
        self.settings = {"prefix": "", "capacity": 3, "medium": MEDIA[0], "author": ""}
        self._undo, self._redo = [], []
        self._mtime = None
        self.error = ""
        self.blocked = False            # the file could not be read: never overwrite it
        self._timer = QtCore.QTimer(self, singleShot=True, interval=600)
        self._timer.timeout.connect(self.save)
        self.changed.connect(self._timer.start)

    # ================================================================ persistence
    def to_dict(self):
        return {"version": 1, "boxes": self.boxes, "slides": self.slides,
                "coverslips": self.coverslips, "library": self.library,
                "settings": self.settings}

    def from_dict(self, d, signal=True):
        d = d or {}
        self.boxes = [dict(b) for b in d.get("boxes") or [] if isinstance(b, dict)]
        self.slides = [dict(s) for s in d.get("slides") or [] if isinstance(s, dict)]
        self.coverslips = [dict(c) for c in d.get("coverslips") or [] if isinstance(c, dict)]
        lib = d.get("library") or {}
        self.library = {"steps": [dict(s) for s in lib.get("steps") or []] or
                        copy.deepcopy(DEFAULT_STEPS),
                        "stainings": [dict(s) for s in lib.get("stainings") or []]}
        st = {"prefix": "", "capacity": 3, "medium": MEDIA[0], "author": ""}
        st.update(d.get("settings") or {})
        self.settings = st
        for b in self.boxes:
            b.setdefault("uid", _uid())
            b["slots"] = max(1, int(b.get("slots") or 25))
            b["cols"] = max(1, int(b.get("cols") or 5))
            b.setdefault("name", "Box")
            b.setdefault("location", "")
            b.setdefault("color", BOX_COLORS[0])
        for s in self.slides:
            s.setdefault("uid", _uid())
            s["capacity"] = max(1, int(s.get("capacity") or 3))
            s.setdefault("label", "")
        for c in self.coverslips:
            c.setdefault("uid", _uid())
        if signal:
            self.changed.emit()

    def load(self, path=None):
        """Reads the file (an empty store if it does not exist yet)."""
        if path is not None:
            self.path = Path(path)
        self.error = ""
        self.blocked = False
        if self.path is None:
            self.path = default_store_path()
        try:
            if self.path.exists():
                self.from_dict(json.loads(self.path.read_text(encoding="utf-8")), signal=False)
                self._mtime = self.path.stat().st_mtime
            else:
                self.from_dict({}, signal=False)
                self._mtime = None
        except Exception as e:
            self.error = (f"The slide storage {self.path} could not be read ({e}) – nothing is "
                          "saved until it is fixed (a daily backup is in its 'backups' folder)")
            self.blocked = True
            return False
        self._undo.clear()
        self._redo.clear()
        self.changed.emit()
        self._timer.stop()          # just loaded: nothing to save
        return True

    def save(self):
        """Atomic write + one backup per day (the last 30 are kept)."""
        self._timer.stop()
        if self.path is None or self.blocked:
            return False
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self.path.exists() and self._mtime is not None and \
                    self.path.stat().st_mtime > self._mtime + 1:
                # changed elsewhere (another computer / DOMA window): keep that version
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                shutil.copy2(self.path, self.path.with_name(f"{self.path.stem}_conflict_{stamp}"
                                                            ".json"))
                self.error = ("The slide storage was changed elsewhere meanwhile – that version "
                              f"is kept as {self.path.stem}_conflict_{stamp}.json")
            if self.path.exists():
                bdir = self.path.parent / "backups"
                bdir.mkdir(exist_ok=True)
                bk = bdir / f"{self.path.stem}_{date.today().isoformat()}.json"
                if not bk.exists():
                    shutil.copy2(self.path, bk)
                    old = sorted(bdir.glob(f"{self.path.stem}_*.json"))
                    for f in old[:-30]:
                        try:
                            f.unlink()
                        except OSError:
                            pass
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.to_dict(), indent=1, ensure_ascii=False),
                           encoding="utf-8")
            os.replace(tmp, self.path)
            self._mtime = self.path.stat().st_mtime
            return True
        except Exception as e:
            self.error = f"Could not save the slide storage: {e}"
            return False

    def flush(self):
        if self._timer.isActive():
            self.save()

    # ================================================================ undo
    def checkpoint(self):
        self._undo.append(json.dumps(self.to_dict()))
        del self._undo[:-100]
        self._redo.clear()

    def undo(self):
        if not self._undo:
            return False
        self._redo.append(json.dumps(self.to_dict()))
        self.from_dict(json.loads(self._undo.pop()))
        return True

    def redo(self):
        if not self._redo:
            return False
        self._undo.append(json.dumps(self.to_dict()))
        self.from_dict(json.loads(self._redo.pop()))
        return True

    # ================================================================ lookup
    def box(self, uid):
        return next((b for b in self.boxes if b["uid"] == uid), None)

    def slide(self, uid):
        return next((s for s in self.slides if s["uid"] == uid), None)

    def cs(self, uid):
        return next((c for c in self.coverslips if c["uid"] == uid), None)

    def slides_in(self, box_uid):
        """{slot: slide} of a box; the bench (None): {index: slide} in creation order."""
        if box_uid is None:
            return {i: s for i, s in enumerate(s for s in self.slides if s.get("box") is None)}
        return {int(s["slot"]): s for s in self.slides
                if s.get("box") == box_uid and s.get("slot") is not None}

    def bench(self):
        return [s for s in self.slides if s.get("box") is None]

    def on_slide(self, slide_uid):
        """{pos: coverslip}."""
        return {int(c["pos"]): c for c in self.coverslips
                if c.get("slide") == slide_uid and c.get("pos") is not None}

    def inbox(self):
        return [c for c in self.coverslips if not c.get("slide")]

    def free_slots(self, box_uid):
        b = self.box(box_uid)
        if b is None:
            return []
        used = set(self.slides_in(box_uid))
        return [i for i in range(b["slots"]) if i not in used]

    def where(self, slide):
        """'Box 1 · slot 7 (4 °C fridge)' / 'bench'."""
        b = self.box(slide.get("box"))
        if b is None:
            return "on the bench"
        loc = f" ({b['location']})" if b.get("location") else ""
        return f"{b['name']} · slot {int(slide['slot']) + 1}{loc}"

    def for_experiment(self, exp_uid):
        return [c for c in self.coverslips if c.get("exp_uid") == exp_uid]

    def well_marks(self, exp_uid, plate_uid):
        """{well: 'mounted' | 'cs'} - wells of a plate that already have coverslips."""
        out = {}
        for c in self.coverslips:
            if c.get("exp_uid") == exp_uid and c.get("plate_uid") == plate_uid:
                w = c.get("well")
                if c.get("slide"):
                    out[w] = "mounted"
                else:
                    out.setdefault(w, "cs")
        return out

    # ================================================================ boxes
    def add_box(self, name=None, slots=25, cols=5, location=""):
        n = len(self.boxes) + 1
        names = {b["name"] for b in self.boxes}
        name = name or f"Box {n}"
        while name in names:
            n += 1
            name = f"Box {n}"
        b = {"uid": _uid(), "name": name, "location": location, "slots": int(slots),
             "cols": int(cols), "color": BOX_COLORS[len(self.boxes) % len(BOX_COLORS)],
             "notes": ""}
        self.boxes.append(b)
        self.changed.emit()
        return b["uid"]

    def resize_box(self, uid, slots, cols):
        """New number of slots; slides beyond it go to the bench."""
        b = self.box(uid)
        if b is None:
            return
        b["slots"], b["cols"] = max(1, int(slots)), max(1, int(cols))
        for s in self.slides:
            if s.get("box") == uid and int(s.get("slot") or 0) >= b["slots"]:
                s["box"], s["slot"] = None, None
        self.changed.emit()

    def delete_box(self, uid):
        """The slides of the box go to the bench."""
        b = self.box(uid)
        if b is None:
            return
        for s in self.slides:
            if s.get("box") == uid:
                s["box"], s["slot"] = None, None
        self.boxes.remove(b)
        self.changed.emit()

    # ================================================================ slides
    def next_label(self, day=None, prefix=None, taken=()):
        """'DL261111-3': prefix + yymmdd + running number of that day."""
        day = day or date.today()
        if isinstance(day, str):
            try:
                day = date.fromisoformat(day[:10])
            except ValueError:
                day = date.today()
        prefix = self.settings.get("prefix") if prefix is None else prefix
        if not prefix:
            prefix = initials(self.settings.get("author", ""))
        base = f"{prefix}{day.strftime('%y%m%d')}-"
        used = {s.get("label") for s in self.slides} | set(taken)
        n = 1
        while f"{base}{n}" in used:
            n += 1
        return f"{base}{n}"

    def add_slide(self, box=None, slot=None, label=None, exp_uid="", exp_title="",
                  capacity=None, medium=None, emit=True):
        if box is not None:
            free = self.free_slots(box)
            if slot is None or slot not in free:
                slot = free[0] if free else None
            if slot is None:
                box = None      # box full -> bench
        s = {"uid": _uid(), "label": label or self.next_label(), "box": box,
             "slot": slot if box is not None else None, "date": date.today().isoformat(),
             "capacity": int(capacity or self.settings.get("capacity") or 3),
             "medium": medium if medium is not None else self.settings.get("medium", ""),
             "notes": "", "exp_uid": exp_uid, "exp_title": exp_title}
        self.slides.append(s)
        if emit:
            self.changed.emit()
        return s["uid"]

    def move_slide(self, uid, box, slot):
        """Into a box slot (or the bench: box None); an occupied slot swaps."""
        s = self.slide(uid)
        if s is None:
            return False
        if box is not None:
            b = self.box(box)
            if b is None or not (0 <= int(slot) < b["slots"]):
                return False
            other = self.slides_in(box).get(int(slot))
            if other is not None and other is not s:
                other["box"], other["slot"] = s.get("box"), s.get("slot")
            s["box"], s["slot"] = box, int(slot)
        else:
            s["box"], s["slot"] = None, None
        self.changed.emit()
        return True

    def delete_slide(self, uid):
        """The coverslips go back to 'to mount'."""
        s = self.slide(uid)
        if s is None:
            return
        for c in self.coverslips:
            if c.get("slide") == uid:
                c["slide"], c["pos"] = None, None
        self.slides.remove(s)
        self.changed.emit()

    def set_capacity(self, uid, n):
        s = self.slide(uid)
        if s is None:
            return
        n = max(1, min(12, int(n)))
        s["capacity"] = n
        for c in self.coverslips:      # coverslips beyond the new size: back to 'to mount'
            if c.get("slide") == uid and int(c.get("pos") or 0) >= n:
                c["slide"], c["pos"] = None, None
        self.changed.emit()

    # ================================================================ coverslips
    def mount(self, cs_uids, slide_uid, pos=None):
        """Puts coverslips on a slide, from `pos` (or the first free place) on. One
        coverslip on an occupied place swaps with it. Returns the uids that were placed."""
        s = self.slide(slide_uid)
        if s is None:
            return []
        cs_list = [c for c in (self.cs(u) for u in cs_uids) if c is not None]
        if not cs_list:
            return []
        occ = self.on_slide(slide_uid)
        cap = int(s["capacity"])
        if len(cs_list) == 1 and pos is not None and 0 <= pos < cap:
            c = cs_list[0]
            other = occ.get(int(pos))
            if other is c:
                return [c["uid"]]
            if other is not None:
                other["slide"], other["pos"] = c.get("slide"), c.get("pos")
            c["slide"], c["pos"] = slide_uid, int(pos)
            self.changed.emit()
            return [c["uid"]]
        moving = {c["uid"] for c in cs_list}
        free = [i for i in range(cap) if i not in occ or occ[i]["uid"] in moving]
        if pos is not None:
            free = [i for i in free if i >= pos] + [i for i in free if i < pos]
        placed = []
        for c in cs_list:
            if c.get("slide") == slide_uid and c.get("pos") in free and len(cs_list) == 1:
                placed.append(c["uid"])
                continue
            if not free:
                break
            p = free.pop(0)
            c["slide"], c["pos"] = slide_uid, p
            placed.append(c["uid"])
        if placed:
            self.changed.emit()
        return placed

    def unmount(self, cs_uids):
        for u in cs_uids:
            c = self.cs(u)
            if c is not None:
                c["slide"], c["pos"] = None, None
        self.changed.emit()

    def delete_coverslips(self, cs_uids):
        drop = set(cs_uids)
        self.coverslips = [c for c in self.coverslips if c["uid"] not in drop]
        self.changed.emit()

    def make_coverslips(self, plan, plate_uid, wells, per_well=1, skip_existing=True):
        """Coverslips from wells of a plan (sample, condition, staining of the well).
        Returns (created uids, wells skipped because they already have coverslips)."""
        plate = plan.plate(plate_uid)
        if plate is None:
            return [], []
        have = set()
        if skip_existing:
            have = {c.get("well") for c in self.coverslips
                    if c.get("exp_uid") == plan.uid and c.get("plate_uid") == plate_uid}
        multi = len(plan.plates) > 1
        created, skipped = [], []
        rows = sorted((well_rc(w), w) for w in wells if well_rc(w))
        for _, w in rows:
            v = plate["wells"].get(w, {})
            if v.get("x"):
                continue
            if w in have:
                skipped.append(w)
                continue
            for k in range(max(1, int(per_well))):
                lab = short_well(w) + (f"/{k + 1}" if per_well > 1 else "")
                if multi:
                    lab = f"{plate['name']} · {lab}"
                c = {"uid": _uid(), "label": lab, "slide": None, "pos": None,
                     "exp_uid": plan.uid, "plate_uid": plate_uid, "well": w,
                     "notes": "", "created": _now()}
                self._fill_from_plan(c, plan)
                self.coverslips.append(c)
                created.append(c["uid"])
        if created:
            self.changed.emit()
        return created, skipped

    @staticmethod
    def _fill_from_plan(c, plan):
        """Copies what the plan says about the well of a coverslip. True if it changed."""
        plate = plan.plate(c.get("plate_uid"))
        if plate is None:
            return False
        v = plate["wells"].get(c.get("well"), {})
        new = {"exp_title": plan.title, "exp_date": plan.date, "plate": plate["name"],
               "s": v.get("s", ""), "c": v.get("c", ""), "t": v.get("t", ""),
               "s_color": plan.color("s", v["s"]) if v.get("s") else "",
               "c_color": plan.color("c", v["c"]) if v.get("c") else "",
               "t_color": plan.color("t", v["t"]) if v.get("t") else ""}
        st = plan.entry("t", v.get("t")) if v.get("t") else None
        new["stain"] = copy.deepcopy(st.get("items", [])) if st else []
        changed = any(c.get(k) != val for k, val in new.items())
        c.update(new)
        return changed

    def sync_plan(self, plan):
        """Coverslips of this experiment follow the plan (sample, condition, staining)."""
        if not getattr(plan, "uid", None):
            return False
        changed = False
        for c in self.coverslips:
            if c.get("exp_uid") == plan.uid and not c.get("manual"):
                changed |= self._fill_from_plan(c, plan)
        for s in self.slides:
            if s.get("exp_uid") == plan.uid and s.get("exp_title") != plan.title:
                s["exp_title"] = plan.title
                changed = True
        if changed:
            self.changed.emit()
        return changed

    def auto_mount(self, cs_uids, capacity=None, box_uid=None, group_by="", start_slot=None,
                   medium=None):
        """Puts the coverslips on new slides (`capacity` per slide, a new slide whenever
        the group - sample / condition / staining - changes) and the slides into the free
        slots of a box (from start_slot on; the bench when it is full or no box is given).
        Returns the uids of the new slides."""
        cap = int(capacity or self.settings.get("capacity") or 3)
        cs_list = [c for c in (self.cs(u) for u in cs_uids) if c is not None]
        if not cs_list:
            return []

        def okey(c):
            return (c.get("exp_uid") or "", c.get("plate") or "",
                    well_rc(c.get("well")) or (99, 99), c.get("label", ""))
        cs_list.sort(key=okey)
        if group_by in ("s", "c", "t"):
            order = []
            for c in cs_list:
                if c.get(group_by, "") not in order:
                    order.append(c.get(group_by, ""))
            cs_list.sort(key=lambda c: order.index(c.get(group_by, "")))
        chunks, cur = [], []
        for c in cs_list:
            if cur and (len(cur) >= cap or (group_by and
                                            c.get(group_by, "") != cur[-1].get(group_by, ""))):
                chunks.append(cur)
                cur = []
            cur.append(c)
        if cur:
            chunks.append(cur)
        free = self.free_slots(box_uid) if box_uid else []
        if start_slot is not None:
            free = [i for i in free if i >= start_slot] + [i for i in free if i < start_slot]
        new, taken = [], []
        for ch in chunks:
            slot = free.pop(0) if free else None
            exp = ch[0]
            uid = self.add_slide(box_uid if slot is not None else None, slot,
                                 label=self.next_label(taken=taken), exp_uid=exp.get("exp_uid", ""),
                                 exp_title=exp.get("exp_title", ""), capacity=cap,
                                 medium=medium, emit=False)
            taken.append(self.slide(uid)["label"])
            for i, c in enumerate(ch):
                c["slide"], c["pos"] = uid, i
            new.append(uid)
        self.changed.emit()
        return new

    # ================================================================ search
    def search(self, text):
        """Slides whose label, experiment, box or coverslips (sample, condition, staining,
        antibody …) contain all words of `text`. Returns [slide uid]."""
        words = [w for w in str(text or "").lower().split() if w]
        if not words:
            return []
        out = []
        for s in self.slides:
            b = self.box(s.get("box")) or {}
            parts = [s.get("label", ""), s.get("notes", ""), s.get("medium", ""),
                     s.get("exp_title", ""), s.get("date", ""), b.get("name", ""),
                     b.get("location", "")]
            for c in self.on_slide(s["uid"]).values():
                parts += [c.get(k, "") for k in ("label", "well", "s", "c", "t", "plate",
                                                  "exp_title", "notes")]
                for it in c.get("stain") or []:
                    parts += [str(v) for v in it.values()]
            hay = " ".join(str(p) for p in parts).lower()
            if all(w in hay for w in words):
                out.append(s["uid"])
        return out


def stain_text(items, kinds=None, sep=", "):
    """'anti-α-Tubulin (mouse) 1:500, Hoechst 1:1000'."""
    out = []
    for it in items or []:
        if kinds and it.get("kind") not in kinds:
            continue
        name = it.get("reagent") or it.get("target") or ""
        if not name:
            continue
        extra = []
        if it.get("host"):
            extra.append(it["host"])
        if it.get("fluor") and it["fluor"].lower() not in name.lower():
            extra.append(it["fluor"])
        txt = name + (f" ({', '.join(extra)})" if extra else "")
        if it.get("dilution"):
            txt += f" {it['dilution']}"
        out.append(txt)
    return sep.join(out)


def wells_text(wells):
    """Wells as blocks: ['A01','A02','B01','B02','C05'] -> 'A1–B2, C5' (a block 'A1–B2' is
    the rectangle from A1 to B2, like on the plate)."""
    rows = {}
    for rc in sorted({well_rc(w) for w in wells if well_rc(w)}):
        rows.setdefault(rc[0], []).append(rc[1])
    runs = {}
    for r, cs in rows.items():
        lst, i = [], 0
        while i < len(cs):
            j = i
            while j + 1 < len(cs) and cs[j + 1] == cs[j] + 1:
                j += 1
            lst.append((cs[i], cs[j]))
            i = j + 1
        runs[r] = lst
    rects, open_ = [], {}          # rows with the same column run grow into one block
    for r in sorted(runs):
        nxt = {}
        for run in runs[r]:
            k = open_.get(run)
            if k is not None and rects[k][1] == r - 1:
                rects[k] = (rects[k][0], r, run[0], run[1])
            else:
                rects.append((r, r, run[0], run[1]))
                k = len(rects) - 1
            nxt[run] = k
        open_ = nxt
    out = []
    for r0, r1, c0, c1 in sorted(rects):
        a, b = short_well(well_name(r0, c0)), short_well(well_name(r1, c1))
        out.append(a if (r0, c0) == (r1, c1) else f"{a}–{b}")
    return ", ".join(out)


def natural_key(text):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", str(text or ""))]
