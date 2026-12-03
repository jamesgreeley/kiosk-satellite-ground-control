"""A bad fixed speaker graph must not interrupt calibration of other lengths."""
import numpy as np
import pytest


def test_bad_speaker_window_is_removed_and_tuning_continues(monkeypatch, tmp_path, capsys):
    pytest.importorskip("onnxsim")
    from tools import tune_coreml_voice as tuner

    elapsed = 0.0

    class Session:
        def __init__(self, accelerated):
            self.accelerated = accelerated

        def run(self, *_):
            nonlocal elapsed
            elapsed += 0.001 if self.accelerated else 0.002
            return [np.array([[3., 4.]])]

        def get_providers(self):
            return ["CoreMLExecutionProvider"]

    def simplify(_path, overwrite_input_shapes):
        samples = overwrite_input_shapes["waveform"][1]
        if samples == 8000:
            raise ValueError("unsupported graph")
        return object(), True

    monkeypatch.setattr(tuner, "time", type("Clock", (), {"perf_counter": staticmethod(lambda: elapsed)}))
    monkeypatch.setattr(tuner, "speaker_profile_dir", lambda *_: tmp_path)
    monkeypatch.setattr(tuner, "open_session", lambda *a, use_coreml=False, **kw: Session(use_coreml))
    monkeypatch.setattr(tuner.onnxsim, "simplify", simplify)
    monkeypatch.setattr(tuner.onnx, "save", lambda _, path: path.write_bytes(b"candidate"))
    stale = tmp_path / "8000.onnx"
    stale.write_bytes(b"stale candidate")
    tuner.tune(tmp_path / "voice.onnx", 4, None)
    assert not stale.exists()
    assert (tmp_path / "64000.onnx").read_bytes() == b"candidate"
    assert "0.5s selected CPU: tuning failed: unsupported graph" in capsys.readouterr().out
