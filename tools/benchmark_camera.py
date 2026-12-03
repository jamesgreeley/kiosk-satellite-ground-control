"""Measure complete JPEG looks with the same face models and two gesture backends."""
import argparse
import platform
import statistics
import sys
from pathlib import Path

import numpy as np
import onnxruntime as ort
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ground_control.engine import apple_neural_engine_available
from ground_control.models import VISION_MODELS, verified_path
from ground_control.vision import HandModel, Vision


def face_sessions(vision):
    """Identity of warmed face graphs; per-shape backend flags can vary normally."""
    result = []
    for name in ("face", "recognizer"):
        model = getattr(vision, name, None)
        result.append(id(getattr(model, "session", None)))
        result.append(tuple(sorted((shape, id(session))
                                   for shape, session in (getattr(model, "_fixed", None) or {}).items())))
    return tuple(result)


def measure(vision, cpu, frames, rounds):
    """Warm every input before alternating backends; restore the owned model on exit."""
    accelerated = vision.hand
    samples = [[], []]
    matches = 0
    try:
        # Each tensor size can compile a separate Core ML graph. Warming only
        # the first JPEG counted later shapes' compilation as inference time.
        for hand in (cpu, accelerated):
            vision.hand = hand
            for frame in frames:
                vision.look(frame, recognize=True)
        if not accelerated.on_coreml:
            raise RuntimeError("gesture warmup fell back to CPU")
        warmed_faces = face_sessions(vision)
        for i in range(rounds * len(frames)):
            gestures = []
            for j in ((0, 1) if i % 2 else (1, 0)):
                vision.hand = (cpu, accelerated)[j]
                look = vision.look(frames[i % len(frames)], recognize=True)
                if face_sessions(vision) != warmed_faces:
                    raise RuntimeError("face backend changed during timing; repeat after investigating fallback")
                gestures.append(look.hand and look.hand["gesture"])
                samples[j].append(look.ms["total"])
            if not accelerated.on_coreml:
                raise RuntimeError("gesture inference fell back to CPU")
            matches += gestures[0] == gestures[1]
        return samples, matches
    finally:
        vision.hand = accelerated


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("frames", type=Path, nargs="+", help="representative kiosk JPEG files")
    parser.add_argument("--hands", choices=("accurate", "light"), default="accurate")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--reverse", action="store_true", help="repeat with the frame order reversed")
    args = parser.parse_args()
    if not apple_neural_engine_available() or min(args.rounds, args.threads) < 1:
        parser.error("requires native Apple Silicon Core ML and positive rounds and threads")
    paths = list(reversed(args.frames)) if args.reverse else args.frames
    frames = [path.read_bytes() for path in paths]
    dimensions = set()
    for path in paths:
        with Image.open(path) as image:
            dimensions.add(image.size)
    print(f"device={platform.machine()} macOS={platform.mac_ver()[0]} onnxruntime={ort.__version__} "
          f"frames={len(frames)} dimensions={sorted(dimensions)} rounds={args.rounds} threads={args.threads} "
          f"hands={args.hands} reverse={args.reverse}", flush=True)
    models = ROOT / "models"
    settings = {"face": "light", "recognition": "accurate", "hands": args.hands}
    vision = Vision(models, settings, threads=args.threads)
    try:
        model = VISION_MODELS["hands"][args.hands]
        cpu = HandModel(verified_path(models, model.file, model.sha256), model.threshold,
                        args.threads, False, vision._gpu_hands)
        samples, matches = measure(vision, cpu, frames, args.rounds)
        for label, timings in zip(("CPU gestures", "Core ML gestures"), samples):
            print(f"{label}: complete request median {statistics.median(timings):.1f} ms, "
                  f"p95 {np.percentile(timings, 95):.1f} ms")
        print(f"Gesture agreement: {matches}/{len(samples[0])}")
    finally:
        vision.close()


if __name__ == "__main__":
    main()
