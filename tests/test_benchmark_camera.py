"""Camera timing excludes shape warmup and rejects silent backend fallback."""
from types import SimpleNamespace

import pytest

from tools.benchmark_camera import measure


def test_all_frames_are_warmed_before_timing_and_owned_model_is_restored():
    cpu = SimpleNamespace(on_coreml=False)
    accelerated = SimpleNamespace(on_coreml=True)
    seen = set()
    calls = []
    vision = SimpleNamespace(hand=accelerated)

    def look(frame, recognize):
        key = (id(vision.hand), frame)
        ms = 10 if key in seen else 1000
        seen.add(key)
        calls.append(key)
        return SimpleNamespace(hand={"gesture": frame}, ms={"total": ms})

    vision.look = look
    samples, matches = measure(vision, cpu, [b"landscape", b"portrait"], 2)
    assert samples == [[10] * 4, [10] * 4]
    assert matches == 4
    assert len(calls) == 12
    assert vision.hand is accelerated
    # First timed comparison starts accelerated; the next starts on CPU.
    assert calls[4][0] == id(accelerated)
    assert calls[6][0] == id(cpu)


def test_backend_failure_during_timing_is_not_reported_as_coreml_speed():
    cpu = SimpleNamespace(on_coreml=False)
    accelerated = SimpleNamespace(on_coreml=True)
    vision = SimpleNamespace(hand=accelerated)
    calls = 0

    def look(frame, recognize):
        nonlocal calls
        calls += 1
        if calls == 3:
            accelerated.on_coreml = False
        return SimpleNamespace(hand=None, ms={"total": 1})

    vision.look = look
    with pytest.raises(RuntimeError, match="inference fell back"):
        measure(vision, cpu, [b"frame"], 1)
    assert vision.hand is accelerated


def test_face_fallback_cannot_mix_cpu_and_coreml_in_one_comparison():
    cpu = SimpleNamespace(on_coreml=False)
    accelerated = SimpleNamespace(on_coreml=True)
    vision = SimpleNamespace(hand=accelerated, recognizer=SimpleNamespace(session=object()))
    calls = 0

    def look(frame, recognize):
        nonlocal calls
        calls += 1
        if calls == 3:
            vision.recognizer.session = object()
        return SimpleNamespace(hand=None, ms={"total": 1})

    vision.look = look
    with pytest.raises(RuntimeError, match="face backend changed"):
        measure(vision, cpu, [b"frame"], 1)
    assert vision.hand is accelerated
