"""Model timings must exclude profiling overhead and check every output."""

import json
from pathlib import Path
from unittest.mock import patch

import numpy as np

from tools import benchmark_apple_silicon as benchmark


def test_timing_and_provider_profile_use_separate_sessions(tmp_path):
    sessions = []

    class Session:
        def __init__(self, path, options, providers):
            self.options = options
            self.calls = 0
            sessions.append(self)

        def run(self, *_):
            self.calls += 1
            return [np.array([1.0]), np.array([3.0])]

        def get_providers(self):
            return ["CPUExecutionProvider"]

        def end_profiling(self):
            assert self.options.enable_profiling
            profile = tmp_path / "profile.json"
            profile.write_text(json.dumps([{
                "cat": "Node", "name": "op_kernel_time",
                "args": {"provider": "CPUExecutionProvider"},
            }]))
            return str(profile)

    with patch.object(benchmark.ort, "InferenceSession", Session):
        result, _ = benchmark.compare(
            Path("unused.onnx"), {}, "case", 5, 1, ["CPUExecutionProvider"],
            [np.array([1.0]), np.array([1.0])], False,
        )
    assert len(sessions) == 2
    assert not sessions[0].options.enable_profiling
    assert sessions[0].calls == 9  # output, three warmups, five timed runs
    assert sessions[1].options.enable_profiling
    assert sessions[1].calls == 1
    assert result["nodes"] == {"CPUExecutionProvider": 1}
    assert result["timing_profiled"] is False
    assert result["max_delta_per_output"] == [0.0, 2.0]
    assert result["max_abs_output_delta"] == 2.0
