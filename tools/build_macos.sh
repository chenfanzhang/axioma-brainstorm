#!/bin/bash
# Build a local ad-hoc signed Mac app without including any user configuration.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p build
stage=$(mktemp -d "$PWD/build/stage.XXXXXXXX")
app="$stage/Brainstorm Community.app"
resources="$app/Contents/Resources"
target="$(uname -m)-apple-macosx12.0"
mkdir -p "$app/Contents/MacOS" "$resources/engine"
cp macos/Info.plist "$app/Contents/"
plutil -lint "$app/Contents/Info.plist"
cp macos/inspect_service.py "$resources/"
for f in app_paths.py brainstorm.py bridge.py chair.py claude_adapter.py codex_adapter.py conversation.py demo.py discussion.py gemini_adapter.py model_menu.py moderation.py sessions.py i18n.js index.html ui.css ui.js; do
    [[ -f "$f" && ! -L "$f" ]] || exit 1
    cp "$f" "$resources/engine/"
done
cp LICENSE "$resources/"
/usr/bin/swiftc -module-cache-path "$PWD/build/modules" macos/make_icon.swift -o "$stage/render-icon"
"$stage/render-icon" "$stage/AppIcon.iconset" "$resources/AppIcon.icns"
/usr/bin/swiftc -parse-as-library -swift-version 5 -target "$target" -module-cache-path "$PWD/build/modules" \
    -framework AppKit -framework WebKit -O macos/main.swift macos/Service.swift macos/WebPanel.swift \
    -o "$app/Contents/MacOS/Brainstorm Community"
/usr/bin/codesign --force --sign - --identifier local.axioma.BrainstormCommunity "$app"
/usr/bin/codesign --verify --deep --strict "$app"
python3 -B -E -s - "$app" <<'PY'
import sys
from pathlib import Path
src=Path(sys.argv[1])
dest=Path("build")/src.name
if dest.exists() or dest.is_symlink():
    if dest.is_symlink() or not (dest/'Contents/MacOS/Brainstorm Community').is_file():
        raise SystemExit('Unexpected destination. Move the old build and retry.')
    backup=src.parent/'previous.app'
    dest.rename(backup)
    try:
        src.rename(dest)
    except BaseException:
        backup.rename(dest)
        raise
else:
    src.rename(dest)
print(dest)
PY
