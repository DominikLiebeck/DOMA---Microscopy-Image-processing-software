#!/bin/bash
# DOMA (Dominik's Microscopy Image Analyzer) - macOS installer (per user, no administrator rights)
#
# What it does:
#   1. finds Python 3.10+ on this Mac (python.org, Homebrew ...) - or downloads a private one
#   2. creates a private build environment in ~/Library/Application Support/DOMA (not in OneDrive)
#   3. installs the required packages
#   4. tests the program
#   5. builds DOMA.app (standalone, PyInstaller) and tests it
#   6. installs it to ~/Applications/DOMA.app (Launchpad, Spotlight, "Open With" for
#      .nd2 / .lif / .czi / .tif files, double-click on .doma projects)
#   7. remembers the source folder for Help > Check for Updates
#
# Start: double-click install_mac.command  -  or in Terminal:  bash install_mac.command
# Running it again updates DOMA.   --restart: used by DOMA's own update function.

RESTART=0
[ "${1:-}" = "--restart" ] && RESTART=1

APP="DOMA"
FULL="DOMA - Dominik's Microscopy Image Analyzer"
BUNDLE_ID="de.dominikliebeck.doma"
SRC="$(cd "$(dirname "$0")" && pwd -P)"
SUPPORT="$HOME/Library/Application Support/DOMA"
WORK="$SUPPORT/build"
VENV="$WORK/venv"
VPY="$VENV/bin/python"
BSRC="$WORK/src"
DEST="$HOME/Applications/$APP.app"
LSREG="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
LOG=""

if [ -t 1 ]; then
    C_HEAD=$'\033[1;36m'; C_STEP=$'\033[36m'; C_ERR=$'\033[1;31m'; C_OK=$'\033[1;32m'
    C_WARN=$'\033[33m'; C_OFF=$'\033[0m'
else
    C_HEAD=""; C_STEP=""; C_ERR=""; C_OK=""; C_WARN=""; C_OFF=""
fi
step() { echo; echo "${C_STEP}[$1/7] $2${C_OFF}"; }
warn() { echo "${C_WARN}  $1${C_OFF}"; }
fail() {
    echo
    echo "${C_ERR}ERROR: $1${C_OFF}"
    [ -n "$LOG" ] && [ -f "$LOG" ] && { echo; echo "Last lines of $LOG:"; tail -n 25 "$LOG"; }
    echo
    exit 1
}

# double-click works from now on (files copied via OneDrive / Windows lose this flag)
chmod +x "$SRC/install_mac.command" "$SRC/uninstall_mac.command" 2>/dev/null

[ "$(uname -s)" = "Darwin" ] || fail "This installer is for macOS (on Windows use install_windows.bat)."
[ -f "$SRC/doma.py" ] && [ -d "$SRC/nd2fb" ] || fail "Start this script from the DOMA folder (doma.py and nd2fb are missing next to it)."

VERSION=$(sed -n 's/^APP_VERSION *= *"\([^"]*\)".*/\1/p' "$SRC/nd2fb/__init__.py" | head -n 1)
echo "${C_HEAD}==============================================${C_OFF}"
echo "${C_HEAD}  $FULL $VERSION - installation (macOS)${C_OFF}"
echo "${C_HEAD}==============================================${C_OFF}"
mkdir -p "$WORK" || fail "Could not create $WORK."

# ---------------------------------------------------------------- 1. Python
step 1 "Looking for Python ..."
py_ok() {   # Python 3.10 or newer that can create virtual environments
    "$1" -c 'import sys, venv; sys.exit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1
}
PY=""
for c in \
    "/Library/Frameworks/Python.framework/Versions/3.12/bin/python3.12" \
    "/Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13" \
    "/opt/homebrew/bin/python3.12" "/opt/homebrew/bin/python3.13" \
    "/usr/local/bin/python3.12" "/usr/local/bin/python3.13" \
    "$(command -v python3.12 2>/dev/null)" "$(command -v python3.13 2>/dev/null)" \
    "/Library/Frameworks/Python.framework/Versions/3.11/bin/python3.11" \
    "$(command -v python3.11 2>/dev/null)" "$(command -v python3.10 2>/dev/null)" \
    "/opt/homebrew/bin/python3" "/usr/local/bin/python3" "$(command -v python3 2>/dev/null)" \
    "$SUPPORT"/python/cpython-3.12*/bin/python3.12; do
    [ -n "$c" ] && [ -x "$c" ] || continue
    [ "$c" = "/usr/bin/python3" ] && continue      # Apple's stub (3.9, may ask for developer tools)
    if py_ok "$c"; then PY="$c"; break; fi
done

if [ -z "$PY" ]; then
    echo "  No Python 3.10 or newer found."
    echo "  DOMA can download its own private Python (about 30 MB, no administrator rights,"
    echo "  used only by DOMA). Alternatively install Python 3.12 from"
    echo "  https://www.python.org/downloads/macos/ and run this installer again."
    ans="y"
    if [ $RESTART -eq 0 ]; then
        read -r -p "  Download a private Python now? [Y/n] " ans
    fi
    case "$ans" in [nN]*) fail "No Python available.";; esac
    mkdir -p "$SUPPORT/uv"
    LOG="$WORK/python_download.log"
    curl -LsSf https://astral.sh/uv/install.sh \
        | env UV_INSTALL_DIR="$SUPPORT/uv" UV_NO_MODIFY_PATH=1 sh >"$LOG" 2>&1 \
        || fail "Could not download the Python installer (check the internet connection)."
    UV="$SUPPORT/uv/uv"
    [ -x "$UV" ] || UV="$SUPPORT/uv/bin/uv"
    [ -x "$UV" ] || fail "The Python installer (uv) was not found after the download."
    UV_PYTHON_INSTALL_DIR="$SUPPORT/python" "$UV" python install 3.12 >>"$LOG" 2>&1 \
        || fail "Could not download Python."
    for c in "$SUPPORT"/python/cpython-3.12*/bin/python3.12; do
        if [ -x "$c" ] && py_ok "$c"; then PY="$c"; break; fi
    done
    [ -n "$PY" ] || fail "The downloaded Python does not work."
    LOG=""
fi
echo "  using $PY ($("$PY" -c 'import platform; print(platform.python_version(), platform.machine())'))"

# ---------------------------------------------------------------- 2. build environment
step 2 "Preparing the build environment (outside OneDrive) ..."
if [ -x "$VPY" ] && "$VPY" -c "import sys" >/dev/null 2>&1; then
    :
else
    rm -rf "$VENV"
    "$PY" -m venv "$VENV" || fail "Could not create the build environment."
fi
echo "  $VENV"

# ---------------------------------------------------------------- 3. packages
step 3 "Installing packages (first run downloads ~200 MB, please wait) ..."
LOG="$WORK/pip.log"
"$VPY" -m pip install --disable-pip-version-check -q --upgrade pip >"$LOG" 2>&1
"$VPY" -m pip install --disable-pip-version-check -q --upgrade \
    -r "$SRC/requirements.txt" pyinstaller >>"$LOG" 2>&1 \
    || fail "Package installation failed (check the internet connection)."
LOG=""
echo "  done"

# ---------------------------------------------------------------- 4. self test (source)
step 4 "Testing the program ..."
rm -rf "$BSRC"
mkdir -p "$BSRC"
cp "$SRC/doma.py" "$BSRC/" && cp -R "$SRC/nd2fb" "$BSRC/" && cp -R "$SRC/plato" "$BSRC/" \
    && cp -R "$SRC/assets" "$BSRC/" \
    || fail "Could not copy the source files (are they downloaded from OneDrive?)."
find "$BSRC" -name "__pycache__" -type d -prune -exec rm -rf {} + 2>/dev/null
LOG="$WORK/selftest_source.log"
if ! QT_QPA_PLATFORM=offscreen "$VPY" "$BSRC/doma.py" --selftest >"$LOG" 2>&1; then
    # without the 'offscreen' Qt platform (a Python icon may appear briefly in the Dock)
    "$VPY" "$BSRC/doma.py" --selftest >>"$LOG" 2>&1 || fail "Self test failed."
fi
LOG=""
echo "  program OK"

# ---------------------------------------------------------------- 5. build
step 5 "Building DOMA.app (takes 1-3 minutes) ..."
SPEC="$WORK/DOMA_mac.spec"
cat > "$SPEC" <<'PYSPEC'
# DOMA - PyInstaller spec for macOS (written by install_mac.command)
import os
import sys
from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

src = os.environ["DOMA_BUILD_SRC"]
version = os.environ.get("DOMA_VERSION", "0")
assets = os.path.join(src, "assets")
sys.path.insert(0, src)
from nd2fb.macapp import BUNDLE_ID, info_plist  # noqa: E402

hidden = ["resource_backed_dask_array", "czifile", "OpenGL.platform.darwin", "scipy.ndimage",
          "OpenGL.GL.shaders", "PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets", "nd2fb.classify3d",
          "scipy.stats", "scipy.special", "scipy.fft", "matplotlib.backends.backend_qtagg",
          "xlrd", "openpyxl"]
for mod in ("nd2", "dask.array", "readlif", "imagecodecs", "pyqtgraph.opengl", "OpenGL.arrays",
            "plato", "pptx", "imageio_ffmpeg"):
    hidden += collect_submodules(mod)
datas = [(assets, "assets")]
datas += collect_data_files("nd2") + collect_data_files("dask") + collect_data_files("pptx")
datas += collect_data_files("imageio_ffmpeg")      # the ffmpeg program (clips as MP4)
for mod in ("nd2", "dask", "tifffile"):
    datas += copy_metadata(mod)

a = Analysis([os.path.join(src, "doma.py")], pathex=[src], datas=datas, hiddenimports=hidden,
             excludes=["tkinter", "pytest", "IPython"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="DOMA", console=False,
          argv_emulation=False, icon=os.path.join(assets, "app.icns"))
coll = COLLECT(exe, a.binaries, a.datas, name="DOMA")
if sys.platform == "darwin":
    app = BUNDLE(coll, name="DOMA.app", icon=os.path.join(assets, "app.icns"),
                 bundle_identifier=BUNDLE_ID, version=version, info_plist=info_plist(version))
PYSPEC
DIST="$WORK/dist"
rm -rf "$DIST" "$WORK/pyi"
BUILT="$DIST/$APP.app"
LOG="$WORK/build.log"
STANDALONE=1
if ! DOMA_BUILD_SRC="$BSRC" DOMA_VERSION="$VERSION" "$VPY" -m PyInstaller --noconfirm --clean \
        --log-level WARN --distpath "$DIST" --workpath "$WORK/pyi" "$SPEC" >"$LOG" 2>&1 \
        || [ ! -x "$BUILT/Contents/MacOS/$APP" ]; then
    STANDALONE=0
    warn "The standalone build did not work (details: $LOG)."
fi
if [ $STANDALONE -eq 1 ]; then
    # test the packaged program as well
    STLOG="$WORK/selftest_app.log"
    rm -f "$STLOG"
    ND2FB_SELFTEST_LOG="$STLOG" QT_QPA_PLATFORM=offscreen "$BUILT/Contents/MacOS/$APP" --selftest >/dev/null 2>&1
    if ! grep -q "SELFTEST OK" "$STLOG" 2>/dev/null; then
        ND2FB_SELFTEST_LOG="$STLOG" "$BUILT/Contents/MacOS/$APP" --selftest >/dev/null 2>&1
    fi
    if grep -q "SELFTEST OK" "$STLOG" 2>/dev/null; then
        echo "  standalone DOMA.app OK"
    else
        STANDALONE=0
        warn "The standalone DOMA.app did not pass its self test (details: $STLOG)."
    fi
fi
if [ $STANDALONE -eq 0 ]; then
    # fallback: DOMA.app starts DOMA from the tested Python environment
    warn "Using the Python-based DOMA.app instead (same functions)."
    rm -rf "$SUPPORT/app"
    cp -R "$BSRC" "$SUPPORT/app" || fail "Could not copy the program files."
    rm -rf "$BUILT"
    mkdir -p "$DIST"
    "$VPY" -c "import sys; sys.path.insert(0, sys.argv[1]); from nd2fb.macapp import write_launcher_app; write_launcher_app(*sys.argv[2:])" \
        "$BSRC" "$BUILT" "$VPY" "$SUPPORT/app/doma.py" "$BSRC/assets/app.icns" "$VERSION" \
        || fail "Could not create DOMA.app."
fi
LOG=""

# ---------------------------------------------------------------- 6. install
step 6 "Installing to ~/Applications ..."
if pgrep -f "/$APP.app/Contents/MacOS/$APP" >/dev/null 2>&1; then
    echo "  closing the running program ..."
    osascript -e "tell application id \"$BUNDLE_ID\" to quit" >/dev/null 2>&1
    for _ in 1 2 3 4 5 6 7 8 9 10; do
        pgrep -f "/$APP.app/Contents/MacOS/$APP" >/dev/null 2>&1 || break
        sleep 1
    done
    pkill -f "/$APP.app/Contents/MacOS/$APP" >/dev/null 2>&1
    sleep 1
fi
mkdir -p "$HOME/Applications" || fail "Could not create ~/Applications."
rm -rf "$DEST" || fail "Could not remove the old $DEST."
ditto "$BUILT" "$DEST" || fail "Could not copy DOMA.app to ~/Applications."
xattr -dr com.apple.quarantine "$DEST" >/dev/null 2>&1
[ -x "$LSREG" ] && "$LSREG" -f "$DEST" >/dev/null 2>&1
cp "$SRC/README.md" "$SUPPORT/" 2>/dev/null
cp "$SRC/LICENSE" "$SRC/THIRD_PARTY_LICENSES.md" "$SUPPORT/" 2>/dev/null
cp -R "$SRC/licenses" "$SUPPORT/" 2>/dev/null
cp "$SRC/uninstall_mac.command" "$SUPPORT/" 2>/dev/null && chmod +x "$SUPPORT/uninstall_mac.command"
echo "  $DEST"

# ---------------------------------------------------------------- 7. update information
step 7 "Registering the source folder for updates ..."
"$VPY" -c "import sys; sys.path.insert(0, sys.argv[1]); from nd2fb.updater import write_build_info; write_build_info(sys.argv[2], sys.argv[3])" \
    "$BSRC" "$SRC" "$SUPPORT" >/dev/null 2>&1 || warn "(could not write the update information)"
echo "  $SRC"

echo
echo "${C_OK}==============================================${C_OFF}"
echo "${C_OK}  $APP $VERSION is installed.${C_OFF}"
echo "${C_OK}  Start it from Launchpad, Spotlight (Cmd+Space, 'DOMA') or ~/Applications.${C_OFF}"
echo "${C_OK}==============================================${C_OFF}"
echo
if [ $RESTART -eq 1 ]; then
    open "$DEST"
    exit 0
fi
read -r -p "Start DOMA now? [Y/n] " ans
case "$ans" in [nN]*) ;; *) open "$DEST" ;; esac
