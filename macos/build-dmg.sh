#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
[[ "$(uname -sm)" == "Darwin arm64" ]] || { echo "Build on an Apple Silicon Mac." >&2; exit 1; }
version=$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml)
output=${1:-dist}
mkdir -p "$output"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
volume="$work/volume"
app="$volume/Ground Control.app"
res="$app/Contents/Resources"
mkdir -p "$app/Contents/MacOS" "$res"
export MACOSX_DEPLOYMENT_TARGET=14.0
swiftc -O -target arm64-apple-macos14.0 -module-cache-path "$work/swift-cache" macos/ServiceHealth.swift macos/Menu.swift -o "$app/Contents/MacOS/GroundControl"
cp macos/Info.plist "$app/Contents/"
plutil -replace CFBundleShortVersionString -string "$version" "$app/Contents/Info.plist"
plutil -replace CFBundleVersion -string "$version" "$app/Contents/Info.plist"
uv python install 3.12 --no-bin --install-dir "$work/python"
runtime=$(cd "$work/python/cpython-3.12-macos-aarch64-none" && pwd -P)
mv "$runtime" "$res/runtime"
python="$res/runtime/bin/python3.12"
site="$res/runtime/lib/python3.12/site-packages"
# Build from a clean staging directory so local build output cannot enter the app.
mkdir "$work/source"
cp pyproject.toml LICENSE "$work/source/"
rsync -a --exclude __pycache__ ground_control "$work/source/"
uv build --wheel --python "$python" --out-dir "$work/wheels" "$work/source"
uv pip install --python "$python" --target "$site" --find-links "$work/wheels" "kiosk-satellite-ground-control==$version" --no-index --no-deps
uv pip install --python "$python" --target "$site" -r pyproject.toml
rm -rf "$site/bin"
mkdir "$res/models"
cp models/*.onnx models/*.LICENSE.md "$res/models/"
cp LICENSE "$res/"
"$python" -IB -c 'import ground_control.server, onnxruntime as ort; assert "CoreMLExecutionProvider" in ort.get_available_providers()'
codesign --force --sign - "$app"
ln -s /Applications "$volume/Applications"
name="Ground-Control-${version}-arm64.dmg"
hdiutil create -quiet -fs HFS+ -format UDZO -volname 'Ground Control' -srcfolder "$volume" "$work/$name"
hdiutil verify "$work/$name"
mv -f "$work/$name" "$output/$name"
echo "$output/$name"
