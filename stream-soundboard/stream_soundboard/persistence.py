"""Atomic JSON writes and recoverable migrations in the configuration directory."""
import json
import os
import tempfile
from pathlib import Path


def atomic_bytes(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def read_object(content):
    result = json.loads(content.decode("utf-8-sig"))
    if not isinstance(result, dict):
        raise ValueError("設定のルートはオブジェクトである必要があります")
    return result


def write_json(path, data):
    atomic_bytes(path, json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8"))

