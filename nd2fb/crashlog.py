"""Crash protection and reports.

* Python errors anywhere (also in background threads and Qt slots) are written to
  logs/errors.log; DOMA keeps running and shows a short message.
* Hard crashes (access violations, aborts - e.g. when the computer runs out of memory) are
  caught by faulthandler, which writes the stack of every thread to logs/crash.log.
* A flag file marks a running session; if it is still there at the next start, DOMA was
  closed unexpectedly and offers the report.
Logs: %LOCALAPPDATA%\\DOMA\\logs (Windows), ~/Library/Logs/DOMA (macOS)."""

import atexit
import datetime
import faulthandler
import time
import os
import sys
import threading
import traceback
from pathlib import Path

_st = {"dir": None, "fault": None, "flag": None, "ui": None, "version": ""}
MAX_LOG = 2_000_000


def log_dir():
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        d = base / "DOMA" / "logs"
    elif sys.platform == "darwin":
        d = Path.home() / "Library" / "Logs" / "DOMA"
    else:
        d = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / \
            "DOMA" / "logs"
    return d


def _now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _open_log(name):
    p = _st["dir"] / name
    try:
        if p.exists() and p.stat().st_size > MAX_LOG:
            p.replace(p.with_suffix(".old.log"))
    except OSError:
        pass
    return open(p, "a", encoding="utf-8", buffering=1)


def _mem_line():
    try:
        from .sysutil import fmt_gb, mem_info, process_rss
        tot, av = mem_info()
        return (f"memory: DOMA {fmt_gb(process_rss())}, free {fmt_gb(av)} of "
                f"{fmt_gb(tot)}")
    except Exception:
        return "memory: ?"


def _pid_alive(pid):
    """Is a process with this id running? (never sends a signal - on Windows os.kill would
    end the process)."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        try:
            import ctypes
            k = ctypes.windll.kernel32
            h = k.OpenProcess(0x1000, False, pid)        # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return False
            code = ctypes.c_ulong()
            ok = k.GetExitCodeProcess(h, ctypes.byref(code))
            k.CloseHandle(h)
            return bool(ok) and code.value == 259         # STILL_ACTIVE
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def install(version=""):
    """Call once at start. Returns the info of the previous session if it crashed, else
    None."""
    d = log_dir()
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    _st["dir"], _st["version"] = d, version
    # one flag per running DOMA: a flag whose process is gone = that session crashed
    flag = d / f"running_{os.getpid()}.flag"
    prev = None
    try:
        for f in list(d.glob("running*.flag")):
            if f == flag:
                continue
            txt = f.read_text(encoding="utf-8", errors="replace").strip() or "?"
            try:
                pid = int(txt.split()[0])
            except (ValueError, IndexError):
                pid = -1
            if pid > 0 and _pid_alive(pid):
                continue                     # another DOMA window is running
            prev = prev or txt
            try:
                f.unlink()
            except OSError:
                pass
        flag.write_text(f"{os.getpid()} {_now()} DOMA {version}", encoding="utf-8")
    except OSError:
        pass
    _st["flag"] = flag
    try:
        f = _open_log("crash.log")
        f.write(f"\n===== DOMA {version} started {_now()} (pid {os.getpid()}) =====\n"
                f"{_mem_line()}\n")
        faulthandler.enable(file=f, all_threads=True)
        _st["fault"] = f
    except Exception:
        pass
    sys.excepthook = _excepthook
    threading.excepthook = _thread_excepthook
    atexit.register(clean_exit)
    return prev


def clean_exit():
    try:
        faulthandler.cancel_dump_traceback_later()
    except Exception:
        pass
    try:
        if _st["fault"] is not None:
            _st["fault"].write(f"----- closed normally {_now()}\n")
        if _st["flag"] is not None and _st["flag"].exists():
            _st["flag"].unlink()
    except Exception:
        pass


def set_ui_callback(fn):
    """fn(text, is_memory) - shows a short message (must be thread-safe, e.g. a signal)."""
    _st["ui"] = fn


def note(text):
    """A line in crash.log (e.g. memory warnings) - helps to explain a later crash."""
    f = _st["fault"]
    if f is not None:
        try:
            f.write(f"{_now()} {text}\n")
        except Exception:
            pass


def log_exception(etype, value, tb, where=""):
    text = "".join(traceback.format_exception(etype, value, tb))
    if _st["dir"] is not None:
        try:
            with _open_log("errors.log") as f:
                f.write(f"\n--- {_now()} DOMA {_st['version']} {where}\n{_mem_line()}\n{text}")
        except Exception:
            pass
    return text


def _report(etype, value, tb, where):
    log_exception(etype, value, tb, where)
    ui = _st["ui"]
    if ui is not None:
        mem = isinstance(value, MemoryError) or "out of memory" in str(value).lower()
        try:
            ui(f"{etype.__name__}: {value}", mem)
        except Exception:
            pass


def _excepthook(etype, value, tb):
    if issubclass(etype, KeyboardInterrupt):
        sys.__excepthook__(etype, value, tb)
        return
    _report(etype, value, tb, "(main thread)")
    sys.__excepthook__(etype, value, tb)


def _thread_excepthook(args):
    if args.exc_type is SystemExit:
        return
    _report(args.exc_type, args.exc_value, args.exc_traceback,
            f"(thread {getattr(args.thread, 'name', '?')})")


def qt_message_handler(mode, context, message):
    """Qt warnings: memory problems and critical messages go into crash.log."""
    from PySide6 import QtCore
    low = str(message).lower()
    if mode in (QtCore.QtMsgType.QtCriticalMsg, QtCore.QtMsgType.QtFatalMsg) or \
            "memory" in low or "null image" in low:
        note(f"Qt: {message}")
    if mode == QtCore.QtMsgType.QtFatalMsg:
        note(_mem_line())


HANG_SECONDS = 10


def hang_heartbeat():
    """Called every 2 s by the window. If the window does not answer for HANG_SECONDS,
    faulthandler's own watchdog (it runs without Python, so it also works while Python is
    blocked) writes the stack of every thread to crash.log - that shows where DOMA hung."""
    f = _st.get("fault")
    if f is None:
        return
    now = time.monotonic()
    last = _st.get("beat")
    _st["beat"] = now
    if last is not None and now - last > HANG_SECONDS:
        note(f"DOMA did not respond for {now - last:.0f} s (stack above, after 'Timeout')")
    try:
        faulthandler.dump_traceback_later(HANG_SECONDS, repeat=False, file=f, exit=False)
    except Exception:
        pass


def previous_report(max_lines=60):
    """Tail of crash.log from the last session that did not close normally."""
    p = (_st["dir"] or log_dir()) / "crash.log"
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    starts = [i for i, ln in enumerate(lines) if ln.startswith("===== DOMA")]
    if len(starts) < 2:
        return ""
    seg = lines[starts[-2]:starts[-1]]
    return "\n".join(seg[-max_lines:])
