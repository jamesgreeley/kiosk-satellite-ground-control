#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
swiftc -target arm64-apple-macos14.0 -module-cache-path "$work/cache" \
    macos/ServiceHealth.swift macos/test-menu.swift -o "$work/test-menu"
"$work/test-menu"
# Compile the full app without launching it or touching login items.
swiftc -target arm64-apple-macos14.0 -module-cache-path "$work/cache" \
    macos/ServiceHealth.swift macos/Menu.swift -o "$work/GroundControl"
