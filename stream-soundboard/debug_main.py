"""Explicit development launcher. Not included in the shipped executable."""
import argparse
import sys
from pathlib import Path


def main():
    if getattr(sys, "frozen", False):
        raise SystemExit("Debug launcher cannot run from a packaged binary")
    from stream_soundboard.debug_license import DebugLicense, MODES, NETWORKS, parse_time
    parser = argparse.ArgumentParser(description="Stream Soundboard development-only launcher")
    parser.add_argument("--debug", action="store_true", required=True)
    parser.add_argument("--license", choices=MODES, default="actual")
    parser.add_argument("--network", choices=NETWORKS, default="normal")
    parser.add_argument("--mock-date", type=parse_time)
    parser.add_argument("--expires", type=parse_time)
    parser.add_argument("--last-verified", type=parse_time)
    parser.add_argument("--debug-reset", action="store_true")
    args = parser.parse_args()
    default = DebugLicense()
    try:
        license = default if args.debug_reset else DebugLicense(
            args.license, args.network, args.mock_date or default.now,
            args.expires or default.expires, args.last_verified or default.last_verified)
    except ValueError as exc:
        parser.error(str(exc))
    import tkinter as tk
    from stream_soundboard.debug_board import DebugStore, DebugBoard
    store = DebugStore(Path.home() / ".stream_soundboard-debug" / "config.json", license)
    store.load()
    # Never automatically start output from a previous debugging session.
    store.state.mix_enabled = False
    root = tk.Tk()
    try:
        from tkinterdnd2 import TkinterDnD
        TkinterDnD.require(root)
    except (ImportError, RuntimeError, tk.TclError):
        pass
    DebugBoard(root, store)
    root.mainloop()


if __name__ == "__main__":
    main()
