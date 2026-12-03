#!/bin/bash
set -euo pipefail
[[ $# -eq 1 ]] || { echo "Pass exactly one built DMG path." >&2; exit 1; }
dmg=$1
work=$(mktemp -d)
mount="$work/mounted image"
mkdir "$mount"
pid=
cleanup() {
    if [[ -n "$pid" ]]; then kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi
    hdiutil detach "$mount" -quiet || true
    rm -rf "$work"
}
trap cleanup EXIT
hdiutil attach "$dmg" -readonly -nobrowse -mountpoint "$mount" -quiet
app="$mount/Ground Control.app"
res="$app/Contents/Resources"
python="$res/runtime/bin/python3.12"
codesign --verify --strict "$app"
HOME="$work" "$python" -IB - "$res/models/arcface_w600k_mbf.onnx" <<'PYTHON'
import sys

import numpy as np
import onnxruntime as ort

assert "CoreMLExecutionProvider" in ort.get_available_providers()
model = ort.InferenceSession(sys.argv[1], providers=["CoreMLExecutionProvider", "CPUExecutionProvider"])
assert "CoreMLExecutionProvider" in model.get_providers()
crop = np.zeros((1, 3, 112, 112), dtype=np.float32)
embedding, = model.run(None, {model.get_inputs()[0].name: crop})
assert embedding.shape == (1, 512) and np.isfinite(embedding).all()
PYTHON
port=$("$python" -IB -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
# Do not inherit a user's HA_TOKEN, OPTIONS_FILE or backend settings.
env -i HOME="$work" PATH=/usr/bin:/bin TMPDIR="$work" \
    OPTIONS_FILE="$work/no-options.json" DATA_DIR="$work/data" MODELS_DIR="$res/models" \
    PORT="$port" MDNS=false UPDATE_CHECK=false \
    "$python" -IBu -m ground_control > "$work/server.log" 2>&1 &
pid=$!
for ((i=0; i<90; i++)); do
    if ! kill -0 "$pid" 2>/dev/null; then break; fi
    if curl -fsS --max-time 1 "http://127.0.0.1:$port/health" -o "$work/health.json" 2>/dev/null; then
        "$python" -IB -c 'import json, sys, ground_control; assert json.load(open(sys.argv[1])) == {"ok": True, "version": ground_control.__version__}' "$work/health.json"
        curl -fsS "http://127.0.0.1:$port/" -o "$work/index.html"
        test -s "$work/index.html"
        echo "Packaged service and dashboard are healthy."
        exit 0
    fi
    sleep 1
done
cat "$work/server.log" >&2
exit 1
