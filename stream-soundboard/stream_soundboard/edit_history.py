"""Bounded edit history; transport gains, device connections and playheads are transient."""

from copy import deepcopy

FIELDS = (
    "listeners",
    "slots_by_listener",
    "cue_sheets",
    "profile_types",
    "bgm_presets",
    "se_presets",
)


class EditHistory:
    def __init__(self, state, limit=40):
        self.limit = limit
        self.items = [("起動時", self.capture(state), state.current_listener)]
        self.index = 0

    @staticmethod
    def capture(state):
        return deepcopy({k: getattr(state, k) for k in FIELDS})

    def record(self, state):
        current = {k: getattr(state, k) for k in FIELDS}
        old = self.items[self.index][1]
        if old == current:
            return
        name = state.current_listener
        if old["listeners"] != current["listeners"]:
            label = "プロファイル追加・削除"
        elif old["slots_by_listener"] != current["slots_by_listener"]:
            before = old["slots_by_listener"].get(name, [])
            after = current["slots_by_listener"].get(name, [])
            row = next((i for i, pair in enumerate(zip(before, after)) if pair[0] != pair[1]), 0)
            label = f"枠 {row + 1} を編集"
        elif old["cue_sheets"] != current["cue_sheets"]:
            label = "キューシートを編集"
        elif old["profile_types"] != current["profile_types"]:
            label = "プロファイル分類を編集"
        else:
            label = "音量プリセットを編集"
        del self.items[self.index + 1 :]
        self.items.append((f"{name}　{label}", deepcopy(current), name))
        if len(self.items) > self.limit + 1:
            self.items.pop(0)
        self.index = len(self.items) - 1

    def move(self, state, delta):
        self.record(state)
        target = self.index + delta
        if not 0 <= target < len(self.items):
            return False
        _, snapshot, name = self.items[target]
        for key, value in deepcopy(snapshot).items():
            setattr(state, key, value)
        state.current_listener = name
        self.index = target
        return True
