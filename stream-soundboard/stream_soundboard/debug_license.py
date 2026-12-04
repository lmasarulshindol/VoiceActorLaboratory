"""Development-only license simulator. Never a real entitlement provider."""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

MODES = ("actual", "free", "pro", "expired", "cancelled", "payment-failed")
NETWORKS = ("normal", "offline", "timeout", "401", "403", "500", "invalid")


def utcnow():
    return datetime.now(timezone.utc)


def parse_time(value):
    stamp = datetime.fromisoformat(value)
    return stamp.replace(tzinfo=timezone.utc) if stamp.tzinfo is None else stamp.astimezone(timezone.utc)


@dataclass(frozen=True)
class DebugLicense:
    mode: str = "actual"
    network: str = "normal"
    now: datetime = field(default_factory=utcnow)
    expires: datetime = field(default_factory=lambda: utcnow() + timedelta(days=30))
    last_verified: datetime = field(default_factory=utcnow)

    def __post_init__(self):
        if self.mode not in MODES or self.network not in NETWORKS:
            raise ValueError("Unknown simulation mode")
        if any(t.tzinfo is None for t in (self.now, self.expires, self.last_verified)):
            raise ValueError("Timezone required")

    @property
    def is_pro(self):
        if self.mode not in ("pro", "cancelled") or self.now >= self.expires:
            return False
        if self.network == "normal":
            return True
        if self.network in ("offline", "timeout", "500"):
            return self.last_verified <= self.now < self.last_verified + timedelta(hours=72)
        return False

    @property
    def limit(self):
        return 20 if self.is_pro else 3


def unlocked_indices(slots, limit):
    """First N assigned slots of each kind, keeping original data intact."""
    counts = {"bgm": 0, "se": 0}
    result = set()
    for i, slot in enumerate(slots):
        if slot.is_assigned():
            kind = "bgm" if slot.kind == "bgm" else "se"
            counts[kind] += 1
            if counts[kind] <= limit:
                result.add(i)
    return result


def check_assignment(slots, index, kind, limit):
    if not 0 <= index < len(slots):
        raise IndexError(index)
    current = slots[index]
    if current.is_assigned() and current.kind == kind:
        return  # replacing an existing registration does not add a registration
    used = sum(s.is_assigned() and s.kind == kind for i, s in enumerate(slots) if i != index)
    if used >= limit:
        raise ValueError(f"{kind.upper()} の登録上限 {limit}件に達しました")
