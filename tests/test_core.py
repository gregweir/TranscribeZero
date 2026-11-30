import json
from pathlib import Path
import stat
import struct
from tempfile import TemporaryDirectory
import threading
import unittest
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from transcribezero.core import Recorder, Settings, Store, SyncWorker, TranscriptionError, transcribe


class Endpoint(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.requests.append((self.path, dict(self.headers), body))
        status = self.server.status
        if self.server.on_request:
            status = self.server.on_request(body)
        self.send_response(status)
        if self.server.events is not None:
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.end_headers()
        if self.server.events is None:
            self.wfile.write(json.dumps(self.server.reply).encode())
        else:
            for event in self.server.events():
                self.wfile.write(b"data: " + json.dumps(event).encode() + b"\n\n")
                self.wfile.flush()

    def log_message(self, *args):
        pass


class CoreTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.store = Store(self.directory)

    def make_recording(self, name="memo"):
        raw = self.store.recordings / (name + ".pcm.part")
        raw.write_bytes(struct.pack("<hhh", -1000, 0, 1000))
        return self.store.finish_capture(raw)

    def server(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Endpoint)
        server.status = 200
        server.on_request = None
        server.reply = {"text": "Bring the blue notebook."}
        server.events = None
        server.requests = []
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server, f"http://127.0.0.1:{server.server_port}"

    def test_settings_round_trip_and_default_opt_in(self):
        self.assertFalse(self.store.settings().automatic)
        settings = Settings("https://notes.example/ollama/", "lfm3-audio:latest", "my-token", True)
        self.store.save_settings(settings)
        self.assertEqual(self.store.settings(), settings)
        self.assertEqual(stat.S_IMODE(self.store.config.stat().st_mode), 0o600)

    def test_token_requires_https(self):
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            Settings("http://notes.example", "lfm3-audio", "my-token").validate()

    def test_recovery_saves_playable_wav_and_ignores_incomplete_sample(self):
        raw = self.store.recordings / "recovered.pcm.part"
        raw.write_bytes(struct.pack("<hh", 120, -500) + b"X")
        self.store.recover()
        recording, = self.store.pending()
        with wave.open(str(recording), "rb") as wav:
            self.assertEqual((wav.getframerate(), wav.getnchannels(), wav.getsampwidth()), (16000, 1, 2))
            self.assertEqual(wav.readframes(10), struct.pack("<hh", 120, -500))
        self.assertFalse(raw.exists())

    def test_capture_stream_becomes_wav_only_after_stop(self):
        fixture = self.directory / "parec-fixture"
        fixture.write_text("#!/usr/bin/python3\nimport os, time\nos.write(1, b'\\x01\\x00' * 320)\ntime.sleep(30)\n")
        fixture.chmod(0o755)
        recorder = Recorder(self.store, executable=str(fixture))
        raw = recorder.start()
        self.addCleanup(recorder.stop)
        for _ in range(50):
            if raw.stat().st_size:
                break
            threading.Event().wait(.01)
        self.assertEqual(self.store.pending(), [])
        recording = recorder.stop()
        self.assertIsNotNone(recording)
        self.assertEqual(self.store.pending(), [recording])
        with wave.open(str(recording), "rb") as wav:
            self.assertEqual(wav.getnframes(), 320)

    def test_upload_delivers_wav_and_model_to_configured_path(self):
        server, url = self.server()
        recording = self.make_recording()
        result = transcribe(Settings(url + "/gateway", "lfm3-audio:latest"), recording)
        self.assertEqual(result, "Bring the blue notebook.")
        path, headers, body = server.requests[0]
        self.assertEqual(path, "/gateway/v1/audio/transcriptions")
        self.assertIn(b'name="model"\r\n\r\nlfm3-audio:latest', body)
        self.assertIn(b'name="stream"\r\n\r\ntrue', body)
        self.assertIn(recording.read_bytes(), body)

    def test_stream_reports_progress_and_saves_only_the_final_transcript(self):
        server, url = self.server()
        self.store.save_settings(Settings(url))
        recording = self.make_recording()
        finish = threading.Event()

        def events():
            yield {"type": "transcript.text.delta", "delta": "Bring the blue"}
            if finish.wait(2):
                yield {"type": "transcript.text.done", "text": "Bring the blue notebook."}

        server.events = events
        worker = SyncWorker(self.store)
        self.addCleanup(worker.close)
        self.addCleanup(finish.set)
        worker.start()
        self.assertFalse(worker.request())
        self.wait_for(lambda: "part 1" in worker.status)
        self.assertFalse(recording.with_suffix(".txt").exists())
        self.assertTrue(worker.request())
        self.assertEqual(len(server.requests), 1)
        finish.set()
        self.wait_for(lambda: recording.with_suffix(".txt").exists())
        self.assertEqual(recording.with_suffix(".txt").read_text(), "Bring the blue notebook.\n")

    def test_incomplete_stream_leaves_audio_pending(self):
        server, url = self.server()
        server.events = lambda: iter([{"type": "transcript.text.delta", "delta": "Partial"}])
        self.store.save_settings(Settings(url))
        recording = self.make_recording()
        worker = SyncWorker(self.store)
        worker.sync_once()
        self.assertEqual(self.store.pending(), [recording])
        self.assertIn("ended before", worker.status)

    def test_redirect_is_never_followed(self):
        server, url = self.server()
        server.status = 307
        with self.assertRaisesRegex(TranscriptionError, "307"):
            transcribe(Settings(url), self.make_recording())
        self.assertEqual(len(server.requests), 1)

    def test_auto_retries_after_failure_and_skips_completed(self):
        server, url = self.server()
        server.status = 503
        self.store.save_settings(Settings(url, automatic=True))
        recording = self.make_recording()
        worker = SyncWorker(self.store, retry_seconds=.05)
        self.addCleanup(worker.close)
        worker.start()
        with self.assertRaises(TimeoutError):
            self.wait_for(lambda: recording.with_suffix(".txt").exists(), timeout=.10)
        self.assertTrue(recording.exists())
        server.status = 200
        self.wait_for(lambda: recording.with_suffix(".txt").exists())
        self.assertEqual(recording.with_suffix(".txt").read_text(), "Bring the blue notebook.\n")
        self.assertEqual(self.store.pending(), [])
        count = len(server.requests)
        worker.request()
        self.wait_for(lambda: worker.status == "All recordings synced")
        self.assertEqual(count, len(server.requests))

    def test_manual_request_processes_queue_when_automatic_is_off(self):
        server, url = self.server()
        self.store.save_settings(Settings(url))
        recording = self.make_recording()
        worker = SyncWorker(self.store, retry_seconds=.05)
        self.addCleanup(worker.close)
        worker.start()
        with self.assertRaises(TimeoutError):
            self.wait_for(lambda: bool(server.requests), timeout=.10)
        worker.request()
        self.wait_for(lambda: recording.with_suffix(".txt").exists())
        self.assertEqual(len(server.requests), 1)

    def test_malformed_response_leaves_audio_pending(self):
        server, url = self.server()
        server.reply = {"error": "not a transcript"}
        self.store.save_settings(Settings(url))
        recording = self.make_recording()
        worker = SyncWorker(self.store)
        self.addCleanup(worker.close)
        worker.sync_once()
        self.assertEqual(self.store.pending(), [recording])
        self.assertIn("transcript", worker.status.lower())

    def test_blank_transcript_completes_without_continuous_retries(self):
        server, url = self.server()
        server.reply = {"text": ""}
        self.store.save_settings(Settings(url))
        recording = self.make_recording()
        worker = SyncWorker(self.store)
        worker.sync_once()
        worker.sync_once()
        self.assertEqual(recording.with_suffix(".txt").read_text(), "")
        self.assertEqual(len(server.requests), 1)


    def test_server_size_rejection_does_not_block_other_recordings(self):
        server, url = self.server()
        self.store.save_settings(Settings(url))
        large = self.make_recording("01-large")
        small = self.make_recording("02-small")
        server.on_request = lambda _: 413 if len(server.requests) == 1 else 200
        worker = SyncWorker(self.store)
        worker.sync_once()
        self.assertTrue(small.with_suffix(".txt").exists())
        self.assertEqual(self.store.pending(), [large])
        self.assertIn("over server size limit", worker.status)
        worker.sync_once()
        self.assertEqual(len(server.requests), 2)

    def test_settings_change_stops_batch_before_next_upload(self):
        old_server, old_url = self.server()
        new_server, new_url = self.server()
        self.store.save_settings(Settings(old_url))
        first = self.make_recording("01-first")
        second = self.make_recording("02-second")

        def change_server(_):
            self.store.save_settings(Settings(new_url))
            return 200

        old_server.on_request = change_server
        worker = SyncWorker(self.store)
        worker.sync_once()
        self.assertTrue(first.with_suffix(".txt").exists())
        self.assertFalse(second.with_suffix(".txt").exists())
        self.assertEqual(len(old_server.requests), 1)
        worker.sync_once()
        self.assertTrue(second.with_suffix(".txt").exists())
        self.assertEqual(len(new_server.requests), 1)


    def test_recovery_discards_only_abandoned_app_output_temp_files(self):
        raw = self.store.recordings / "memo.pcm.part"
        raw.write_bytes(b"\x01\x00")
        abandoned = self.store.recordings / ".transcribezero-abc12345.tmp"
        abandoned.write_bytes(b"half a WAV")
        unrelated = self.store.recordings / "keep.tmp"
        unrelated.write_bytes(b"other file")
        self.store.recover()
        self.assertFalse(abandoned.exists())
        self.assertTrue(unrelated.exists())
        self.assertTrue(raw.with_name("memo.wav").exists())

    @staticmethod
    def wait_for(predicate, timeout=2):
        from time import monotonic, sleep
        deadline = monotonic() + timeout
        while monotonic() < deadline:
            if predicate():
                return
            sleep(.01)
        raise TimeoutError("Condition did not become true")
