"""The lab book: one JSON file per entry (an experiment or a day) in OneDrive/DOMA/Labbook.

An entry is what the plan model holds (title, date, plates, protocol, stainings, aim,
results, analyses …) plus kind / created / modified. One file per entry keeps OneDrive
syncing simple and a damaged file never takes the others with it. Deleted entries are
moved to Labbook/deleted."""

import json
import os
import shutil
import uuid
from datetime import date, datetime
from pathlib import Path

KINDS = {"experiment": "Experiment", "day": "Day"}


def _now():
    return datetime.now().isoformat(timespec="seconds")


class EntryStore:
    def __init__(self, folder):
        self.folder = Path(folder)
        self._index = None          # uid -> header (title, date, kind, exp_id, modified …)
        self.error = ""

    # ---------------------------------------------------------------- files
    def path(self, uid):
        return self.folder / f"{uid}.json"

    def files_dir(self, uid, make=True):
        """Folder for the files of an entry (graphs, tables, QC reports of its results)."""
        p = self.folder / "files" / uid
        if make:
            p.mkdir(parents=True, exist_ok=True)
        return p

    def _read(self, p):
        return json.loads(Path(p).read_text(encoding="utf-8"))

    @staticmethod
    def header(d):
        samples = ", ".join(e.get("name", "") for e in (d.get("samples") or [])[:6])
        return {"uid": d.get("uid", ""), "title": d.get("title", ""), "date": d.get("date", ""),
                "kind": d.get("kind") or "experiment", "exp_id": d.get("exp_id", ""),
                "modified": d.get("modified", ""), "created": d.get("created", ""),
                "samples": samples, "tags": d.get("tags") or [],
                "elab": (d.get("elab") or {}).get("id")}

    def scan(self):
        """Reads the headers of all entries (cheap: one small JSON per entry)."""
        idx = {}
        if self.folder.is_dir():
            for p in self.folder.glob("*.json"):
                try:
                    d = self._read(p)
                except Exception as e:
                    self.error = f"Could not read {p.name}: {e}"
                    continue
                if d.get("uid"):
                    idx[d["uid"]] = self.header(d)
        self._index = idx
        return idx

    def index(self):
        return self._index if self._index is not None else self.scan()

    def headers(self):
        """Newest first (date, then last change)."""
        return sorted(self.index().values(),
                      key=lambda h: (h.get("date") or "", h.get("modified") or ""), reverse=True)

    def exists(self, uid):
        return uid in self.index()

    def load(self, uid):
        return self._read(self.path(uid))

    def save(self, d):
        """Writes an entry (atomic). Returns the file."""
        d = dict(d)
        if not d.get("uid"):
            d["uid"] = uuid.uuid4().hex[:12]
        d.setdefault("created", _now())
        d["modified"] = _now()
        self.folder.mkdir(parents=True, exist_ok=True)
        p = self.path(d["uid"])
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)
        self.index()[d["uid"]] = self.header(d)
        return p

    def delete(self, uid):
        """Moves the file to Labbook/deleted (nothing is lost)."""
        p = self.path(uid)
        if p.exists():
            dd = self.folder / "deleted"
            dd.mkdir(parents=True, exist_ok=True)
            shutil.move(str(p), str(dd / p.name))
        self.index().pop(uid, None)

    # ---------------------------------------------------------------- new entries
    @staticmethod
    def new_entry(kind="experiment", author="", title=""):
        today = date.today()
        if not title:
            title = today.strftime("%A, %d %B %Y") if kind == "day" else "New experiment"
        return {"uid": uuid.uuid4().hex[:12], "kind": kind, "title": title,
                "date": today.isoformat(), "author": author, "created": _now(),
                "plates": [], "samples": [], "conditions": [], "stainings": [], "steps": [],
                "analyses": []}

    def day_entry(self, day=None):
        """uid of the day entry of a date (None if there is none)."""
        day = (day or date.today()).isoformat()
        for h in self.index().values():
            if h.get("kind") == "day" and h.get("date") == day:
                return h["uid"]
        return None
