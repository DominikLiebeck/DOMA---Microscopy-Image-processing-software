"""Updates: the installed program remembers the source folder it was built from
(build_info.json next to DOMA.exe on Windows, in ~/Library/Application Support/DOMA on macOS).
When the files in that folder change (e.g. a new version was copied there or arrived via
OneDrive), DOMA offers to rebuild and reinstall itself from it."""

import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

BUILD_INFO = "build_info.json"
INSTALLER = "install_mac.command" if sys.platform == "darwin" else "install_windows.ps1"


def _source_files(src):
    src = Path(src)
    files = [src / "doma.py", src / "requirements.txt", src / "install_windows.ps1",
             src / "install_mac.command"]
    files += sorted((src / "nd2fb").glob("*.py"))
    files += sorted((src / "plato").rglob("*.py"))
    files += sorted((src / "assets").glob("*"))
    return [f for f in files if f.is_file()]


def source_fingerprint(src):
    """sha256 over the names and contents of all files the program is built from."""
    h = hashlib.sha256()
    src = Path(src)
    for f in _source_files(src):
        h.update(str(f.relative_to(src)).replace("\\", "/").encode())
        data = f.read_bytes()
        if f.suffix in (".py", ".txt", ".ps1", ".command"):
            data = data.replace(b"\r\n", b"\n")          # line endings do not count
        h.update(hashlib.sha256(data).digest())
    return h.hexdigest()


def source_version(src):
    try:
        text = (Path(src) / "nd2fb" / "__init__.py").read_text(encoding="utf-8")
        m = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', text)
        return m.group(1) if m else "?"
    except Exception:
        return "?"


def write_build_info(src, out_dir):
    """Called by the installer after building: stores where the program came from."""
    info = {"source": str(Path(src).resolve()), "fingerprint": source_fingerprint(src),
            "version": source_version(src), "built": datetime.now().isoformat(timespec="seconds")}
    Path(out_dir, BUILD_INFO).write_text(json.dumps(info, indent=1), encoding="utf-8")
    return info


def installed_info():
    if not getattr(sys, "frozen", False):
        return None
    if sys.platform == "darwin":            # the signed app bundle itself is never modified
        from .sysutil import support_dir
        f = support_dir() / BUILD_INFO
    else:
        f = Path(sys.executable).parent / BUILD_INFO
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return None


def _scan_roots(src):
    """Where new versions are looked for: the folder that holds the source folder, and one
    level higher when the source is an unpacked zip (…\\DOMA_3.19.2\\DOMA)."""
    src = Path(src)
    roots = [src.parent]
    if src.parent.name.upper().startswith("DOMA") and src.parent.parent != src.parent:
        roots.append(src.parent.parent)
    return [r for r in roots if r.is_dir()]


def _is_source(d):
    return (d / INSTALLER).is_file() and (d / "nd2fb" / "__init__.py").is_file()


def _zip_version(z):
    import zipfile
    try:
        with zipfile.ZipFile(z) as zf:
            for n in zf.namelist():
                if n.replace("\\", "/").endswith("nd2fb/__init__.py") and n.count("/") <= 3:
                    m = re.search(r'APP_VERSION\s*=\s*"([^"]+)"',
                                  zf.read(n).decode("utf-8", "replace"))
                    if m:
                        return m.group(1)
    except Exception:
        pass
    return ""


def _unpack_zip(z):
    """A DOMA_x.zip next to the source folder -> unpacked once into the DOMA data folder."""
    import shutil
    import zipfile
    from .sysutil import support_dir
    z = Path(z)
    work = Path(support_dir()) / "updates" / re.sub(r"[^A-Za-z0-9._-]", "_", z.stem)
    stamp = f"{z.stat().st_size}-{int(z.stat().st_mtime)}"
    mark = work / ".from_zip"
    if not (mark.exists() and mark.read_text() == stamp):
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(z) as zf:
            _safe_extract(zf, work / "src")
        mark.write_text(stamp)
    found = sorted((p.parent for p in (work / "src").rglob(INSTALLER) if _is_source(p.parent)),
                   key=lambda p: len(p.parts))
    return found[0] if found else None


def find_newer(src, installed):
    """The newest DOMA (folder or DOMA_*.zip) next to the source folder that is newer than
    the installed version: (version, folder or zip path) or None."""
    best = None
    seen = set()
    for root in _scan_roots(src):
        try:
            entries = list(root.iterdir())
        except OSError:
            continue
        for e in entries:
            cands = []
            if e.is_dir():
                cands = [e, e / "DOMA"]
            elif e.suffix.lower() == ".zip" and e.name.upper().startswith("DOMA"):
                v = _zip_version(e)
                if v and newer(v, installed) and (best is None or newer(v, best[0])):
                    best = (v, e)
                continue
            for d in cands:
                try:
                    key = str(d.resolve()).lower()
                    if key in seen or not _is_source(d):
                        continue
                except OSError:
                    continue
                seen.add(key)
                v = source_version(d)
                if newer(v, installed) and (best is None or newer(v, best[0]) or
                                            (v == best[0] and best[1].suffix == ".zip")):
                    best = (v, d)
    return best


def check():
    """{"status": "source" | "unknown" | "missing" | "current" | "update", ...}"""
    from . import APP_VERSION
    if not getattr(sys, "frozen", False):
        return {"status": "source", "installed": APP_VERSION}
    info = installed_info()
    if not info:
        return {"status": "unknown", "installed": APP_VERSION}
    src = info.get("source", "")
    installed = info.get("version", APP_VERSION)
    res = {"installed": installed, "source": src, "built": info.get("built", "")}
    status = "missing"
    if src and (Path(src) / INSTALLER).exists():
        try:
            fp = source_fingerprint(src)
            res["available"] = source_version(src)
            status = "current" if fp == info.get("fingerprint") else "update"
        except Exception as e:
            res["error"] = str(e)
    if status != "update" and src:
        # a newer DOMA copied next to it (another folder or a DOMA_x.zip)?
        try:
            hit = find_newer(src, installed)
        except Exception:
            hit = None
        if hit:
            v, where = hit
            folder = _unpack_zip(where) if where.suffix.lower() == ".zip" else where
            if folder is not None:
                return dict(res, status="update", available=v, source=str(folder),
                            found=str(where))
    res["status"] = status
    return res


def launch_update(src):
    """Starts the installer in its own window. It rebuilds DOMA from the source folder,
    installs it and starts it again (-Restart). The caller should quit right after."""
    if sys.platform == "darwin":
        # a Terminal window shows the progress (macOS asks once whether DOMA may use Terminal)
        script = str(Path(src) / INSTALLER)
        subprocess.Popen(["osascript", "-e", "on run argv",
                          "-e", 'tell application "Terminal" to do script "bash " & '
                                'quoted form of (item 1 of argv) & " --restart"',
                          "-e", 'tell application "Terminal" to activate', "-e", "end run",
                          script], close_fds=True)
        return
    ps1 = str(Path(src) / "install_windows.ps1")
    args = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps1, "-Restart"]
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    # variables set by the packaged program must not leak into the build environment
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("_PYI", "_MEI", "QT_", "QML", "PYTHON", "TCL_", "TK_"))}
    subprocess.Popen(args, cwd=str(src), creationflags=flags, close_fds=True, env=env)


# ------------------------------------------------------------------ online (GitHub Releases)
# Published versions are GitHub releases of GITHUB_REPO (nd2fb/__init__.py). DOMA asks
# GitHub's public API for the latest release - no account, no key, no server of our own.
# Only the request itself (IP address, "DOMA/<version>" as user agent) reaches GitHub.

API = "https://api.github.com/repos/{repo}/releases/latest"


def github_repo():
    from . import GITHUB_REPO
    return (os.environ.get("DOMA_GITHUB_REPO") or GITHUB_REPO or "").strip().strip("/")


def parse_version(text):
    """'v3.20.1' -> (3, 20, 1); anything else -> ()."""
    m = re.search(r"(\d+(?:\.\d+)*)", str(text or ""))
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def newer(a, b):
    """Is version a newer than b?"""
    va, vb = parse_version(a), parse_version(b)
    n = max(len(va), len(vb))
    return (va + (0,) * (n - len(va))) > (vb + (0,) * (n - len(vb)))


def _ssl_context():
    import ssl
    ctx = ssl.create_default_context()
    try:                                    # python.org builds on macOS have no certificates
        import certifi
        ctx.load_verify_locations(certifi.where())
    except Exception:
        pass
    return ctx


def _get(url, timeout=8, accept="application/vnd.github+json"):
    import urllib.request
    from . import APP_VERSION
    req = urllib.request.Request(url, headers={"Accept": accept,
                                               "User-Agent": f"DOMA/{APP_VERSION}"})
    return urllib.request.urlopen(req, timeout=timeout, context=_ssl_context())


def check_online(timeout=8):
    """{"status": "off" | "current" | "online" | "error", ...} for the latest GitHub release."""
    from . import APP_VERSION
    repo = github_repo()
    if not repo:
        return {"status": "off", "installed": APP_VERSION}
    try:
        with _get(API.format(repo=repo), timeout) as r:
            rel = json.loads(r.read().decode("utf-8"))
    except Exception as e:
        msg = str(e)
        if "404" in msg:
            msg = "no published release yet"
        return {"status": "error", "installed": APP_VERSION, "error": msg, "repo": repo}
    tag = rel.get("tag_name") or rel.get("name") or ""
    zips = [a for a in rel.get("assets") or []
            if str(a.get("name", "")).lower().endswith(".zip")]
    zips.sort(key=lambda a: (not str(a.get("name", "")).upper().startswith("DOMA"),
                             a.get("name", "")))
    res = {"installed": APP_VERSION, "available": tag.lstrip("vV") or tag, "tag": tag,
           "repo": repo, "url": rel.get("html_url") or f"https://github.com/{repo}/releases",
           "notes": (rel.get("body") or "").strip(),
           "published": (rel.get("published_at") or "")[:10],
           "download": zips[0]["browser_download_url"] if zips else rel.get("zipball_url"),
           "size": zips[0].get("size", 0) if zips else 0}
    res["status"] = "online" if newer(tag, APP_VERSION) else "current"
    return res


def _safe_extract(zf, dest):
    dest = Path(dest).resolve()
    for m in zf.infolist():
        target = (dest / m.filename).resolve()
        if target != dest and dest not in target.parents:
            raise ValueError(f"unsafe path in the download: {m.filename}")
    zf.extractall(dest)


def download_release(res, progress=None, cancel=None):
    """Downloads the release zip into the DOMA data folder, unpacks it and returns the
    folder that holds the installer (it is then installed with launch_update)."""
    import shutil
    import zipfile
    from .sysutil import support_dir
    url = res.get("download")
    if not url or not str(url).startswith("https://"):
        raise RuntimeError("This release has no download.")
    tag = re.sub(r"[^A-Za-z0-9._-]", "_", res.get("tag") or res.get("available") or "new")
    base = Path(support_dir()) / "updates"
    work = base / tag
    if work.exists():
        shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    zpath = work / "download.zip"
    with _get(url, timeout=30, accept="application/octet-stream") as r, open(zpath, "wb") as f:
        total = int(r.headers.get("Content-Length") or res.get("size") or 0)
        done = 0
        while True:
            if cancel is not None and cancel.is_set():
                raise RuntimeError("cancelled")
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if progress:
                progress(done, total)
    with zipfile.ZipFile(zpath) as zf:
        _safe_extract(zf, work / "src")
    found = [p.parent for p in (work / "src").rglob(INSTALLER)
             if (p.parent / "nd2fb" / "__init__.py").exists()]
    if not found:
        raise RuntimeError("The download does not contain the DOMA installer.")
    found.sort(key=lambda p: len(p.parts))
    # keep only this and the previous downloads
    for old in sorted((d for d in base.iterdir() if d.is_dir() and d != work),
                      key=lambda d: d.stat().st_mtime)[:-1]:
        shutil.rmtree(old, ignore_errors=True)
    return found[0]
