"""Keyboard-first interface for the Cardputer Zero display."""

from array import array
from dataclasses import dataclass, replace
import fcntl
from functools import lru_cache
import mmap
import os
from pathlib import Path
import select
from shutil import disk_usage
import struct
import sys
import textwrap
from time import monotonic
from typing import Optional

from . import archive
from .core import MAX_CAPTURE_SECONDS, Recorder, Settings, SyncWorker

WIDTH = 320
HEIGHT = 170
FONT_ROOT = Path("/usr/share/fonts/truetype/dejavu")
KEYS = {
    1: "ESC", 14: "BACKSPACE", 15: "TAB", 28: "ENTER", 57: "SPACE",
    96: "ENTER", 103: "UP", 108: "DOWN", 102: "HOME",
    39: "#", 40: "$", 41: "%", 43: "^", 51: "&", 52: "*",
    53: "(", 55: "~", 69: "`", 70: "_", 71: "-", 72: "+", 73: "=",
    74: "[", 75: "]", 76: "{", 77: "}", 79: ";", 80: ":", 81: "'",
    82: '"', 83: "<", 85: ">", 86: "\\", 89: "|", 90: ",", 91: ".",
    92: "/", 93: "?", 94: ")", 12: "-", 26: "!", 27: "@",
}
SETTINGS_FIELDS = ("Server URL", "Model name", "Access token", "Auto sync")


def cardputer_key(code, shifted=False):
    for start, row in ((2, "1234567890"), (16, "qwertyuiop"), (30, "asdfghjkl"), (44, "zxcvbnm")):
        if 0 <= code - start < len(row):
            char = row[code - start]
            return char.upper() if shifted else char
    return KEYS.get(code)


class Keyboard:
    def __init__(self, path=None):
        from evdev import InputDevice, list_devices

        self.device = None
        self.shifts = set()
        self.caps = False
        wired = "/dev/input/by-path/platform-3f804000.i2c-event"
        for candidate in ([path] if path else [wired, *list_devices()]):
            try:
                device = InputDevice(candidate)
            except OSError:
                continue
            if {15, 16, 28, 57}.issubset(device.capabilities().get(1, [])):
                self.device = device
                return
            device.close()
        raise OSError("Could not open the Cardputer Zero keyboard")

    def read(self, timeout):
        if not select.select([self.device.fd], [], [], timeout)[0]:
            return
        try:
            for event in self.device.read():
                if event.type != 1:  # Linux EV_KEY
                    continue
                if event.code in (42, 54):
                    if event.value:
                        self.shifts.add(event.code)
                    else:
                        self.shifts.discard(event.code)
                    continue
                if event.value == 1 and event.code == 58:
                    self.caps = not self.caps
                if event.value == 1 or (event.value == 2 and event.code in (14, 33, 45, 103, 108)):
                    key = cardputer_key(event.code, bool(self.shifts) ^ self.caps)
                    if key:
                        yield key, event.value == 2
        except BlockingIOError:
            return

    def close(self):
        self.device.close()


def rgb565(image, offsets):
    red, green, blue = offsets
    channels = iter(image.tobytes())
    pixels = array("H", ((r >> 3) << red | (g >> 2) << green | (b >> 3) << blue
                         for r, g, b in zip(channels, channels, channels)))
    if sys.byteorder != "little":
        pixels.byteswap()
    return pixels.tobytes()


def rgb8888(image, offsets, opaque):
    red, green, blue = offsets
    channels = iter(image.tobytes())
    pixels = array("I", (opaque | r << red | g << green | b << blue
                         for r, g, b in zip(channels, channels, channels)))
    if sys.byteorder != "little":
        pixels.byteswap()
    return pixels.tobytes()


class Framebuffer:
    def __init__(self, path):
        with open(path, "r+b", buffering=0) as framebuffer:
            variable, fixed = bytearray(160), bytearray(128)
            fcntl.ioctl(framebuffer, 0x4600, variable)  # FBIOGET_VSCREENINFO
            fcntl.ioctl(framebuffer, 0x4602, fixed)     # FBIOGET_FSCREENINFO
            fields = struct.unpack_from("@19I", variable)
            width, height, _, _, x, y, depth, _ = fields[:8]
            red, green, blue = (fields[i:i + 3] for i in (8, 11, 14))
            self.offsets = (red[0], green[0], blue[0])
            lengths = tuple(field[1:] for field in (red, green, blue))
            is_rgb565 = (depth == 16 and lengths == ((5, 0), (6, 0), (5, 0))
                         and self.offsets in ((11, 5, 0), (0, 5, 11)))
            is_rgb8888 = (depth == 32 and lengths == ((8, 0),) * 3
                          and self.offsets in ((16, 8, 0), (0, 8, 16))
                          and (fields[18] == 0 or fields[17:19] == (24, 8)))
            self.bytes_per_pixel = depth // 8
            self.opaque = 0xff000000 if is_rgb8888 and fields[18] == 8 else 0
            info = struct.unpack_from("@16sLIIIIHHHI", fixed)
            memory_size, stride = info[2], info[9]
            self.start = y * stride + x * self.bytes_per_pixel
            self.stride = stride
            if ((width, height) != (WIDTH, HEIGHT) or not (is_rgb565 or is_rgb8888)
                    or stride < (x + WIDTH) * self.bytes_per_pixel
                    or self.start + (HEIGHT - 1) * stride + WIDTH * self.bytes_per_pixel > memory_size):
                raise OSError("Expected the 320 x 170 Cardputer Zero framebuffer")
            self.memory = mmap.mmap(framebuffer.fileno(), memory_size, access=mmap.ACCESS_WRITE)

    def show(self, image):
        pixels = (rgb565(image, self.offsets) if self.bytes_per_pixel == 2
                  else rgb8888(image, self.offsets, self.opaque))
        row_size = WIDTH * self.bytes_per_pixel
        if self.stride == row_size:
            self.memory[self.start:self.start + len(pixels)] = pixels
            return
        for row in range(HEIGHT):
            offset = self.start + row * self.stride
            self.memory[offset:offset + row_size] = pixels[row * row_size:(row + 1) * row_size]

    def close(self):
        self.memory.close()


@dataclass(frozen=True)
class Screen:
    title: str
    label: str
    lines: tuple
    footer: tuple
    colour: str = "#70dcc7"
    selected: int = -1


@dataclass(frozen=True)
class Storage:
    plan: dict
    removable_bytes: int
    free_bytes: Optional[int]
    backup_error: bool


def _size_label(size):
    if size < 1024:
        return f"{size} B"
    for unit in ("KiB", "MiB", "GiB", "TiB"):
        size /= 1024
        if size < 1024 or unit == "TiB":
            return f"{size:.1f} {unit}"


def _pair_count(count):
    return f"{count} {'pair' if count == 1 else 'pairs'}"


@lru_cache
def _font(size, bold=False):
    from PIL import ImageFont

    name = "DejaVuSansMono-Bold.ttf" if bold else "DejaVuSansMono.ttf"
    return ImageFont.truetype(str(FONT_ROOT / name), size)


def render(screen):
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (WIDTH, HEIGHT), "#131925")
    draw = ImageDraw.Draw(image)

    def text(x, y, value, size, colour, bold=False):
        font = _font(size, bold)
        while value and font.getlength(value) > WIDTH - x - 8:
            value = value[:-1]
        draw.text((x, y), value, font=font, fill=colour)

    draw.rectangle((0, 0, WIDTH, 30), fill="#1b2638")
    text(10, 4, screen.title, 18, "#f3f7fb", True)
    text(10, 35, screen.label, 14, screen.colour, True)
    for index, line in enumerate(screen.lines[:4]):
        y = 60 + index * 18
        if index == screen.selected:
            draw.rectangle((6, y - 1, 312, y + 16), fill="#283b50")
        text(10, y, line, 13, "#e2ebf7")
    draw.line((8, 134, 312, 134), fill="#45576e")
    for index, line in enumerate(screen.footer[:2]):
        text(10, 137 + index * 15, line, 11, "#bdcbe1")
    return image


class App:
    def __init__(self, store):
        self.store = store
        self.recorder = Recorder(store)
        self.worker = SyncWorker(store)
        self.running = True
        self.page = "home"
        self.field = 0
        self.draft = None
        self.message = ""
        self.recording_since = None
        self.note_index = 0
        self.notes = []
        self.pending = 0
        self.notes_updated = float("-inf")
        self.transcript = ()
        self.scroll = 0
        self.storage = None
        self.storage_updated = float("-inf")

    def close(self):
        self.worker.close()
        if self.recording_since is not None:
            self.recorder.stop()

    def tick(self):
        if self.page == "cleaning":
            self._remove_backed_up()
        if self.recording_since is None:
            return
        if self.recorder.ended():
            self._stop_recording("Mic stopped. Audio saved.")
        elif monotonic() - self.recording_since >= MAX_CAPTURE_SECONDS:
            self._stop_recording("Time limit. Audio saved.")

    def _stop_recording(self, message="Audio saved"):
        try:
            saved = self.recorder.stop()
            if saved:
                self.note_index = 0
                self.notes_updated = float("-inf")
                self.message = message
                self.worker.notify()
            else:
                self.message = "No audio captured. Check mic."
        except (OSError, ValueError):
            self.message = "Save failed. Audio kept for recovery."
        finally:
            self.recording_since = None

    def _toggle_recording(self):
        if self.recording_since is not None:
            self._stop_recording()
            return
        try:
            try:
                source = self.store.settings().source
            except (OSError, ValueError):
                source = ""
            self.recorder.start(source)
        except (OSError, RuntimeError):
            self.message = "Could not open microphone or storage."
            return
        self.recording_since = monotonic()
        self.message = ""

    def _selected_recording(self):
        if monotonic() - self.notes_updated >= 1:
            self.notes = self.store.audio()
            self.pending = sum(not note.with_suffix(".txt").exists() for note in self.notes)
            self.notes_updated = monotonic()
        if not self.notes:
            return None
        self.note_index = min(self.note_index, len(self.notes) - 1)
        return self.notes[-1 - self.note_index]

    def _open_transcript(self):
        selected = self._selected_recording()
        if selected is None:
            return
        try:
            text = selected.with_suffix(".txt").read_text(encoding="utf-8")
        except FileNotFoundError:
            self.message = "" if self.worker.active_recording == selected else "Transcript is waiting for sync"
            return
        except (OSError, UnicodeError):
            self.message = "Could not read transcript"
            return
        self.transcript = tuple(
            line for paragraph in text.splitlines() for line in (textwrap.wrap(paragraph, 37) or [""])
        ) or ("No speech transcribed.",)
        self.scroll = 0
        self.page = "transcript"
        self.message = ""

    def _refresh_storage(self):
        recordings = self.store.recordings
        plan = {}
        removable_bytes = 0
        backup_error = False
        try:
            for stem, hashes in archive.backup_plan(recordings).items():
                try:
                    size = sum((recordings / f"{stem}.{suffix}").stat().st_size
                               for suffix in ("wav", "txt"))
                except FileNotFoundError:
                    continue
                plan[stem] = hashes
                removable_bytes += size
        except (OSError, ValueError):
            plan = {}
            removable_bytes = 0
            backup_error = True
        try:
            free_bytes = disk_usage(recordings).free
        except OSError:
            free_bytes = None
        self.storage = Storage(plan, removable_bytes, free_bytes, backup_error)
        self.storage_updated = monotonic()

    def _storage_key(self, key):
        if self.page == "storage":
            if key == "ESC":
                self.page = "home"
                self.message = ""
            elif key == "ENTER" and self.storage and self.storage.plan:
                self.page = "cleanup-review"
        elif self.page == "cleanup-review":
            if key == "ESC":
                self.page = "storage"
                self.storage = None
            elif key == "D":
                self.page = "cleaning"

    def _remove_backed_up(self):
        try:
            removed = archive.prune_recorded_backups(self.store.recordings, self.storage.plan)
        except ValueError:
            self.message = "Cleanup stopped. Back up again."
        except OSError:
            self.message = "Cleanup stopped. Check storage."
        else:
            self.message = f"Removed {_pair_count(removed)}"
        self.storage = None
        self.notes_updated = float("-inf")
        self.page = "storage"

    def _storage_screen(self):
        title = "Recordings & Storage"
        if self.page == "cleaning":
            return Screen(title, "Verifying recording pairs", ("Please wait...",), ())
        if self.page == "cleanup-review":
            amount = _size_label(self.storage.removable_bytes)
            return Screen("Remove from this device?", f"{_pair_count(len(self.storage.plan))} (~{amount})",
                          ("Remove audio and transcripts", "from this device.",
                           "Keep your verified computer", "copies. Check them first."),
                          ("D Remove   Esc Cancel",), "#ff9a8d")
        self._selected_recording()
        if self.storage is None or monotonic() - self.storage_updated >= 1:
            self._refresh_storage()
        storage = self.storage
        count = len(storage.plan)
        removable = _pair_count(count)
        if count:
            removable += f" (~{_size_label(storage.removable_bytes)})"
        free = "unknown" if storage.free_bytes is None else _size_label(storage.free_bytes)
        label = "Could not read backups" if storage.backup_error else "On this device"
        lines = (f"{self.pending} waiting for transcription",
                 f"{len(self.notes) - self.pending} transcribed ({count} backed up)",
                 f"Free space: {free}", f"Removable: {removable}")
        footer = ("Enter Review cleanup   Esc Back",) if count else ("Esc Back",)
        return Screen(title, self.message or label, lines, footer, "#ff9a8d" if storage.backup_error else "#70dcc7")

    def key(self, key, repeat=False):
        if self.page == "settings":
            if repeat and len(key) == 1:
                return
            self._edit_settings(key)
            return
        if self.page in ("storage", "cleanup-review", "cleaning"):
            if not repeat:
                self._storage_key(key.upper())
            return
        key = {"F": "UP", "X": "DOWN"}.get(key.upper(), key)
        if self.page == "transcript":
            if key == "ESC":
                self.page = "home"
            elif key == "UP":
                self.scroll = max(0, self.scroll - 1)
            elif key == "DOWN":
                self.scroll = min(max(0, len(self.transcript) - 4), self.scroll + 1)
            return

        if key == "ESC":
            self.running = False
        elif key == "ENTER":
            self._toggle_recording()
        elif key.upper() == "S":
            self.message = "Retry queued" if self.worker.request() else "Sync requested"
        elif self.recording_since is None:
            if key.upper() == "C":
                try:
                    self.draft = self.store.settings()
                except (OSError, ValueError):
                    self.draft = Settings()
                self.message = ""
                self.field = 0
                self.page = "settings"
            elif key.upper() == "T":
                self._open_transcript()
            elif key.upper() == "D" and not repeat:
                self.message = ""
                self.storage = None
                self.notes_updated = float("-inf")
                self.page = "storage"
            elif key in ("UP", "DOWN"):
                self.note_index = max(0, self.note_index + (1 if key == "UP" else -1))
                self._selected_recording()

    def _edit_settings(self, key):
        self.message = ""
        if key == "ESC":
            self.page = "home"
        elif key == "ENTER":
            try:
                self.store.save_settings(self.draft)
            except ValueError as error:
                self.message = str(error)
            except OSError:
                self.message = "Could not save settings"
            else:
                self.page = "home"
                self.worker.notify()
        elif key in ("TAB", "UP", "DOWN"):
            self.field = (self.field + (-1 if key == "UP" else 1)) % len(SETTINGS_FIELDS)
        elif self.field == 3:
            if key == "SPACE":
                self.draft = replace(self.draft, automatic=not self.draft.automatic)
        else:
            name = ("url", "model", "token")[self.field]
            value = getattr(self.draft, name)
            if key == "BACKSPACE":
                updated = value[:-1]
            elif len(key) == 1 and len(value) < (512, 160, 2048)[self.field]:
                updated = value + key
            else:
                return
            if name == "url" and value != updated:
                self.draft = replace(self.draft, url=updated, token="")
            else:
                self.draft = replace(self.draft, **{name: updated})

    def screen(self):
        if self.page == "settings":
            values = (self.draft.url or "(unset)", self.draft.model, "*" * len(self.draft.token) or "(optional)",
                      "On" if self.draft.automatic else "Off")
            lines = tuple(f"{label:<12} {value if len(value) <= 25 else '...' + value[-22:]}"
                          for label, value in zip(SETTINGS_FIELDS, values))
            return Screen("Ollama settings", self.message or "Processing server", lines,
                          ("Tab/Arrows Select   Space Toggle", "Enter Save   Esc Cancel"), selected=self.field)
        if self.page == "transcript":
            return Screen("Transcript", f"Line {self.scroll + 1} / {len(self.transcript)}",
                          self.transcript[self.scroll:self.scroll + 4], ("F/X Scroll    Esc Back",))
        if self.page in ("storage", "cleanup-review", "cleaning"):
            return self._storage_screen()
        selected = self._selected_recording()
        status = self.worker.status
        if selected is None:
            note = "No recordings yet"
        else:
            state = "Queued"
            if selected.with_suffix(".txt").exists():
                state = "Backed up" if archive.backup_receipt(self.store.recordings, selected.stem) else "Text ready"
            stamp = selected.stem[:18].replace("_", " ")
            note = f"{stamp}   {state}"
        lines = (note, f"{self.pending} waiting", status, self.message)
        if self.recording_since is not None:
            elapsed = int(monotonic() - self.recording_since)
            minutes, seconds = divmod(elapsed, 60)
            return Screen("TranscribeZero", f"RECORDING   {minutes:02}:{seconds:02}",
                          lines, ("Enter Stop & save    S Sync now",), "#ff9a8d")
        return Screen("TranscribeZero", "Ready to record", lines,
                      ("Enter Record  S Sync  C Setup  T Text", "F/X Browse   D Storage   Esc Exit"))


def device_ui(store, framebuffer_path, keyboard_path):
    keyboard = Keyboard(keyboard_path)
    try:
        framebuffer = Framebuffer(framebuffer_path)
        try:
            app = App(store)
            try:
                app.worker.start()
                last_screen = None
                while app.running:
                    screen = app.screen()
                    if screen != last_screen:
                        framebuffer.show(render(screen))
                        last_screen = screen
                    # Show the progress frame before tick checks hashes on disk.
                    app.tick()
                    for key, repeat in keyboard.read(.15):
                        app.key(key, repeat=repeat)
                        if not app.running:
                            break
            finally:
                app.close()
        finally:
            framebuffer.close()
    finally:
        keyboard.close()
