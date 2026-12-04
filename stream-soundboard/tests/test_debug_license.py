from datetime import datetime, timedelta, timezone
from dataclasses import replace
import pytest

from stream_soundboard.debug_license import DebugLicense, parse_time, unlocked_indices, check_assignment
from stream_soundboard.config_store import SlotConfig

NOW = datetime(2027, 1, 1, tzinfo=timezone.utc)
PRO = DebugLicense("pro", "normal", NOW, NOW + timedelta(days=30), NOW)


@pytest.mark.parametrize("mode,limit", [
    ("actual", 3), ("free", 3), ("pro", 20), ("expired", 3),
    ("cancelled", 20), ("payment-failed", 3)])
def test_modes(mode, limit):
    assert replace(PRO, mode=mode).limit == limit


@pytest.mark.parametrize("offset,expected", [(-1, 20), (0, 3), (1, 3)])
def test_expiry_boundary(offset, expected):
    assert replace(PRO, now=PRO.expires + timedelta(seconds=offset)).limit == expected


@pytest.mark.parametrize("network", ["offline", "timeout", "500"])
def test_offline_boundary(network):
    state = replace(PRO, network=network)
    assert replace(state, now=NOW + timedelta(hours=72, seconds=-1)).limit == 20
    assert replace(state, now=NOW + timedelta(hours=72)).limit == 3
    assert replace(state, now=NOW - timedelta(seconds=1)).limit == 3


@pytest.mark.parametrize("network", ["401", "403", "invalid"])
def test_invalid_response(network):
    assert replace(PRO, network=network).limit == 3


@pytest.mark.parametrize("limit", [3, 20])
@pytest.mark.parametrize("kind", ["bgm", "se"])
def test_registration_boundary(limit, kind):
    slots = [SlotConfig(kind=kind, audio_path=str(i)) for i in range(limit)]
    slots.append(SlotConfig(kind=kind))
    check_assignment(slots, 0, kind, limit)
    with pytest.raises(ValueError):
        check_assignment(slots, limit, kind, limit)
    slots[0].audio_path = ""
    check_assignment(slots, limit, kind, limit)


def test_downgrade_preserves_and_upgrade_restores():
    slots = [SlotConfig(kind=kind, audio_path=str(i)) for kind in ("bgm", "se") for i in range(20)]
    assert unlocked_indices(slots, 3) == {0, 1, 2, 20, 21, 22}
    assert len(unlocked_indices(slots, 20)) == 40
    assert all(s.audio_path for s in slots)


def test_timezone():
    assert parse_time("2027-01-01T09:00:00+09:00") == NOW


def test_store_registration_and_kind_conversion(tmp_path):
    from stream_soundboard.debug_board import DebugStore
    store = DebugStore(tmp_path / "config.json", replace(PRO, mode="free"))
    for i in range(3):
        store.assign_slot(i, f"{i}.wav", kind="bgm")
        store.assign_slot(i + 3, f"{i}.wav", kind="se")
    with pytest.raises(ValueError):
        store.assign_slot(6, "extra.wav", kind="bgm")
    with pytest.raises(ValueError):
        store.set_slot_kind(3, "bgm")
    assert store.get_slots()[3].kind == "se"
    store.license = PRO
    store.assign_slot(6, "extra.wav", kind="bgm")
    store.license = replace(PRO, mode="free")
    assert not store.can_play(6)
    store.license = PRO
    assert store.can_play(6)
