"""Cue progress is independent of whether a looping sound is still audible."""
from __future__ import annotations

from dataclasses import dataclass, field
from uuid import uuid4


def new_id():
    return uuid4().hex


@dataclass
class Cue:
    slot_id: str
    cue_id: str = field(default_factory=new_id)
    scene: str = ""
    line: str = ""

    @classmethod
    def parse(cls, raw):
        return cls(str(raw["slot_id"]), str(raw.get("cue_id") or new_id()),
                   str(raw.get("scene") or ""), str(raw.get("line") or ""))


class CueRunner:
    def __init__(self):
        self.order = ()
        self.cursor = 0
        self.states = {}
        self.last = None
        self.pending = None
        self.serial = 0

    def sync(self, cues):
        order = tuple(c.cue_id for c in cues)
        if order != self.order:
            self.reset()
            self.order = order

    def reset(self):
        self.cancel()
        self.cursor = 0
        self.states.clear()
        self.last = None

    @property
    def current(self):
        return self.order[self.cursor] if self.cursor < len(self.order) else None

    def set_next(self, cue_id: str) -> bool:
        """Change only the cursor; an in-progress play request still owns it."""
        if self.pending or cue_id not in self.order:
            return False
        self.cursor = self.order.index(cue_id)
        return True

    def begin(self, replay=False):
        cue_id = self.last if replay else self.current
        if self.pending or not cue_id:
            return None
        self.serial += 1
        self.pending = (self.serial, cue_id, replay)
        self.states[cue_id] = "準備中"
        return self.pending

    def finish(self, ticket, success):
        if self.pending != ticket or ticket is None:
            return
        _, cue_id, replay = ticket
        self.pending = None
        self.states[cue_id] = "完了" if success else "エラー"
        if success:
            self.last = cue_id
            if not replay:
                self.cursor += 1

    def cancel(self):
        if self.pending:
            _, cue_id, replay = self.pending
            self.states[cue_id] = "完了" if replay else "待機"
            self.pending = None

    def skip(self):
        self.cancel()
        if self.current:
            self.states[self.current] = "スキップ"
            self.cursor += 1

    def back(self):
        self.cancel()
        self.cursor = max(0, self.cursor - 1)

