"""Builds DOMA_<version>.zip (top folder 'DOMA') from this folder - the file attached to a
GitHub release. Used by .github/workflows/release.yml; can also be run by hand:

    python tools/make_release.py            -> ./DOMA_<version>.zip
    python tools/make_release.py --version  -> prints the version only
"""

import argparse
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {"__pycache__", ".git", ".github", "build", "dist", "venv", ".venv", "tools", "out"}
SKIP_SUFFIX = {".pyc", ".pyo", ".zip", ".spec", ".whl", ".log"}


def version():
    text = (ROOT / "nd2fb" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r'APP_VERSION\s*=\s*"([^"]+)"', text).group(1)


def files():
    for p in sorted(ROOT.rglob("*")):
        rel = p.relative_to(ROOT)
        if p.is_dir() or any(part in SKIP_DIRS for part in rel.parts):
            continue
        if p.suffix in SKIP_SUFFIX or p.name in (".DS_Store", "Thumbs.db"):
            continue
        yield p, rel


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", action="store_true")
    ap.add_argument("--out", default=".")
    a = ap.parse_args(argv)
    v = version()
    if a.version:
        print(v)
        return 0
    for need in ("install_windows.bat", "install_windows.ps1", "doma.py", "nd2fb/__init__.py",
                 "plato/__init__.py", "LICENSE"):
        if not (ROOT / need).exists():
            print("missing:", need)
            return 1
    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    target = out / f"DOMA_{v}.zip"
    n = 0
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        for p, rel in files():
            info = zipfile.ZipInfo.from_file(p, "DOMA/" + rel.as_posix())
            if p.suffix in (".command", ".sh"):
                info.external_attr = (0o755 & 0xFFFF) << 16
            z.writestr(info, p.read_bytes(), zipfile.ZIP_DEFLATED)
            n += 1
    print(f"{target}  ({n} files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
