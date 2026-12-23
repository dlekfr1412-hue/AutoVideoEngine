#!/bin/zsh
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
APP_BUNDLE="$ROOT_DIR/AutoVideoEngine.app"
CONTENTS="$APP_BUNDLE/Contents"
MACOS_DIR="$CONTENTS/MacOS"
RESOURCES_DIR="$CONTENTS/Resources"

# Kill existing running instance if any before replacing binary
pkill -f "$APP_BUNDLE/Contents/MacOS/AutoVideoEngine" 2>/dev/null || true

rm -rf "$APP_BUNDLE"
mkdir -p "$MACOS_DIR" "$RESOURCES_DIR"

# Generate AppIcon.icns using .venv/bin/python + Pillow + iconutil
ICONSET_DIR="$ROOT_DIR/mac_app/AppIcon.iconset"
rm -rf "$ICONSET_DIR"
mkdir -p "$ICONSET_DIR"

"$ROOT_DIR/.venv/bin/python" - "$ICONSET_DIR" <<'PY'
import sys
from pathlib import Path
from PIL import Image, ImageDraw

out = Path(sys.argv[1])
size = 1024
img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
draw = ImageDraw.Draw(img)

# Rounded squircle background
pad = 64
draw.rounded_rectangle([pad, pad, size - pad, size - pad], radius=210, fill=(22, 32, 58, 255), outline=(72, 138, 255, 255), width=18)

# Film clapper / play triangle accent
draw.rounded_rectangle([180, 230, 844, 794], radius=70, fill=(35, 52, 92, 255), outline=(110, 175, 255, 255), width=12)
draw.polygon([(415, 365), (415, 665), (675, 515)], fill=(90, 200, 250, 255))

# Film sprocket dots top & bottom
for x in range(235, 800, 110):
    draw.rounded_rectangle([x, 265, x + 55, 305], radius=10, fill=(220, 235, 255, 230))
    draw.rounded_rectangle([x, 720, x + 55, 760], radius=10, fill=(220, 235, 255, 230))

for s in (16, 32, 128, 256, 512):
    im1 = img.resize((s, s), Image.Resampling.LANCZOS)
    im1.save(out / f"icon_{s}x{s}.png")
    im2 = img.resize((s * 2, s * 2), Image.Resampling.LANCZOS)
    im2.save(out / f"icon_{s}x{s}@2x.png")
PY

iconutil -c icns "$ICONSET_DIR" -o "$RESOURCES_DIR/AppIcon.icns"
rm -rf "$ICONSET_DIR"

cat > "$CONTENTS/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDisplayName</key>
    <string>AutoVideoEngine</string>
    <key>CFBundleExecutable</key>
    <string>AutoVideoEngine</string>
    <key>CFBundleIconFile</key>
    <string>AppIcon</string>
    <key>CFBundleIdentifier</key>
    <string>com.user.AutoVideoEngine</string>
    <key>CFBundleInfoDictionaryVersion</key>
    <string>6.0</string>
    <key>CFBundleName</key>
    <string>AutoVideoEngine</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>1.1</string>
    <key>CFBundleVersion</key>
    <string>2</string>
    <key>LSMinimumSystemVersion</key>
    <string>14.0</string>
    <key>NSHighResolutionCapable</key>
    <true/>
    <key>NSHumanReadableCopyright</key>
    <string>Copyright © 2026 이주승 (Juseung Lee). All rights reserved.</string>
</dict>
</plist>
EOF

echo "Compiling AutoVideoEngine.app..."
swiftc \
    -O \
    -target arm64-apple-macos14.0 \
    -sdk "$(xcrun --show-sdk-path)" \
    "$ROOT_DIR/mac_app/Sources/Models.swift" \
    "$ROOT_DIR/mac_app/Sources/ProjectStore.swift" \
    "$ROOT_DIR/mac_app/Sources/PipelineRunner.swift" \
    "$ROOT_DIR/mac_app/Sources/NativeComponents.swift" \
    "$ROOT_DIR/mac_app/Sources/Views.swift" \
    "$ROOT_DIR/mac_app/Sources/App.swift" \
    -o "$MACOS_DIR/AutoVideoEngine"

codesign --force --deep -s - "$APP_BUNDLE"
touch "$APP_BUNDLE"

# Create Desktop shortcut (symlink) so the user can double-click it right on Desktop
ln -sfn "$APP_BUNDLE" "$HOME/Desktop/AutoVideoEngine.app"

echo "✓ Built $APP_BUNDLE and created Desktop icon at $HOME/Desktop/AutoVideoEngine.app"
