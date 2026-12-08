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


def test_preflight_reports_meanvc2_separate_weights(tmp_path):
    import check_ai_voice as check
    python = tmp_path/"python.exe"
    python.touch()
    report = check.preflight({"meanvc2":{"enabled":True,"python":str(python),"repo":str(tmp_path)}})
    assert report["meanvc2"]["status"]=="missing_requirements"
    assert any("wavlm_large_finetune.pth" in p for p in report["meanvc2"]["missing"])
    assert report["rvc"]["status"]=="not_configured"


def test_rest_protocol_over_actual_local_http(tmp_path):
    import base64
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    class FakeEngine(BaseHTTPRequestHandler):
        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            pcm = np.frombuffer(base64.b64decode(req["buffer"]), dtype="<i2")
            data = json.dumps({"timestamp":req["timestamp"],
                     "changedVoiceBase64":base64.b64encode((-pcm).astype("<i2").tobytes()).decode()}).encode()
            self.send_response(200)
            self.send_header("Content-Type","application/json")
            self.send_header("Content-Length",str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(("127.0.0.1",0), FakeEngine)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        x = np.linspace(-.2,.2,257,dtype=np.float32)
        cfg = {"url":f"http://127.0.0.1:{server.server_port}/test","block_frames":128}
        y,times = lab.local_rest(x,16000,cfg)
        assert len(times)==3 and len(y)==len(x)
        np.testing.assert_allclose(y,-x,atol=4e-5)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)
