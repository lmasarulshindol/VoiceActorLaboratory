import json
from unittest.mock import patch

import numpy as np
import pytest

from stream_soundboard.audio_mixer import AudioMixer
from stream_soundboard.config_store import ConfigStore
from stream_soundboard.cues import Cue, CueRunner
from tests.test_widget_gui import tk_root, widget


def test_UX_008_sample_accurate_crossfade_and_panic():
    mixer = AudioMixer(sample_rate=10, channels=2)
    mixer.play(np.tile([1.,0.], (30,1)), kind="bgm", loop=True)
    mixer.play(np.tile([0.,1.], (30,1)), kind="bgm", loop=True, crossfade=.4)
    out = mixer._mix_block(np.zeros(6))
    np.testing.assert_allclose(out[:4], [[1,0],[.75,.25],[.5,.5],[.25,.75]])
    np.testing.assert_allclose(out[4:], [[0,1],[0,1]])
    mixer.stop_all_playback()
    assert not mixer._mix_block(np.zeros(4)).any()


def test_FUNC_001_overlapping_ids_gain_stop():
    mixer = AudioMixer()
    a = mixer.play(np.ones(20)*.25, loop=True)
    b = mixer.play(np.ones(20)*.5, loop=True)
    np.testing.assert_allclose(mixer._mix_block(np.zeros(4)), .75)
    mixer.set_play_gain(b,.5)
    mixer.stop_play(a)
    np.testing.assert_allclose(mixer._mix_block(np.zeros(4)), .25)
    assert mixer.is_play_active(b)


def test_FUNC_007_failure_retry_skip_replay_and_stale_completion():
    runner = CueRunner()
    runner.sync([Cue("s","one"), Cue("s","two")])
    a = runner.begin()
    assert not runner.begin()
    runner.finish(a,False)
    assert runner.current == "one" and runner.states["one"] == "エラー"
    retry = runner.begin()
    runner.finish(retry,True)
    replay = runner.begin(replay=True)
    runner.finish(replay,True)
    assert runner.current == "two"
    stale = runner.begin()
    runner.skip()
    runner.finish(stale,True)
    assert not runner.current and runner.states["two"] == "スキップ"
    runner.back()
    assert runner.current == "two"


def test_FUNC_007_gui_resolves_stable_slot_and_holds_missing(widget, tmp_path):
    wav = tmp_path / "cue.wav"
    wav.touch()
    widget.store.state.confirm_before_play = False
    slot = widget.store.assign_slot(4, str(wav), label="暗転")
    widget.store.cues().extend([Cue(slot.slot_id), Cue("deleted-slot")])
    widget.store.move_slot(4,1)
    widget.performance.next_cue()
    assert widget._playing_slots["se"] == 1 and widget.performance.runner.cursor == 1
    widget.performance.next_cue()
    assert widget.performance.runner.cursor == 1
    assert widget.performance.runner.states[widget.store.cues()[1].cue_id] == "エラー"


def test_UX_009_migration_backup_atomic_and_recovery(tmp_path):
    path = tmp_path/"config.json"
    data = {"listeners":["旧配信"], "current_listener":"旧配信", "unknown":"keep",
            "slots_by_listener":{"旧配信":{"bgm":[{"audio_path":"a.wav","description":"start","end_description":"end","volume":.4}]}},
            "input_device_name":"mic", "output_device_name":"cable", "voice_formant":-5,
            "volume_presets":[{"name":"小","saved":True,"bgm_volume":.2,"se_volume":.3}]}
    content = json.dumps(data).encode()
    path.write_bytes(content)
    store = ConfigStore(path)
    store.load()
    assert path.with_suffix(".bak").read_bytes() == content
    slot = store.get_slots()[0]
    store.cues().append(Cue(slot.slot_id))
    store.state.profile_types["旧配信"] = "作品"
    store.save()
    saved = path.read_bytes()
    store.load()
    assert len(store.get_slots()) == 40 and store.cues()[0].slot_id == store.get_slots()[0].slot_id
    assert store.get_slots()[0].end_description == "end" and store.state.profile_types["旧配信"] == "作品"
    assert json.loads(saved)["unknown"] == "keep" and store.state.se_presets[0].volume == .3
    with patch("stream_soundboard.persistence.os.replace", side_effect=OSError("full disk")):
        with pytest.raises(OSError):
            store.save()
    assert path.read_bytes() == saved
    path.write_text("[")
    store.load()
    assert "バックアップ" in store.notice and store.get_slots()[0].volume == .4
    assert path.with_suffix(".corrupt").read_text() == "["

