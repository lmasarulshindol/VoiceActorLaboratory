"""Configuration locations and a non-destructive upgrade from the old installer."""

from __future__ import annotations

import os
from pathlib import Path

from stream_soundboard.persistence import atomic_bytes, read_object

INSTALL_MARKER = "installed-mode.flag"


def user_data_dir() -> Path:
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    if not local.is_absolute():
        local = Path.home() / "AppData" / "Local" if os.name == "nt" else Path.home()
    return local / "StreamSoundboard"


def config_location(executable: Path | None) -> Path:
    if executable is None:
        return Path.home() / ".stream_soundboard" / "config.json"
    directory = executable.resolve().parent
    if (directory / INSTALL_MARKER).is_file():
        return user_data_dir() / "config.json"
    return directory / "config.json"


def copy_legacy_config(source: Path, target: Path) -> str:
    """Seed a missing per-user config. Preserve all original files at the install site."""
    try:
        target.lstat()
    except FileNotFoundError:
        pass
    else:
        return ""

    invalid = False
    user_backups = (target.with_suffix(".previous.json"), target.with_suffix(".bak"))
    old_files = (source, source.with_suffix(".previous.json"), source.with_suffix(".bak"))
    for candidate in (*user_backups, *old_files):
        try:
            content = candidate.read_bytes()
        except FileNotFoundError:
            continue
        try:
            read_object(content)
        except ValueError:
            invalid = True
            continue
        try:
            atomic_bytes(target, content, overwrite=False)
        except FileExistsError:
            # Another running copy may have saved while we were reading the old file.
            target.lstat()  # If this is not a race, surface the write error.
            return ""
        if candidate in user_backups:
            return f"ユーザー設定を {candidate.name} から復元しました"
        return f"旧設定 {candidate.name} を引き継ぎました。原本は変更していません"
    if invalid:
        return "以前の設定を読み込めませんでした。原本は変更していません"
    return ""
