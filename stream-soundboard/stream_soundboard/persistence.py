"""Atomic JSON writes and recoverable migrations in the configuration directory."""
import json
import os
import tempfile
from pathlib import Path


def atomic_bytes(path, content, *, overwrite=True):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        if overwrite:
            os.replace(temp, path)
        elif os.name == "nt":
            os.rename(temp, path)  # Windows rename fails if the destination exists.
        else:
            os.link(temp, path)  # POSIX rename would overwrite an existing destination.
    finally:
        Path(temp).unlink(missing_ok=True)


def read_object(content):
    result = json.loads(content.decode("utf-8-sig"))
    if not isinstance(result, dict):
        raise ValueError("設定のルートはオブジェクトである必要があります")
    return result


def write_json(path, data):
    atomic_bytes(path, json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8"))

