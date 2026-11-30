"""Storage, PulseAudio capture, and queued Ollama uploads."""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import fcntl
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import signal
import ssl
import subprocess
import sys
import tempfile
import threading
from urllib.parse import urlsplit
from uuid import uuid4
import wave

from .archive import recover_prunes

RATE = 16000
SAMPLE_BYTES = 2
MAX_CAPTURE_SECONDS = 119 * 60
DEFAULT_MODEL = "lfm3-audio:latest"
TRANSCRIPT_LIMIT = 2 * 1024 * 1024


@dataclass(frozen=True)
class Settings:
    url: str = ""
    model: str = DEFAULT_MODEL
    token: str = ""
    automatic: bool = False
    source: str = ""

    def validate(self):
        if any(not isinstance(field, str) for field in (self.url, self.model, self.token, self.source)):
            raise ValueError("Settings must contain text")
        if type(self.automatic) is not bool:
            raise ValueError("Auto sync must be true or false")
        if not re.fullmatch(r"[A-Za-z0-9._:/-]{1,160}", self.model):
            raise ValueError("Enter a valid Ollama model name")
        if self.token and not re.fullmatch(r"[A-Za-z0-9._~+/=-]{1,2048}", self.token):
            raise ValueError("Enter a valid bearer token")
        if self.url:
            self.server()
        elif self.automatic or self.token:
            raise ValueError("Enter a server URL first")

    def server(self):
        if not self.url or any(ord(char) <= 32 or ord(char) >= 127 for char in self.url):
            raise ValueError("Enter an HTTP or HTTPS server URL")
        try:
            parts = urlsplit(self.url)
            parts.port
        except ValueError:
            raise ValueError("Enter a valid server URL") from None
        if (parts.scheme not in ("http", "https") or not parts.hostname
                or parts.username is not None or parts.query or parts.fragment
                or any(char in self.url for char in "\\?#")):
            raise ValueError("Use a server URL without credentials, query, or fragment")
        if self.token and parts.scheme != "https":
            raise ValueError("An access token requires HTTPS")
        return parts


def _atomic_write(path, write):
    descriptor, temporary = tempfile.mkstemp(prefix=".transcribezero-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w+b") as output:
            write(output)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)


class Store:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.recordings = self.directory / "recordings"
        self.recordings.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.config = self.directory / "settings.json"

    def lock(self):
        lock = (self.directory / ".lock").open("a")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            lock.close()
            raise RuntimeError("TranscribeZero is already open for this data folder") from None
        return lock

    def settings(self):
        try:
            data = json.loads(self.config.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return Settings()
        try:
            settings = Settings(**data)
            settings.validate()
        except (TypeError, ValueError):
            raise ValueError("The settings file contains invalid values") from None
        return settings

    def save_settings(self, settings):
        settings.validate()
        _atomic_write(self.config, lambda output: output.write(
            (json.dumps(asdict(settings), indent=2) + "\n").encode("utf-8")
        ))

    def capture_path(self):
        timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d_%H%M%SZ")
        return self.recordings / f"{timestamp}-{uuid4().hex[:10]}.pcm.part"

    def finish_capture(self, raw):
        recording = raw.with_name(raw.name.removesuffix(".pcm.part") + ".wav")
        if recording.exists():
            raw.unlink()
            return recording
        size = raw.stat().st_size
        size -= size % SAMPLE_BYTES
        if not size:
            raw.unlink()
            return None

        def write_wav(output):
            with raw.open("rb") as samples, wave.open(output, "wb") as wav:
                wav.setparams((1, SAMPLE_BYTES, RATE, size // SAMPLE_BYTES, "NONE", ""))
                remaining = size
                while remaining:
                    chunk = samples.read(min(remaining, 65536))
                    if not chunk:
                        raise OSError("Capture ended before all samples could be read")
                    wav.writeframesraw(chunk)
                    remaining -= len(chunk)

        _atomic_write(recording, write_wav)
        raw.unlink()
        return recording

    def recover(self):
        recover_prunes(self.recordings)
        for directory in (self.directory, self.recordings):
            for temporary in directory.glob(".transcribezero-????????.tmp"):
                temporary.unlink(missing_ok=True)
        for raw in sorted(self.recordings.glob("*.pcm.part")):
            self.finish_capture(raw)

    def audio(self):
        return sorted(self.recordings.glob("*.wav"))

    def pending(self):
        return [audio for audio in self.audio() if not audio.with_suffix(".txt").exists()]

    def save_transcript(self, recording, transcript):
        content = (transcript + "\n").encode("utf-8") if transcript else b""
        _atomic_write(recording.with_suffix(".txt"), lambda output: output.write(content))


class Recorder:
    def __init__(self, store, executable="parec"):
        self.store = store
        self.executable = executable
        self.process = None
        self.raw = None

    def start(self, source=""):
        if self.process is not None:
            raise RuntimeError("Recording is already in progress")
        program = shutil.which(self.executable)
        if program is None:
            raise RuntimeError("Microphone tool parec is missing")
        command = [program, "--raw", "--format=s16le", "--rate=16000", "--channels=1"]
        if source:
            command.append("--device=" + source)
        raw = self.store.capture_path()
        with open(raw, "xb", opener=_private_open) as output:
            self.process = subprocess.Popen(
                [sys.executable, str(Path(__file__).with_name("capture_process.py")), str(os.getpid()), *command],
                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.DEVNULL,
            )
        self.raw = raw
        return raw

    def ended(self):
        return self.process is not None and self.process.poll() is not None

    def stop(self):
        if self.process is None:
            return None
        process, raw = self.process, self.raw
        try:
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
                try:
                    process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        finally:
            self.process, self.raw = None, None
        return self.store.finish_capture(raw)


def _private_open(path, flags):
    return os.open(path, flags, 0o600)


class TranscriptionError(Exception):
    pass


class RecordingTooLarge(TranscriptionError):
    pass


def _stream_transcript(response, progress):
    remaining = 4 * TRANSCRIPT_LIMIT
    parts = 0
    fields = []
    while line := response.readline(TRANSCRIPT_LIMIT + 1):
        remaining -= len(line)
        if remaining < 0 or len(line) > TRANSCRIPT_LIMIT:
            raise TranscriptionError("Server transcript is too large")
        line = line.rstrip(b"\r\n")
        if line.startswith(b"data:"):
            fields.append(line[5:])
        if line or not fields:
            continue
        try:
            event = json.loads(b"\n".join(fields))
        except ValueError:
            raise TranscriptionError("Invalid transcript stream") from None
        fields.clear()
        if not isinstance(event, dict) or "error" in event or event.get("type") == "error":
            raise TranscriptionError("Server interrupted transcription")
        if event.get("type") == "transcript.text.done" and isinstance(event.get("text"), str):
            return event["text"].strip()
        if event.get("type") == "transcript.text.delta" and progress is not None:
            parts += 1
            progress(parts)
    raise TranscriptionError("Stream ended before transcript was ready")


def transcribe(settings, recording, progress=None):
    settings.validate()
    server = settings.server()
    boundary = "transcribezero-" + uuid4().hex
    start = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="model"\r\n\r\n{settings.model}\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="stream"\r\n\r\ntrue\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="recording.wav"\r\n'
        'Content-Type: audio/wav\r\n\r\n'
    ).encode("ascii")
    end = f"\r\n--{boundary}--\r\n".encode("ascii")
    secure = server.scheme == "https"
    connection_type = http.client.HTTPSConnection if secure else http.client.HTTPConnection
    connection = connection_type(server.hostname, server.port, timeout=5)
    try:
        with recording.open("rb") as audio:
            size = os.fstat(audio.fileno()).st_size
            connection.connect()
            connection.sock.settimeout(30)
            headers = {
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Content-Length": str(len(start) + size + len(end)),
                "Accept": "text/event-stream, application/json",
            }
            if settings.token:
                headers["Authorization"] = "Bearer " + settings.token

            def body():
                yield start
                yield from iter(lambda: audio.read(65536), b"")
                yield end

            base = server.path.rstrip("/")
            if base.endswith("/v1"):
                base = base[:-3]
            connection.request("POST", base + "/v1/audio/transcriptions", body(), headers)
            # Allow time for Ollama to schedule the model between audio chunks.
            seconds = size / (RATE * SAMPLE_BYTES)
            connection.sock.settimeout(max(300, 60 + 2 * min(seconds, MAX_CAPTURE_SECONDS)))
            response = connection.getresponse()
            if response.status == 413:
                raise RecordingTooLarge("Recording exceeds server limit (413)")
            if response.status != 200:
                messages = {
                    401: "Server rejected access token",
                    403: "Server denied access",
                    404: "Check server route and model name",
                }
                message = messages.get(response.status, "Server returned an error")
                raise TranscriptionError(f"{message} ({response.status})")
            media_type = response.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
            if media_type == "text/event-stream":
                return _stream_transcript(response, progress)
            data = response.read(TRANSCRIPT_LIMIT + 1)
    except TimeoutError:
        raise TranscriptionError("Server took too long to respond") from None
    except (OSError, http.client.HTTPException) as error:
        if isinstance(error, ssl.SSLCertVerificationError):
            raise TranscriptionError("Server certificate could not be verified") from None
        raise TranscriptionError("Waiting for server") from None
    finally:
        connection.close()

    if len(data) > TRANSCRIPT_LIMIT:
        raise TranscriptionError("Server transcript is too large")
    try:
        transcript = json.loads(data)["text"]
        if not isinstance(transcript, str):
            raise TypeError
    except (ValueError, TypeError, KeyError):
        raise TranscriptionError("Server did not return a transcript") from None
    return transcript.strip()


class SyncWorker:
    def __init__(self, store, retry_seconds=30):
        self.store = store
        self.retry_seconds = retry_seconds
        self.status = "Ready"
        self.condition = threading.Condition()
        self.manual = False
        self.active_recording = None
        self.changed = True
        self.closed = threading.Event()
        self.rejected = set()
        self.last_settings = None
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()

    def request(self):
        with self.condition:
            self.manual = True
            self.condition.notify()
            return self.active_recording is not None

    def notify(self):
        with self.condition:
            self.changed = True
            self.condition.notify()

    def close(self):
        self.closed.set()
        self.notify()

    def sync_once(self, settings=None):
        try:
            settings = self.store.settings() if settings is None else settings
            if not settings.url:
                self.status = "Set your Ollama server"
                return
            if settings != self.last_settings:
                self.rejected.clear()
                self.last_settings = settings
            pending = self.store.pending()
            self.rejected.intersection_update(pending)
            eligible = [recording for recording in pending if recording not in self.rejected]
            for index, recording in enumerate(eligible, 1):
                if self.closed.is_set():
                    return
                if self.store.settings() != settings:
                    self.status = "Server settings changed"
                    return
                label = f"Transcribing {index}/{len(eligible)}"

                def report_progress(part):
                    self.status = f"{label} (part {part})"

                with self.condition:
                    self.active_recording = recording
                    self.status = label
                try:
                    transcript = transcribe(settings, recording, report_progress)
                    if self.closed.is_set():
                        return
                    self.store.save_transcript(recording, transcript)
                except RecordingTooLarge:
                    self.rejected.add(recording)
                finally:
                    with self.condition:
                        self.active_recording = None
            self.status = (f"{len(self.rejected)} over server size limit" if self.rejected
                           else "All recordings synced")
        except (TranscriptionError, ValueError) as error:
            self.status = str(error)
        except OSError:
            self.status = "Could not save transcript"

    def _run(self):
        while not self.closed.is_set():
            with self.condition:
                manual, changed = self.manual, self.changed
                self.manual = self.changed = False
            try:
                settings = self.store.settings()
                if manual:
                    self.rejected.clear()
                if manual or settings.automatic:
                    self.sync_once(settings)
                elif changed:
                    self.status = "Saved locally" if not settings.url else "Sync on demand"
            except (OSError, ValueError):
                self.status = "Could not read server settings"
            with self.condition:
                self.condition.wait_for(
                    lambda: self.manual or self.changed or self.closed.is_set(), self.retry_seconds
                )
