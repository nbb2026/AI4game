#!/bin/zsh
# Build "Ink Mirror.app" (Apple Silicon and Intel, macOS 14+) and install it to ~/Applications.
#   ./build.sh --no-install   build only
# Needs only the Xcode Command Line Tools (xcode-select --install).
set -e
cd "$(dirname "$0")"
VERSION=${VERSION:-1.1.0}
APP="build/Ink Mirror.app"
rm -rf build && mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
for arch in arm64 x86_64; do
  swiftc -O -parse-as-library -target $arch-apple-macos14.0 -o build/bin-$arch Sources/*.swift &
done
wait
lipo -create build/bin-arm64 build/bin-x86_64 -output "$APP/Contents/MacOS/InkMirror"
rm build/bin-arm64 build/bin-x86_64
cp web/index.html AppIcon.icns "$APP/Contents/Resources/"
cat > "$APP/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Ink Mirror</string>
  <key>CFBundleDisplayName</key><string>Ink Mirror</string>
  <key>CFBundleIdentifier</key><string>io.github.nbb2026.inkmirror</string>
  <key>CFBundleExecutable</key><string>InkMirror</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleVersion</key><string>$VERSION</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>NSAppleEventsUsageDescription</key><string>Ink Mirror reads the open presentation from PowerPoint so you can write on its slides, and turns slides from the tablet.</string>
  <key>NSHighResolutionCapable</key><true/>
</dict></plist>
EOF
codesign --force -s - "$APP"
if [[ "$1" != "--no-install" ]]; then
  mkdir -p ~/Applications
  rm -rf ~/Applications/"Ink Mirror.app"
  cp -R "$APP" ~/Applications/
  echo "Installed ~/Applications/Ink Mirror.app"
fi
