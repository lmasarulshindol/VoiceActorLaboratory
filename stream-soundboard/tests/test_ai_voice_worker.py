import threading
import time

import numpy as np
import pytest

from stream_soundboard.ai_voice_worker import VoiceWorker


def until(predicate, timeout=2):
    end = time.monotonic()+timeout
    while not predicate():
        if time.monotonic() >= end:
            pytest.fail("worker did not reach expected state")
        time.sleep(.005)


def test_inference_is_async_and_never_leaks_raw_voice():
    entered, release = threading.Event(), threading.Event()
    def convert(x):
        entered.set()
        assert release.wait(2)
        return -x
    worker = VoiceWorker(convert, 128, 16000)
    try:
        x = np.full(128,.2,dtype=np.float32)
        assert worker.submit(x)
        assert entered.wait(2)
        assert not worker.read().any()
        x[:] = 0
        release.set()
        until(lambda: worker.outputs.qsize()==1)
        np.testing.assert_allclose(worker.read(), -.2)
        assert worker.snapshot()["underflows"] == 1
    finally:
        release.set()
        worker.close(2)


def test_backlog_fails_closed_and_no_stale_output_after_close():
    entered, release = threading.Event(), threading.Event()
    def convert(x):
        entered.set()
        release.wait(2)
        return x
    worker = VoiceWorker(convert, 128, 16000, depth=1)
    x = np.full(128,.3,dtype=np.float32)
    try:
        assert worker.submit(x)
        assert entered.wait(2)
        assert worker.submit(x)
        assert not worker.submit(x)
        assert worker.snapshot()["dropped_inputs"] == 1
        assert worker.fault
        assert not worker.read().any()
        worker.close()
        release.set()
        assert worker.close(2)
        assert not worker.read().any()
        assert not worker.submit(x)
    finally:
        release.set()
        worker.close(2)


@pytest.mark.parametrize("convert", [lambda x: np.ones(1), lambda x: x*np.nan])
def test_invalid_output_latches_fault(convert):
    worker = VoiceWorker(convert,128,16000)
    try:
        assert worker.submit(np.ones(128,dtype=np.float32))
        until(lambda: bool(worker.fault))
        assert not worker.read().any()
        assert not worker.submit(np.ones(128,dtype=np.float32))
    finally:
        worker.close(2)


def test_output_overflow_fails_closed():
    worker = VoiceWorker(lambda x: x,128,16000,depth=1)
    try:
        x = np.ones(128,dtype=np.float32)
        assert worker.submit(x)
        until(lambda: worker.outputs.qsize()==1)
        assert worker.submit(x)
        until(lambda: bool(worker.fault))
        assert worker.snapshot()["dropped_outputs"]==1
        assert not worker.read().any()
    finally:
        worker.close(2)
