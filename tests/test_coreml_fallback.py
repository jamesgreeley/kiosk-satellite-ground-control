"""Prediction failures must recover the current request and retire the bad graph.

These tests inject failures without loading models or requiring Apple hardware.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace

import numpy as np
import pytest

from ground_control import faces, vision
from ground_control.engine import GpuThread


class Session:
    def __init__(self, provider="CPUExecutionProvider", *, error=None, barrier=None, output=None):
        self.provider, self.error, self.barrier = provider, error, barrier
        self.output = output if output is not None else [np.array([[3., 4.]], np.float32)]
        self.feeds = []

    def get_providers(self):
        return [self.provider]

    def get_inputs(self):
        return [SimpleNamespace(name="input.1")]

    def get_outputs(self):
        return [None] * 9

    def run(self, _, feed, *args):
        self.feeds.append(feed["input.1"].copy())
        if self.barrier:
            self.barrier.wait(timeout=5)
        if self.error:
            raise self.error
        return self.output


def opener(monkeypatch, module, first, cpu):
    calls = []

    def open_session(*args):
        calls.append(args)
        return first if len(calls) == 1 else cpu

    monkeypatch.setattr(module, "open_session", open_session)
    return calls


@pytest.mark.parametrize("output", [None, [np.array([[np.nan, 0.]])], [np.zeros((1, 2))]])
def test_recognition_retries_same_crop_and_retires_failed_coreml(monkeypatch, output):
    bad = Session("CoreMLExecutionProvider", error=RuntimeError("prediction failed") if output is None else None,
                  output=output)
    cpu = Session()
    calls = opener(monkeypatch, faces, bad, cpu)
    model = faces.FaceEmbedder(Path("recognition.onnx"), 4, False, GpuThread(False, "test"),
                               use_coreml=True, coreml_threads=1)
    crop = np.full((112, 112, 3), 173, np.uint8)
    for _ in range(2):
        np.testing.assert_allclose(model(crop), [0.6, 0.8])
    assert len(bad.feeds) == 1 and len(cpu.feeds) == 2 and len(calls) == 2
    np.testing.assert_array_equal(cpu.feeds[0], bad.feeds[0])
    assert calls[-1][1].intra_op_num_threads == 4 and calls[-1][2] is False
    assert not model.on_coreml


def test_concurrent_recognition_failures_open_one_cpu_session(monkeypatch):
    bad = Session("CoreMLExecutionProvider", error=RuntimeError("prediction failed"), barrier=Barrier(2))
    cpu = Session()
    calls = opener(monkeypatch, faces, bad, cpu)
    model = faces.FaceEmbedder(Path("recognition.onnx"), 4, False, GpuThread(False, "test"), use_coreml=True)
    crops = [np.full((112, 112, 3), value, np.uint8) for value in (100, 200)]
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(model, crops))
    assert len(calls) == 2 and len(cpu.feeds) == 2
    for result in results:
        np.testing.assert_allclose(result, [0.6, 0.8])
    assert sorted(float(x.mean()) for x in cpu.feeds) == sorted(float(x.mean()) for x in bad.feeds)


@pytest.mark.parametrize("failure", ["compile", "predict", "dynamic", "wrong_output_size"])
def test_detection_retries_cpu_and_does_not_repeat_failed_graph(monkeypatch, failure):
    dynamic = Session("CoreMLExecutionProvider", error=RuntimeError("dynamic prediction failed"))
    fixed = Session("CoreMLExecutionProvider", error=None if failure == "wrong_output_size" else
                    RuntimeError("fixed prediction failed"))
    cpu = Session(output=[np.zeros(1)] * 9)
    calls = opener(monkeypatch, vision, dynamic, cpu)
    builds = []

    def specialize(*args, **kwargs):
        builds.append(args)
        if failure == "compile":
            raise RuntimeError("compile failed")
        return fixed

    monkeypatch.setattr(vision, "fixed_scrfd_session", specialize)
    model = vision.FaceModel(Path("scrfd_2.5g.onnx"), 0.5, 4, False, GpuThread(False, "test"), use_coreml=True)
    x = np.zeros((1, 3, 320 if failure == "dynamic" else 480, 640), np.float32)
    for _ in range(2):
        assert len(model._run(x)) == 9
    assert len(calls) == 2 and len(cpu.feeds) == 2 and not model.on_coreml
    np.testing.assert_array_equal(cpu.feeds[0], x)
    assert calls[-1][1].intra_op_num_threads == 4 and calls[-1][2] is False
    if failure == "dynamic":
        assert not builds and len(dynamic.feeds) == 1
    else:
        assert len(builds) == 1 and not dynamic.feeds
        assert len(fixed.feeds) == (1 if failure in ("predict", "wrong_output_size") else 0)


@pytest.mark.parametrize("kind", ["recognition", "detection"])
def test_cpu_prediction_errors_propagate_without_reopening(monkeypatch, kind):
    bad = Session(error=RuntimeError("CPU failed"))
    module = faces if kind == "recognition" else vision
    calls = opener(monkeypatch, module, bad, Session())
    if kind == "recognition":
        model = faces.FaceEmbedder(Path("face.onnx"), 4, False, GpuThread(False, "test"))
        run = lambda: model(np.zeros((112, 112, 3), np.uint8))
    else:
        model = vision.FaceModel(Path("face.onnx"), 0.5, 4, False, GpuThread(False, "test"))
        run = lambda: model._run(np.zeros((1, 3, 480, 640), np.float32))
    with pytest.raises(RuntimeError, match="CPU failed"):
        run()
    assert len(calls) == 1
