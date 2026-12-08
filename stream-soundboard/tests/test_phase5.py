import numpy as np

from stream_soundboard.monitor_buffer import MonitorBuffer
from stream_soundboard.audio_mixer import AudioMixer


def test_monitor_fifo_wrap_overflow_and_zero_padding():
    ring = MonitorBuffer(4, 1)
    assert ring.push(np.array([[1], [2], [3]], dtype=np.float32)) == 0
    out = np.empty((2, 1), dtype=np.float32)
    assert ring.pop_into(out) == 2
    np.testing.assert_array_equal(out[:, 0], [1, 2])
    assert ring.push(np.array([[4], [5], [6], [7]], dtype=np.float32)) == 1
    out = np.empty((6, 1), dtype=np.float32)
    assert ring.pop_into(out) == 4
    np.testing.assert_array_equal(out[:, 0], [4, 5, 6, 7, 0, 0])
    assert ring.size == 0


def test_monitor_fifo_stereo_wrap_and_clear():
    ring = MonitorBuffer(4, 2)
    data = np.arange(12, dtype=np.float32).reshape(6, 2)
    ring.push(data[:3])
    out = np.empty((2, 2), dtype=np.float32)
    ring.pop_into(out)
    ring.push(data[3:])
    out = np.empty((4, 2), dtype=np.float32)
    ring.pop_into(out)
    np.testing.assert_array_equal(out, data[2:])
    ring.push(data)
    ring.clear()
    assert ring.pop_into(out) == 0
    assert not out.any()


def test_monitor_stop_clears_buffer():
    mixer = AudioMixer(sample_rate=16, channels=1, blocksize=2)
    mixer._monitor_stream = object()
    mixer._push_monitor(np.ones((4, 1), dtype=np.float32))
    mixer.stop_all_playback()
    assert not mixer._pop_monitor(4).any()


def test_performance_view_switch_and_pad_source_index(widget, tmp_path, monkeypatch):
    b = widget
    for i in (2, 5, 12, 15, 18, 21, 24, 27, 30):
        p = tmp_path / f"{i}.wav"
        p.touch()
        b.store.assign_slot(i, str(p))
    b.performance.change_mode("リハーサル")
    live = b.live_list
    live.view.set("パッド")
    live.change_view()
    assert live.pad_indices == [2, 5, 12, 15, 18, 21, 24, 27]
    live.turn_page(1)
    assert live.pad_indices == [30]
    seen = []
    monkeypatch.setattr(b, "_play_slot", lambda i: seen.append(i))
    live.play_pad(0)
    assert seen == [30]
    live.view.set("キュー")
    live.change_view()
    assert len(live.cue_list.get_children()) == 9
    b.performance.change_mode("準備")
    live.play_pad(0)
    assert seen == [30]
    assert b._section_frame.winfo_manager() == "pack"
