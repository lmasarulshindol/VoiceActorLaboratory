"""One decoder worker, shared in-flight requests and a byte-bounded LRU."""

from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from threading import RLock

from .waveform import waveform_peaks
from .sample_loader import load_prepared


class AudioCache:
    def __init__(self, max_bytes=128 * 1024 * 1024, loader=load_prepared):
        self.limit = max_bytes
        self.loader = loader
        self.worker = ThreadPoolExecutor(1, thread_name_prefix="soundboard-decode")
        self.lock = RLock()
        self.ready = OrderedDict()
        self.pending = {}
        self.checked = {}
        self.waves = OrderedDict()
        self.size = 0
        self.closed = False

    @staticmethod
    def key(path, rate, channels, loudness_target=None):
        path = Path(path).resolve()
        stat = path.stat()
        key = (path, stat.st_mtime_ns, stat.st_size, rate, channels)
        return key if loudness_target is None else (*key, float(loudness_target))

    def state(self, key):
        with self.lock:
            if key in self.ready:
                return "準備済"
            if key in self.pending:
                return "準備中"
            return self.checked.get(key, "未読込")

    def wave(self, key):
        with self.lock:
            return self.waves.get(key)

    def _decode(self, key):
        data = self.loader(key[0], key[3], key[4], *key[5:])
        envelope = waveform_peaks(data)
        with self.lock:
            if not self.closed:
                self.waves[key] = (envelope, len(data))
                if len(self.waves) > 256:
                    self.waves.popitem(last=False)
        return data

    def request(self, key):
        with self.lock:
            if self.closed:
                raise RuntimeError("キャッシュは終了しました")
            if key in self.ready:
                self.ready.move_to_end(key)
                f = Future()
                f.set_result(self.ready[key])
                return f
            if key not in self.pending:
                future = self.worker.submit(self._decode, key)
                self.pending[key] = future
                future.add_done_callback(lambda f: self._finished(key, f))
                return future
            return self.pending[key]

    def _finished(self, key, future):
        with self.lock:
            self.pending.pop(key, None)
            if self.closed or future.cancelled():
                return
            error = future.exception()
            if error:
                self.checked[key] = f"失敗: {error}"
                return
            data = future.result()
            data.flags.writeable = False
            self.checked[key] = "確認済・再読込"
            if data.nbytes <= self.limit:
                while self.size + data.nbytes > self.limit:
                    _, old = self.ready.popitem(last=False)
                    self.size -= old.nbytes
                self.ready[key] = data
                self.size += data.nbytes

    def close(self):
        with self.lock:
            self.closed = True
            self.ready.clear()
            self.checked.clear()
            self.waves.clear()
            self.size = 0
        self.worker.shutdown(wait=False, cancel_futures=True)
