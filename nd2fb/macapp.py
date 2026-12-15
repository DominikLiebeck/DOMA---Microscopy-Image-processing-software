"""macOS app bundle details for install_mac.command: Info.plist (file types for 'Open With',
drag & drop onto the Dock icon) and a light-weight fallback DOMA.app that starts DOMA from its
Python environment if the standalone build is not possible on a Mac."""

import os
import plistlib
import shutil
import stat
from pathlib import Path

BUNDLE_ID = "de.dominikliebeck.doma"


def info_plist(version):
    """Info.plist entries of DOMA.app."""
    def utype(uti, desc, ext, conforms):
        return {"UTTypeIdentifier": uti, "UTTypeDescription": desc,
                "UTTypeConformsTo": conforms,
                "UTTypeTagSpecification": {"public.filename-extension": ext}}
    image = ["public.image", "public.data"]
    imported = [utype("com.nikon.nd2", "Nikon ND2 image", ["nd2"], image),
                utype("com.leica.lif", "Leica LIF image", ["lif"], image),
                utype("com.zeiss.czi", "Zeiss CZI image", ["czi"], image)]
    exported = [utype(f"{BUNDLE_ID}.project", "DOMA project", ["doma"],
                      ["public.json", "public.data"])]
    docs = [
        # 'Open With' for microscopy files - never replaces NIS-Elements / LAS X / ZEN / Preview
        {"CFBundleTypeName": "Microscopy image", "CFBundleTypeRole": "Viewer",
         "LSHandlerRank": "Alternate",
         "LSItemContentTypes": ["com.nikon.nd2", "com.leica.lif", "com.zeiss.czi", "public.tiff"]},
        # DOMA's own projects open with a double-click
        {"CFBundleTypeName": "DOMA project", "CFBundleTypeRole": "Editor",
         "LSHandlerRank": "Owner", "LSItemContentTypes": [f"{BUNDLE_ID}.project"]},
        # folders can be dropped onto the Dock icon
        {"CFBundleTypeName": "Folder", "CFBundleTypeRole": "Viewer", "LSHandlerRank": "None",
         "LSItemContentTypes": ["public.folder"]},
    ]
    return {
        "CFBundleName": "DOMA",
        "CFBundleDisplayName": "DOMA",
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleShortVersionString": version,
        "CFBundleVersion": version,
        "CFBundlePackageType": "APPL",
        "CFBundleIconFile": "app.icns",
        "NSHighResolutionCapable": True,
        "NSRequiresAquaSystemAppearance": False,
        "LSMinimumSystemVersion": "12.0",
        "LSApplicationCategoryType": "public.app-category.education",
        "NSHumanReadableCopyright": "Dominik Liebeck",
        "CFBundleDocumentTypes": docs,
        "UTImportedTypeDeclarations": imported,
        "UTExportedTypeDeclarations": exported,
    }


def write_launcher_app(app, python, script, icns, version):
    """Fallback DOMA.app: a small bundle whose program starts `python script` (the source copy
    in ~/Library/Application Support/DOMA). Used only if PyInstaller cannot build the
    standalone app on this Mac."""
    app = Path(app)
    if app.exists():
        shutil.rmtree(app)
    macos = app / "Contents" / "MacOS"
    res = app / "Contents" / "Resources"
    macos.mkdir(parents=True)
    res.mkdir(parents=True)
    exe = macos / "DOMA"
    exe.write_text("#!/bin/bash\n"
                   "# DOMA launcher (fallback): runs DOMA from its private Python environment\n"
                   f"exec {_q(python)} {_q(script)} \"$@\"\n", encoding="utf-8")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    if icns and os.path.exists(icns):
        shutil.copy2(icns, res / "app.icns")
    info = info_plist(version)
    info["CFBundleExecutable"] = "DOMA"
    with open(app / "Contents" / "Info.plist", "wb") as f:
        plistlib.dump(info, f)
    (app / "Contents" / "PkgInfo").write_text("APPL????", encoding="ascii")
    return app


def _q(s):
    """Single-quoted for bash."""
    return "'" + str(s).replace("'", "'\\''") + "'"
