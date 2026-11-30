"""Launch TranscribeZero on the device or manage its local settings from SSH."""

import argparse
from dataclasses import replace
from getpass import getpass
import json
import os
from pathlib import Path
import signal
import sys

from .app import device_ui
from .archive import inventory, prune, recover_prunes, register_backups
from .core import Settings, Store, SyncWorker


def configure(store):
    try:
        old = store.settings()
    except ValueError:
        old = Settings()
    print("Press Enter to keep the current value. Enter - to clear URL, token, or source.")

    def field(prompt, value):
        reply = input(f"{prompt} [{value or 'unset'}]: ").strip()
        return "" if reply == "-" else reply or value

    url = field("Ollama URL", old.url)
    model = field("Model", old.model)
    token = getpass("HTTPS access token (optional): ").strip()
    source = field("PulseAudio source", old.source)
    automatic = input(f"Auto sync [y/n, currently {'on' if old.automatic else 'off'}]: ").strip().lower()
    if automatic not in ("", "y", "n"):
        raise ValueError("Enter y or n for automatic sync")
    previous_token = old.token if url.rstrip("/") == old.url.rstrip("/") else ""
    settings = replace(old, url=url, model=model, source=source,
                       token="" if token == "-" else token or previous_token,
                       automatic=old.automatic if not automatic else automatic == "y")
    store.save_settings(settings)
    print("Settings saved.")


def default_data_dir():
    data_root = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share"
    return Path(data_root) / "transcribezero"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=default_data_dir())
    parser.add_argument("--framebuffer", default=(os.environ.get("APPLAUNCH_LINUX_FBDEV_DEVICE")
                                                 or os.environ.get("LV_LINUX_FBDEV_DEVICE")
                                                 or "/dev/fb0"))
    parser.add_argument("--keyboard", default=(os.environ.get("APPLAUNCH_LINUX_KEYBOARD_DEVICE")
                                               or os.environ.get("LV_LINUX_KEYBOARD_DEVICE")))
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--configure", action="store_true", help="edit settings from a terminal")
    modes.add_argument("--sync", action="store_true", help="sync saved recordings once from a terminal")
    modes.add_argument("--export-directory", action="store_true", help=argparse.SUPPRESS)
    modes.add_argument("--export-inventory", action="store_true", help=argparse.SUPPRESS)
    modes.add_argument("--recover-cleanup", action="store_true", help=argparse.SUPPRESS)
    modes.add_argument("--prune-exported", action="store_true", help=argparse.SUPPRESS)
    modes.add_argument("--register-backups", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    try:
        if args.export_directory:
            print(json.dumps(str((args.data_dir / "recordings").resolve())))
            return 0
        if args.export_inventory:
            print(json.dumps(inventory(args.data_dir / "recordings")))
            return 0
        if args.register_backups:
            count = register_backups(args.data_dir / "recordings", json.load(sys.stdin))
            print(f"Verified {count} pair(s) for in-app storage cleanup.")
            return 0
        store = Store(args.data_dir)
        with store.lock():
            if args.configure:
                configure(store)
            elif args.recover_cleanup:
                recover_prunes(store.recordings)
            elif args.prune_exported:
                plan = json.load(sys.stdin)
                recover_prunes(store.recordings)
                print(f"Removed {prune(store.recordings, plan)} verified recording pair(s) from the Zero.")
            else:
                store.recover()
                if args.sync:
                    worker = SyncWorker(store)
                    worker.sync_once()
                    print(worker.status)
                    return 0 if worker.status == "All recordings synced" else 1
                device_ui(store, args.framebuffer, args.keyboard)
    except (RuntimeError, ValueError, OSError, ImportError, EOFError) as error:
        print(f"TranscribeZero: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    raise SystemExit(main())
