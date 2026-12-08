import json
from pathlib import Path
import sys
from unittest.mock import patch

import numpy as np
import pytest
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"tools"))
import compare_ai_voice as lab


def test_disabled_engines_never_run_and_report_not_configured(tmp_path):
    source = tmp_path/"source.wav"
    sf.write(source, np.ones(1600, dtype=np.float32)*.1, 16000)
    with patch.object(lab, "convert") as convert:
        report = lab.compare(source, {}, tmp_path/"out")
    convert.assert_not_called()
    assert set(report["engines"]) == set(lab.ENGINES)
    assert all(r["status"] == "not_configured" for r in report["engines"].values())


@pytest.mark.parametrize("url", ["http://example.com:18888/test", "https://127.0.0.1:18888/test",
                                 "http://127.0.0.1:18888/other", "http://localhost:18888/test"])
def test_rest_rejects_non_loopback_or_bad_paths(url):
    with pytest.raises(ValueError):
        lab.local_rest(np.ones(128), 48000, {"url":url})


def test_failed_conversion_does_not_reuse_stale_output(tmp_path):
    source = tmp_path/"source.wav"
    sf.write(source, np.ones(1600, dtype=np.float32)*.1, 16000)
    out = tmp_path/"out"
    out.mkdir()
    (out/"llvc.wav").touch()
    with patch.object(lab, "convert", side_effect=RuntimeError("no model")):
        report = lab.compare(source, {"llvc":{"enabled":True}}, out)
    assert report["engines"]["llvc"]["status"] == "failed"
    assert not (out/"llvc.wav").exists()


def test_valid_audio_is_not_claimed_to_be_verified_ai(tmp_path):
    source = tmp_path/"source.wav"
    sf.write(source, np.ones(1600, dtype=np.float32)*.1, 16000)
    def fake(name, cfg, audio, rate, source, output):
        sf.write(output, audio, rate)
        return [.001, .002]
    with patch.object(lab, "convert", side_effect=fake):
        report = lab.compare(source, {"rvc":{"enabled":True}}, tmp_path/"out")
    assert report["engines"]["rvc"]["status"] == "converted_unverified"
    assert report["engines"]["rvc"]["chunk_p95_ms"] == pytest.approx(1.95)


def test_silent_output_is_failure(tmp_path):
    source = tmp_path/"source.wav"
    sf.write(source, np.ones(1600, dtype=np.float32)*.1, 16000)
    def fake(name, cfg, audio, rate, source, output):
        sf.write(output, np.zeros_like(audio), rate)
        return []
    with patch.object(lab, "convert", side_effect=fake):
        report = lab.compare(source, {"beatrice":{"enabled":True}}, tmp_path/"out")
    assert report["engines"]["beatrice"]["status"] == "failed"
