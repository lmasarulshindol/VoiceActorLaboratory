"""Portable profile documents. Device settings stay local to the machine."""

import os
from dataclasses import asdict
from pathlib import Path, PureWindowsPath

from .config_store import ConfigStore, SLOT_COUNT
from .cues import Cue
from .persistence import read_object, write_json


def export_profile(store, path):
    path = Path(path)
    name = store.state.current_listener
    slots = [asdict(s) for s in store.get_slots()]
    for slot in slots:
        source = slot["audio_path"]
        if source:
            if PureWindowsPath(source).is_absolute() and not Path(source).is_absolute():
                continue
            try:
                slot["audio_path"] = Path(
                    os.path.relpath(Path(source).resolve(), path.parent.resolve())
                ).as_posix()
            except ValueError:  # another Windows drive
                slot["audio_path"] = source
    write_json(
        path,
        {
            "format": "stream-soundboard-profile",
            "version": 1,
            "name": name,
            "purpose": store.state.profile_types.get(name, "作品"),
            "slots": slots,
            "cues": [asdict(c) for c in store.cues()],
        },
    )


def import_profile(store, path):
    path = Path(path)
    doc = read_object(path.read_bytes())
    if doc.get("format") != "stream-soundboard-profile" or doc.get("version") != 1:
        raise ValueError("対応するプロファイル形式・版を選んでください")
    raw, cues = doc.get("slots"), doc.get("cues", [])
    if (
        not isinstance(raw, list)
        or len(raw) > SLOT_COUNT
        or not all(isinstance(s, dict) for s in raw)
        or not isinstance(cues, list)
        or not all(isinstance(c, dict) and c.get("slot_id") for c in cues)
    ):
        raise ValueError("枠またはキューの形式が不正です")
    slots = ConfigStore._parse_slots(raw)
    if any(s.loop_start >= s.loop_end for s in slots):
        raise ValueError("ループ終了位置は開始位置より後にしてください")
    cues = [Cue.parse(c) for c in cues]
    slot_ids = {s.slot_id for s in slots}
    if (
        len(slot_ids) != len(slots)
        or len({c.cue_id for c in cues}) != len(cues)
        or any(c.slot_id not in slot_ids for c in cues)
    ):
        raise ValueError("キューと枠のIDが不正です")
    missing = []
    for i, slot in enumerate(slots):
        if slot.audio_path:
            source = Path(slot.audio_path)
            if not source.is_absolute() and not PureWindowsPath(slot.audio_path).is_absolute():
                source = (path.parent / source).resolve()
                slot.audio_path = str(source)
            if not source.is_file():
                missing.append(f"枠 {i + 1}: {slot.audio_path}")
    base = str(doc.get("name") or "読込プロファイル").strip() or "読込プロファイル"
    name = base
    suffix = 2
    while name in store.state.listeners:
        name = f"{base} ({suffix})"
        suffix += 1
    store.add_listener(name)
    store.state.slots_by_listener[name] = slots
    store.state.profile_types[name] = str(doc.get("purpose") or "作品")
    store.state.cue_sheets[name] = cues
    store.set_current_listener(name)
    return name, missing
