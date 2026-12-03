"""Alternate Core ML policies across repeated warmed model measurements.

Uses synthetic inputs, not recognition accuracy data. No persistent model
cache or service configuration is written. Run while the machine is idle for
comparable results; an active service can contend for the same accelerators.
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import sys
import time
from pathlib import Path

import numpy as np
import onnxruntime as ort

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.benchmark_apple_silicon import make_options

MODELS = ("arcface_w600k_mbf", "arcface_w600k_r50", "yolov10n_gestures", "scrfd_2.5g", "scrfd_10g")
POLICIES = ("CPU", "CPUAndNeuralEngine", "CPUAndGPU", "ALL")


def emit(record):
    print(json.dumps(record, allow_nan=False), flush=True)


def benchmark(model, feeds, iterations, rounds):
    embedding = model.startswith("arcface")
    detector = model.startswith("scrfd")
    model_format = "NeuralNetwork" if model == "arcface_w600k_mbf" else "MLProgram"
    threads = 1 if model == "arcface_w600k_mbf" else (2 if embedding else 4)
    path = str(ROOT / "models" / f"{model}.onnx")
    sessions = {}
    # Compare the actual two fixed detector policies used by production.
    policies = POLICIES[:-1] if detector else POLICIES
    for policy in policies:
        providers = ["CPUExecutionProvider"] if policy == "CPU" else [
            ("CoreMLExecutionProvider", {"ModelFormat": model_format, "MLComputeUnits": policy}),
            "CPUExecutionProvider",
        ]
        started = time.perf_counter()
        if detector and policy != "CPU":
            from ground_control.vision import fixed_scrfd_session

            sessions[policy] = fixed_scrfd_session(Path(path), (480, 640), prefer_gpu=policy == "CPUAndGPU")
        else:
            sessions[policy] = ort.InferenceSession(
                path, make_options(4 if policy == "CPU" else threads), providers=providers,
            )
        for feed in feeds:
            sessions[policy].run(None, feed)
        emit({"model": model, "policy": policy,
              "format": ("NeuralNetwork" if policy == "CPUAndNeuralEngine" else "MLProgram") if detector else model_format,
              "threads": 4 if policy == "CPU" else (1 if detector else threads),
              "active_providers": sessions[policy].get_providers(),
              "startup_and_warmup_seconds": time.perf_counter() - started})
    baselines = [sessions["CPU"].run(None, feed) for feed in feeds]
    for repeat in range(rounds):
        order = policies if repeat % 2 == 0 else reversed(policies)
        for policy in order:
            session = sessions[policy]
            samples, agreement = [], []
            for i in range(iterations):
                feed = feeds[i % len(feeds)]
                started = time.perf_counter()
                outputs = session.run(None, feed)
                samples.append((time.perf_counter() - started) * 1000)
                baseline = baselines[i % len(feeds)]
                if embedding:
                    a, b = (output.ravel().astype(np.float64) for output in (outputs[0], baseline[0]))
                    agreement.append(float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b))))
                else:
                    agreement.append(max(float(np.max(np.abs(a - b)))
                                         for a, b in zip(outputs, baseline, strict=True)))
            emit({"model": model, "policy": policy, "repeat": repeat,
                  "median_ms": statistics.median(samples), "p95_ms": float(np.percentile(samples, 95)),
                  ("min_cosine" if embedding else "max_abs_output_delta"):
                      min(agreement) if embedding else max(agreement)})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", nargs="+", choices=MODELS, default=list(MODELS[:2]))
    parser.add_argument("--iterations", type=int, default=20)
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args()
    if args.iterations < 5 or args.rounds < 1:
        parser.error("use at least five iterations and one round")
    if "CoreMLExecutionProvider" not in ort.get_available_providers():
        parser.error("requires Core ML execution provider")
    rng = np.random.default_rng(20261126)
    face_feeds = [{"input.1": rng.uniform(-1, 1, (1, 3, 112, 112)).astype(np.float32)} for _ in range(3)]
    emit({"ort": ort.__version__, "macOS": platform.mac_ver()[0], "machine": platform.machine(),
          "inputs": "3 seeded synthetic tensors", "seed": 20261126,
          "iterations_per_round": args.iterations, "rounds": args.rounds, "timing_profiled": False})
    for model in args.models:
        if model.startswith("arcface"):
            feeds = face_feeds
        elif model.startswith("scrfd"):
            feeds = [{"input.1": rng.uniform(-1, 1, (1, 3, 480, 640)).astype(np.float32)} for _ in range(3)]
        else:
            feeds = [{"images": rng.random((1, 3, 480, 640), dtype=np.float32)} for _ in range(3)]
        benchmark(model, feeds, args.iterations, args.rounds)


if __name__ == "__main__":
    main()
