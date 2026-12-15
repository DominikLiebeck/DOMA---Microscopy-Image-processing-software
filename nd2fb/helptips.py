"""Explanations on hover: every control can show a short explanation of what it does.

Help › Explanations on Hover switches them on or off (on by default). The explanations live
in helptexts.HELP; a control finds its text by
  * the attribute it is stored in:   "<OwnerClass>.<attribute>"  (e.g. "Volume3DWindow.sp_zscale")
  * a main window action:            "action:<key>"               (e.g. "action:crop")
  * its visible text:                "text:<text>"                (e.g. "text:Copy to all")
The short tooltip a control already has stays on top; the explanation is added below it."""

import html
import re

from PySide6 import QtCore, QtWidgets

_STATE = {"on": True, "win": None, "owners": []}
_HELP = None
WIDTH = 380


def help_texts():
    global _HELP
    if _HELP is None:
        from .helptexts import HELP
        _HELP = HELP
    return _HELP


def enabled():
    return _STATE["on"]


def set_enabled(on):
    _STATE["on"] = bool(on)


def add_owner(obj):
    """Objects whose attributes name controls (controllers that are not widgets)."""
    if all(o is not obj for o in _STATE["owners"]):
        _STATE["owners"].append(obj)


def _clean(text):
    t = re.sub(r"<[^>]+>", "", str(text or ""))
    t = t.replace("&", "").replace("…", "").replace("...", "")
    t = re.sub(r"\s+", " ", t).strip(" :▾▸›→✕✓")
    return t.strip()


def _candidates(w):
    """Objects whose attributes may hold w: its ancestors, their controllers, the window."""
    seen, out = set(), []

    def add(o):
        if o is not None and id(o) not in seen and hasattr(o, "__dict__"):
            seen.add(id(o))
            out.append(o)
    p = w
    depth = 0
    while p is not None and depth < 40:
        add(p)
        for name in ("ctrl", "page", "win", "lb", "controller", "owner"):
            add(getattr(p, name, None) if hasattr(p, "__dict__") and name in vars(p) else None)
        try:
            p = p.parentWidget() if isinstance(p, QtWidgets.QWidget) else p.parent()
        except RuntimeError:
            break
        depth += 1
    win = _STATE.get("win")
    if win is not None:
        add(win)
        for name in ("ana", "cls", "labbook", "plan_page"):
            add(getattr(win, name, None))
    for o in list(_STATE["owners"]):
        add(o)
    return out


def _attr_keys(w):
    keys = []
    for o in _candidates(w):
        try:
            items = list(vars(o).items())
        except TypeError:
            continue
        for name, v in items:
            if v is w and not name.startswith("__"):
                keys.append(f"{type(o).__name__}.{name}")
            elif isinstance(v, dict) and len(v) < 80:
                for k2, v2 in v.items():
                    if v2 is w:
                        keys.append(f"{type(o).__name__}.{name}[{k2}]")
            elif isinstance(v, list) and len(v) < 80:
                for v2 in v:
                    if v2 is w:
                        keys.append(f"{type(o).__name__}.{name}[]")
                    elif isinstance(v2, dict) and len(v2) < 20:
                        for k3, v3 in v2.items():
                            if v3 is w:
                                keys.append(f"{type(o).__name__}.{name}[][{k3}]")
    return keys


def _action_key(act):
    win = _STATE.get("win")
    if win is not None:
        for k, a in getattr(win, "A", {}).items():
            if a is act:
                return f"action:{k}"
    return None


def keys_for(w, act=None):
    """All keys a control could have, most specific first."""
    keys = []
    prop = w.property("help_key") if isinstance(w, QtCore.QObject) else None
    if prop:
        keys.append(str(prop))
    if act is None and isinstance(w, QtWidgets.QToolButton) and w.defaultAction() is not None:
        act = w.defaultAction()
    if act is not None:
        k = _action_key(act)
        if k:
            keys.append(k)
        t = _clean(act.text())
        if t:
            keys.append(f"text:{t}")
    if act is None:
        keys += _attr_keys(w)
        text = ""
        if isinstance(w, (QtWidgets.QAbstractButton, QtWidgets.QGroupBox)):
            text = w.text() if hasattr(w, "text") else w.title()
        elif isinstance(w, QtWidgets.QLabel):
            text = w.text()
        t = _clean(text)
        if t:
            keys.append(f"text:{t}")
        # a field next to its label: "label:<label text>"
        lab = _buddy_label(w)
        if lab:
            keys.append(f"label:{lab}")
    return keys


def _buddy_label(w):
    """Text of the label left of a field in a form / grid (e.g. 'Z stretch' for its spin box)."""
    par = w.parentWidget()
    if par is None or par.layout() is None:
        return ""
    lay = par.layout()
    stack = [lay]
    while stack:
        l = stack.pop()
        if isinstance(l, QtWidgets.QFormLayout):
            lab = l.labelForField(w)
            if isinstance(lab, QtWidgets.QLabel):
                return _clean(lab.text())
        if isinstance(l, QtWidgets.QGridLayout):
            i = l.indexOf(w)
            if i >= 0:
                r, c, _rs, _cs = l.getItemPosition(i)
                if c > 0:
                    it = l.itemAtPosition(r, c - 1)
                    if it is not None and isinstance(it.widget(), QtWidgets.QLabel):
                        return _clean(it.widget().text())
        if isinstance(l, QtWidgets.QBoxLayout):
            i = l.indexOf(w)
            if i > 0:
                it = l.itemAt(i - 1)
                if it is not None and isinstance(it.widget(), QtWidgets.QLabel):
                    return _clean(it.widget().text())
        for k in range(l.count()):
            sub = l.itemAt(k).layout()
            if sub is not None:
                stack.append(sub)
    return ""


def _raw_text(w, act):
    if act is not None:
        return _clean(act.text())
    if isinstance(w, QtWidgets.QAbstractButton):
        return _clean(w.text())
    return ""


def explanation(w, act=None):
    texts = help_texts()
    keys = keys_for(w, act)
    named = [k for k in keys if not k.startswith(("text:", "label:"))]
    for k in named:
        if k in texts:
            return texts[k]
    raw = _raw_text(w, act)          # generated texts, e.g. "Colocalization (DAPI vs GFP)"
    if raw:
        for k, v in texts.items():
            if k.startswith("start:") and raw.startswith(k[6:]):
                return v
    for k in keys:
        if k in texts:
            return texts[k]
    for k in keys:                       # "Owner.attr[item]" -> "Owner.attr"
        base = re.sub(r"\[[^\]]*\]$", "", k)
        if base != k and base in texts:
            return texts[base]
    return None


def _title_of(w, act):
    if act is not None:
        return _clean(act.text())
    if isinstance(w, QtWidgets.QAbstractButton):
        return _clean(w.text())
    if isinstance(w, QtWidgets.QGroupBox):
        return _clean(w.title())
    return ""


def compose(short, expl, title=""):
    """Rich-text tooltip: the short tooltip (as before), the explanation below it."""
    parts = []
    s = str(short or "").strip()
    is_html = bool(re.search(r"<[a-zA-Z/][^>]*>", s))
    if s:
        parts.append(s if is_html else html.escape(s).replace("\n", "<br>"))
    elif title:
        parts.append(f"<b>{html.escape(title)}</b>")
    if expl:
        parts.append(f"<span style='color:#9fb4cc'>{expl}</span>")
    body = "<br><br>".join(parts) if s and expl else "<br>".join(parts)
    return f"<table width='{WIDTH}'><tr><td>{body}</td></tr></table>"


class _Filter(QtCore.QObject):
    def eventFilter(self, obj, ev):
        if ev.type() != QtCore.QEvent.ToolTip or not _STATE["on"]:
            return False
        try:
            return self._tip(obj, ev)
        except Exception:
            return False

    def _tip(self, obj, ev):
        if not isinstance(obj, QtWidgets.QWidget):
            return False
        act = None
        target = obj
        if isinstance(obj, QtWidgets.QMenu):
            act = obj.actionAt(ev.pos())
            if act is None or act.isSeparator() or act.menu() is not None:
                return False
            short = act.toolTip() if act.toolTip() != _clean(act.text()) and \
                act.toolTip() != act.text().replace("&", "") else ""
        else:
            # spin box / combo box internals: use the outer control
            for _ in range(3):
                par = target.parentWidget()
                if par is not None and isinstance(par, (QtWidgets.QAbstractSpinBox,
                                                        QtWidgets.QComboBox)):
                    target = par
                else:
                    break
            short = target.toolTip()
            if isinstance(target, QtWidgets.QToolButton) and target.defaultAction() is not None:
                act = target.defaultAction()
                short = short or act.toolTip()
        expl = explanation(target, act)
        if not expl:
            return False
        QtWidgets.QToolTip.showText(ev.globalPos(), compose(short, expl, _title_of(target, act)),
                                    obj)
        return True


_FILTER = None


def install(app, win, on=True):
    """Explanations for the whole application (Help › Explanations on Hover switches them)."""
    global _FILTER
    _STATE["win"] = win
    _STATE["on"] = bool(on)
    if _FILTER is None:
        _FILTER = _Filter()
        app.installEventFilter(_FILTER)
    return _FILTER


def show_menu_tooltips(menubar):
    """Menus show the tooltip / explanation of their entries too."""
    for a in menubar.actions():
        m = a.menu()
        if m is not None:
            m.setToolTipsVisible(True)
            for sub in m.actions():
                if sub.menu() is not None:
                    sub.menu().setToolTipsVisible(True)
