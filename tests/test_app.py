from tempfile import TemporaryDirectory
import unittest
import struct
from unittest.mock import patch
from pathlib import Path

from transcribezero import archive
from transcribezero.__main__ import configure
from transcribezero.app import App, Framebuffer, cardputer_key, render, rgb565
from transcribezero.core import Settings, Store


class InterfaceTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Store(Path(directory.name))
        self.app = App(self.store)
        self.addCleanup(self.app.close)

    def test_configured_token_is_masked(self):
        self.store.save_settings(Settings("https://notes.example", token="secret-token"))
        self.app.key("C")
        self.app.key("TAB")
        self.app.key("TAB")
        screen = self.app.screen()
        self.assertIn("************", str(screen))
        self.assertNotIn("secret-token", str(screen))
        image = render(screen)
        self.assertEqual(image.size, (320, 170))

    def test_settings_require_explicit_automatic_toggle(self):
        self.app.key("C")
        for character in "http://ollama.example:11434":
            self.app.key(character)
        self.app.key("ENTER")
        self.assertFalse(self.store.settings().automatic)
        self.app.key("C")
        self.app.key("UP")
        self.app.key("SPACE")
        self.app.key("ENTER")
        self.assertTrue(self.store.settings().automatic)

    def test_cardputer_symbol_keys_can_enter_ollama_url_and_model(self):
        self.assertEqual(cardputer_key(80), ":")
        self.assertEqual(cardputer_key(92), "/")
        self.assertEqual(cardputer_key(91), ".")
        self.assertEqual(cardputer_key(16), "q")
        self.assertEqual(cardputer_key(16, shifted=True), "Q")

    def test_f_and_x_browse_recordings_alongside_fn_arrows(self):
        for name in ("older", "recent"):
            (self.store.recordings / f"{name}.wav").touch()
        self.assertIn("recent", self.app.screen().lines[0])
        self.app.key(cardputer_key(33))
        self.assertIn("older", self.app.screen().lines[0])
        self.app.key("DOWN")
        self.assertIn("recent", self.app.screen().lines[0])
        self.app.key("UP")
        self.app.key(cardputer_key(45))
        self.assertIn("recent", self.app.screen().lines[0])

    def test_f_and_x_scroll_a_transcript_alongside_fn_arrows(self):
        (self.store.recordings / "interview.wav").touch()
        (self.store.recordings / "interview.txt").write_text(
            "First line\nSecond line\nThird line\nFourth line\nFifth line\nSixth line\n"
        )
        self.app.key("T")
        self.assertEqual(self.app.screen().lines[0], "First line")
        self.app.key(cardputer_key(45))
        self.assertEqual(self.app.screen().lines[0], "Second line")
        self.app.key(cardputer_key(45), repeat=True)
        self.assertEqual(self.app.screen().lines[0], "Third line")
        self.app.key("DOWN")
        self.assertEqual(self.app.screen().lines[0], "Third line")
        self.app.key(cardputer_key(33))
        self.assertEqual(self.app.screen().lines[0], "Second line")
        self.app.key("UP")
        self.assertEqual(self.app.screen().lines[0], "First line")

    def test_f_and_x_remain_text_input_in_settings(self):
        self.app.key("C")
        for character in "http://fox.example":
            self.app.key(character)
            if character in "fx":
                self.app.key(character, repeat=True)
        self.app.key("ENTER")
        self.assertEqual(self.store.settings().url, "http://fox.example")

    def test_sync_shortcut_acknowledges_request_and_shows_active_progress(self):
        recording = self.store.recordings / "memo.wav"
        recording.touch()
        self.app.key("S")
        self.assertIn("Sync requested", self.app.screen().lines)

        self.app.worker.active_recording = recording
        self.app.worker.status = "Transcribing 1/1 (part 2)"
        self.app.key("S")
        self.assertIn("Retry queued", self.app.screen().lines)
        self.app.key("T")
        self.assertIn("Transcribing 1/1 (part 2)", self.app.screen().lines)
        self.assertNotIn("Transcript is waiting for sync", self.app.screen().lines)

    def test_storage_reports_counts_and_keeps_unbacked_recordings(self):
        pending = self.store.recordings / "queued.wav"
        audio = self.store.recordings / "unbacked.wav"
        transcript = audio.with_suffix(".txt")
        for file in (pending, audio, transcript):
            file.write_bytes(b"keep")

        self.assertIn("D Storage", " ".join(self.app.screen().footer))
        self.app.key(cardputer_key(32))
        screen = self.app.screen()
        self.assertEqual(screen.title, "Recordings & Storage")
        self.assertIn("1 waiting for transcription", screen.lines)
        self.assertIn("1 transcribed (0 backed up)", screen.lines)
        self.assertTrue(any(line.startswith("Free space: ") for line in screen.lines))
        self.assertIn("Removable: 0 pairs", screen.lines)
        self.assertNotIn("Enter Review", " ".join(screen.footer))

        self.app.key("ENTER")
        self.app.key("D")
        self.app.tick()
        for file in (pending, audio, transcript):
            self.assertEqual(file.read_bytes(), b"keep")
        self.app.key("ESC")
        self.assertEqual(self.app.screen().title, "TranscribeZero")

    def test_storage_cannot_be_opened_while_recording(self):
        with patch.object(self.app.recorder, "start"):
            self.app.key("ENTER")
        self.app.key("D")
        self.assertTrue(self.app.screen().label.startswith("RECORDING"))

    def _recording_pair(self, number):
        audio = self.store.recordings / f"2026-11-29_12000{number}Z-0123456789.wav"
        transcript = audio.with_suffix(".txt")
        audio.write_bytes(b"audio")
        transcript.write_bytes(b"transcript")
        return audio, transcript

    def _back_up(self, audio):
        recordings = self.store.recordings
        verified = archive.inventory(recordings)
        plan = archive.backup_plan(recordings)
        plan[audio.stem] = verified[audio.stem]
        archive.register_backups(recordings, plan)

    def test_storage_requires_distinct_confirmation_and_can_cancel(self):
        audio, transcript = self._recording_pair(1)
        self._back_up(audio)
        self.app.key("D")
        self.assertIn("1 transcribed (1 backed up)", self.app.screen().lines)
        self.assertIn("Removable: 1 pair (~15 B)", self.app.screen().lines)

        self.app.key("ENTER")
        self.assertIn("D Remove", " ".join(self.app.screen().footer))
        self.app.key("ENTER")
        self.app.tick()
        self.app.key("D", repeat=True)
        self.app.tick()
        self.app.key("ESC")
        self.app.key("D")
        self.app.tick()
        self.assertEqual(audio.read_bytes(), b"audio")
        self.assertEqual(transcript.read_bytes(), b"transcript")
        self.assertEqual(self.app.screen().title, "Recordings & Storage")

    def test_storage_removes_only_pairs_shown_at_confirmation(self):
        audio, transcript = self._recording_pair(1)
        other_audio, other_transcript = self._recording_pair(2)
        self._back_up(audio)
        self.app.key("D")
        self.app.screen()
        self.app.key("ENTER")
        self._back_up(other_audio)

        self.app.key("D")
        self.assertIn("Verifying", self.app.screen().label)
        self.app.tick()
        self.assertIn("Removed 1", self.app.screen().label)
        self.assertIn("1 transcribed (1 backed up)", self.app.screen().lines)
        self.assertFalse(audio.exists())
        self.assertFalse(transcript.exists())
        self.assertTrue(other_audio.exists())
        self.assertTrue(other_transcript.exists())

    def test_storage_preserves_pair_when_verified_audio_changes(self):
        audio, transcript = self._recording_pair(1)
        self._back_up(audio)
        self.app.key("D")
        self.app.screen()
        self.app.key("ENTER")
        audio.write_bytes(b"edits")

        self.app.key("D")
        self.app.tick()
        self.assertIn("Cleanup stopped", self.app.screen().label)
        self.assertEqual(audio.read_bytes(), b"edits")
        self.assertEqual(transcript.read_bytes(), b"transcript")

    def test_recordings_view_distinguishes_a_backed_up_recording(self):
        audio, _ = self._recording_pair(1)
        self.assertIn("Text ready", self.app.screen().lines[0])
        self._back_up(audio)
        self.assertIn("Backed up", self.app.screen().lines[0])

    def test_storage_honors_a_backup_receipt_withdrawn_after_preview(self):
        audio, transcript = self._recording_pair(1)
        self._back_up(audio)
        self.app.key("D")
        self.app.screen()
        self.app.key("ENTER")
        archive.register_backups(self.store.recordings, {})
        self.app.key("D")
        self.app.tick()
        self.assertIn("Cleanup stopped", self.app.screen().label)
        self.assertTrue(audio.exists())
        self.assertTrue(transcript.exists())

    def test_app_drops_previous_token_when_url_changes(self):
        self.store.save_settings(Settings("https://one.example", token="previous-token"))
        self.app.key("C")
        for _ in "https://one.example":
            self.app.key("BACKSPACE")
        for character in "https://two.example":
            self.app.key(character)
        self.app.key("ENTER")
        self.assertEqual(self.store.settings().url, "https://two.example")
        self.assertEqual(self.store.settings().token, "")

    def test_ssh_configuration_drops_previous_token_when_url_changes(self):
        self.store.save_settings(Settings("https://one.example", token="previous-token"))
        with patch("builtins.input", side_effect=["https://two.example", "", "", ""]), \
                patch("transcribezero.__main__.getpass", return_value=""):
            configure(self.store)
        self.assertEqual(self.store.settings().url, "https://two.example")
        self.assertEqual(self.store.settings().token, "")

    def test_framebuffer_pixel_order(self):
        from PIL import Image
        swatches = Image.new("RGB", (3, 1))
        swatches.putdata([(255, 0, 0), (0, 255, 0), (0, 0, 255)])
        self.assertEqual(rgb565(swatches, (11, 5, 0)), bytes.fromhex("00 f8 e0 07 1f 00"))
        self.assertEqual(rgb565(swatches, (0, 5, 11)), bytes.fromhex("1f 00 e0 07 00 f8"))

    def test_native_xrgb8888_framebuffer_preserves_stride_and_offsets(self):
        from PIL import Image
        stride = 324 * 4
        size = 172 * stride
        file = self.store.directory / "fake-fb"
        file.write_bytes(bytes(size))
        variable = struct.pack("@19I", 320, 170, 324, 172, 2, 1, 32, 0,
                               16, 8, 0, 8, 8, 0, 0, 8, 0, 24, 8)
        fixed = struct.pack("@16sLIIIIHHHI", b"fake", 0, size, 0, 0, 0, 0, 0, 0, stride)

        def register_info(_, command, buffer):
            value = variable if command == 0x4600 else fixed
            buffer[:len(value)] = value

        with patch("transcribezero.app.fcntl.ioctl", side_effect=register_info):
            framebuffer = Framebuffer(file)
        try:
            image = Image.new("RGB", (320, 170), "#123456")
            framebuffer.show(image)
        finally:
            framebuffer.close()
        data = file.read_bytes()
        start = stride + 8
        self.assertEqual(data[start - 4:start + 4], bytes.fromhex("00 00 00 00 56 34 12 ff"))
        self.assertEqual(data[start + stride:start + stride + 4], bytes.fromhex("56 34 12 ff"))
