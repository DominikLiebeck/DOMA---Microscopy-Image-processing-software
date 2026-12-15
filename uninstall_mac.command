#!/bin/bash
# DOMA - uninstaller for macOS (double-click, or in Terminal: bash uninstall_mac.command)
# Your projects, PDFs and image files are NOT touched.

APP_PATH="$HOME/Applications/DOMA.app"
SUPPORT="$HOME/Library/Application Support/DOMA"
LSREG="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"

echo "Uninstall DOMA?"
echo "  removes  $APP_PATH"
echo "  and      $SUPPORT  (build environment)"
echo "Your projects, PDFs and image files are not deleted."
read -r -p "Uninstall now? [y/N] " ans
case "$ans" in [yYjJ]*) ;; *) echo "Nothing was changed."; exit 0 ;; esac

osascript -e 'tell application id "de.dominikliebeck.doma" to quit' >/dev/null 2>&1
sleep 1
pkill -f "/DOMA.app/Contents/MacOS/DOMA" >/dev/null 2>&1
[ -x "$LSREG" ] && [ -d "$APP_PATH" ] && "$LSREG" -u "$APP_PATH" >/dev/null 2>&1
rm -rf "$APP_PATH"
# this script may itself live in the support folder: delete that last
cd "$HOME" && rm -rf "$SUPPORT"
echo
echo "DOMA was removed. Its settings (window layout, recent projects) are kept in"
echo "~/Library/Preferences; delete com.dominikliebeck.DOMA.plist there to reset them as well."
