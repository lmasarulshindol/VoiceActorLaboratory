"""Experimental asynchronous fixed-block conversion, not wired into the mixer.

One worker owns the converter state. The audio caller never waits for inference.
Faults are latched; closing/restarting creates a new worker and new model session.
"""
from __future__ import annotations

import queue
import threading
import time

import numpy as np


class VoiceWorker:
    def __init__(self, converter, frames, rate, depth=2):
        if not 128 <= frames <= rate or not 8000 <= rate <= 48000 or not 1 <= depth <= 8:
            raise ValueError("Invalid conversion block format")
        self.converter = converter
        self.frames, self.rate = frames, rate
        self.inputs = queue.Queue(depth)
        self.outputs = queue.Queue(depth)
        self.closed = threading.Event()
        self.fault = ""
        self.dropped_inputs = 0
        self.dropped_outputs = 0
        self.underflows = 0
        self.processed = 0
        self.last_inference_ms = None
        self.worker = threading.Thread(target=self._run, daemon=True, name="ai-voice-experiment")
        self.worker.start()

    def _run(self):
        while not self.closed.is_set():
            try:
                block = self.inputs.get(timeout=.05)
            except queue.Empty:
                continue
            started = time.perf_counter()
            try:
                result = np.asarray(self.converter(block), dtype=np.float32)
                if result.shape != (self.frames,) or not np.isfinite(result).all():
                    raise ValueError("Unexpected inference block length or nonfinite audio")
                result = np.clip(result, -1, 1)
            except Exception as exc:
                self.fault = str(exc) or type(exc).__name__
                return
            self.last_inference_ms = (time.perf_counter()-started)*1000
            self.processed += 1
            if self.closed.is_set():
                return
            try:
                self.outputs.put_nowait(result)
            except queue.Full:
                self.dropped_outputs += 1
                self.fault = "AI output backlog; restart required"
                return

    def submit(self, audio):
        """Submit exactly one mono float32 block, with bounded queue capacity."""
        if self.closed.is_set() or self.fault:
            return False
        x = np.asarray(audio, dtype=np.float32)
        if x.shape != (self.frames,) or not np.isfinite(x).all():
            self.fault = "Invalid input block"
            return False
        try:
            self.inputs.put_nowait(x.copy())
            return True
        except queue.Full:
            self.dropped_inputs += 1
            # Dropping a chunk invalidates temporal model state. Fail closed.
            self.fault = "AI input backlog; restart required"
            return False

    def read(self):
        """Return one block or silence. Never leak the unconverted microphone."""
        if self.closed.is_set() or self.fault:
            return np.zeros(self.frames, dtype=np.float32)
        try:
            result = self.outputs.get_nowait()
        except queue.Empty:
            self.underflows += 1
            return np.zeros(self.frames, dtype=np.float32)
        return result if not self.fault else np.zeros(self.frames, dtype=np.float32)

    def snapshot(self):
        return dict(processed=self.processed, dropped_inputs=self.dropped_inputs,
                    dropped_outputs=self.dropped_outputs, underflows=self.underflows,
                    last_inference_ms=self.last_inference_ms, fault=self.fault)

    def close(self, timeout=0):
        """Stop accepting or publishing results. Bounded join is optional off callback."""
        self.closed.set()
        if timeout:
            self.worker.join(timeout)
        return not self.worker.is_alive()
