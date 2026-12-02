import json
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import numpy as np
import pytest

from stream_soundboard.appearance import contrast, readable
from stream_soundboard.audio_mixer import AudioMixer
from stream_soundboard.config_store import ConfigStore
from stream_soundboard.control_api import ControlServer, send_action
from stream_soundboard.cues import Cue
from stream_soundboard.profile_io import export_profile, import_profile
from stream_soundboard.waveform import waveform_peaks


def test_UX_010_delete_undo_redo_branch_preserves_audio_state(widget, tmp_path):
    store = widget.store
    slot = store.assign_slot(2, str(tmp_path / "雨.wav"), "雨")
    store.cues().append(Cue(slot.slot_id, scene="夜"))
    store.save()
    store.clear_slot(2)
    store.save()
    store.set_mic_volume(0.23)
    widget.editing.restore(-1)
    assert store.get_slots()[2].label == "雨" and store.state.mic_volume == 0.23
    widget.editing.restore(1)
    assert not store.get_slots()[2].is_assigned()
    widget.editing.restore(-1)
    store.set_slot_label(2, "夕立")
    store.save()
    assert not store.history.move(store.state, 1)
    assert "枠 3" in store.history.items[-1][0]


def test_FUNC_009_export_relative_import_relink_and_invalid_no_mutation(tmp_path):
    path = tmp_path / "共有.json"
    wav = tmp_path / "音.wav"
    wav.touch()
    s = ConfigStore(tmp_path / "config.json")
    slot = s.assign_slot(3, str(wav))
    slot.category, slot.favorite = "雨", True
    s.cues().append(Cue(slot.slot_id, scene="第二幕", line="扉が開く"))
    export_profile(s, path)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["slots"][3]["audio_path"] == "音.wav"
    name, missing = import_profile(s, path)
    assert not missing and name.endswith("(2)") and s.get_slots()[3].audio_path == str(wav)
    assert s.cues()[0].line == "扉が開く"
    wav.unlink()
    name, missing = import_profile(s, path)
    assert len(missing) == 1 and "枠 4" in missing[0]
    snap = s.snapshot()
    data["cues"][0]["slot_id"] = "unresolved"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError):
        import_profile(s, path)
    assert s.state == snap


def test_FUNC_011_script_link_and_scene_survive_reorder(widget):
    slot = widget.store.assign_slot(2, "a.wav", "雷")
    widget._context_index = 2
    widget.show.append_cue()
    widget.show.open_sheet()
    cue = widget.store.cues()[0]
    widget.show.tree.selection_set(cue.cue_id)
    with patch("tkinter.simpledialog.askstring", side_effect=["地下室", "鍵を回したら"]):
        widget.show.edit_script()
    widget.store.move_slot(2, 9)
    widget._refresh_buttons()
    assert (
        "地下室" in widget.performance.cue_text.get()
        and "鍵を回したら" in widget.performance.cue_text.get()
    )
    assert cue.slot_id == slot.slot_id


def test_UX_013_waveform_short_transient_region_seek_and_stop():
    a = np.zeros((100, 2), np.float32)
    a[35, 1] = -0.8
    assert max(waveform_peaks(a, 4)) == pytest.approx(0.8)
    assert waveform_peaks(a[:0]) == ()
    m = AudioMixer(sample_rate=10)
    m.play(np.arange(10, dtype="float32") / 10, kind="bgm", loop=True, loop_range=(0.2, 0.5))
    np.testing.assert_allclose(
        m._mix_block(np.zeros(7)).ravel(), [0.2, 0.3, 0.4, 0.2, 0.3, 0.4, 0.2]
    )
    m.seek_kind("bgm", 1)
    assert m.playback_span("bgm") == (4, 10)


def test_UX_012_FUNC_013_fonts_theme_compact_and_focus(widget):
    b = widget
    original = b.appearance.style.lookup("TButton", "background")
    b.appearance.high.set(True)
    b.appearance.scale.set(1.25)
    b.appearance.compact.set(True)
    b.appearance.update()
    assert b.store.state.font_scale == 1.25
    assert b.appearance.style.lookup("TButton", "background") != original
    assert not b._preset_rows[0][0].winfo_manager()
    assert b.performance.panic.cget("takefocus") in (1, "1")
    assert (
        contrast(b.performance.panic.cget("highlightcolor"), b.performance.panic.cget("bg")) >= 4.5
    )
    b.appearance.compact.set(False)
    b.appearance.update()
    assert b._preset_rows[0][0].winfo_manager() == "pack"


def test_UX_014_labels_and_tooltips_without_color(widget):
    widget.store.set_slot_kind(0, "bgm")
    widget._refresh_buttons()
    title = widget._slot_buttons[0].cget("text")
    assert "BGM" in title and "ループ" in title
    assert widget._kind_buttons[0].bind("<FocusIn>")
    for bg in ("#2f6b4f", "#1a1d24", "#fefefe", "#503030"):
        assert contrast(readable("#84909f", bg), bg) >= 4.5


def test_FUNC_008_opt_in_loopback_cli_validation_and_session_cleanup(tmp_path):
    path = tmp_path / "control.json"
    with pytest.raises(OSError):
        send_action(path, "next")
    srv = ControlServer(path)
    seen = []
    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            accepted = executor.submit(send_action, path, "slot:40")
            for _ in range(150):
                srv.poll(seen.append)
                if seen:
                    break
                time.sleep(0.005)
            accepted.result(timeout=2)
        assert seen == ["slot:40"]
        with pytest.raises(ValueError):
            send_action(path, "slot:41")
        endpoint = json.loads(path.read_text(encoding="utf-8"))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
            for token, instant in (("wrong", time.time()), (endpoint["token"], 0)):
                client.sendto(
                    json.dumps({"id": "id", "token": token, "time": instant, "action": "mute"}).encode(),
                    ("127.0.0.1", endpoint["port"]),
                )
        srv.poll(seen.append)
        assert seen == ["slot:40"]
    finally:
        srv.close()
    assert not path.exists()


def test_UX_010_future_schema_and_corrupt_config_keep_user_files(tmp_path):
    path = tmp_path / "config.json"
    future = b'{"schema_version": 99, "future": "original"}'
    path.write_bytes(future)
    store = ConfigStore(path)
    store.load()
    store.save()
    assert store.read_only and path.read_bytes() == future


def test_UX_005_FUNC_007_preview_does_not_advance_after_decoder_or_player_failure(widget, tmp_path):
    path = tmp_path / "test.wav"
    path.touch()
    widget.store.assign_slot(1, str(path))
    widget.store.state.confirm_before_play = False
    widget.player.play.side_effect = lambda *a, **kw: kw["on_error"]("機器失敗")
    widget.performance.next_cue()
    assert widget.performance.runner.cursor == 0
    assert "エラー" in widget.performance.cue_text.get()
    assert not widget._playing_slots
