#!/bin/zsh
# Make the disk images of both Mac apps for a GitHub release, in 2-App/dist.
# Needs only the Xcode Command Line Tools. The apps are signed ad hoc, not notarized (that takes a paid Apple developer account).
set -e
cd "$(dirname "$0")"
unset VERSION
rm -rf dist && mkdir dist

image() {    # folder, app name, file name
  local stage=dist/stage-$3
  mkdir $stage
  cp -R "$1/build/$2.app" $stage/
  codesign --verify --strict "$stage/$2.app"
  ln -s /Applications $stage/Applications
  cat > "$stage/First launch.txt" <<EOF
1. Drag "$2" onto Applications, then open it from there.
2. The app is not notarized by Apple, so macOS blocks it the first time.
   Open System Settings > Privacy & Security, scroll down and click "Open Anyway".
   You only do this once per version.

Help: https://github.com/nbb2026/AI4game/tree/main/2-App/$1
EOF
  hdiutil create -quiet -volname "$2" -srcfolder $stage -fs HFS+ -format UDZO "dist/$3.dmg"
  rm -rf $stage
}

MacBook-Desktop-Widget/build.sh --zip > dist/widget.log 2>&1 &
W=$!
Ink-Mirror/build.sh --no-install > dist/ink.log 2>&1 &
I=$!
wait $W || { cat dist/widget.log; exit 1 }
wait $I || { cat dist/ink.log; exit 1 }
rm dist/*.log
image MacBook-Desktop-Widget "MacBook Desktop Widget" MacBook-Desktop-Widget
image Ink-Mirror "Ink Mirror" Ink-Mirror
(cd dist && shasum -a 256 *.dmg > SHA256SUMS.txt && cat SHA256SUMS.txt)
