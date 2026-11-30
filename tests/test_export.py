import hashlib
import fcntl
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from transcribezero import archive

ROOT = Path(__file__).resolve().parents[1]
COMMAND = ROOT / "scripts" / "transcribezero-export"
COMPLETE = "2026-10-01_123456Z-e64ad05d9a"
PENDING = "2026-10-01_123457Z-e64ad05d9b"
OTHER = "2026-10-01_123458Z-e64ad05d9c"


def digest(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


class ExportTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.remote = self.home / "remote data"
        self.recordings = self.remote / "recordings"
        self.recordings.mkdir(parents=True)
        self.local = self.home / "local archive"
        self.env = dict(os.environ, HOME=str(self.home), XDG_CONFIG_HOME=str(self.home / "config"),
                        PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1")
        tools = self.home / "bin"
        tools.mkdir()
        self.env["PATH"] = str(tools) + os.pathsep + os.environ["PATH"]
        (tools / "ssh").write_text(
            "#!/usr/bin/python3\nimport os, shlex, sys\n"
            "args = shlex.split(sys.argv[-1])\n"
            "os.execv(sys.executable, [sys.executable, '-m', 'transcribezero', *args[1:]])\n"
        )
        self.env["FIXTURE_RSYNC"] = shutil.which("rsync") or ""
        if not self.env["FIXTURE_RSYNC"]:
            self.skipTest("rsync required")
        (tools / "rsync").write_text(
            "#!/usr/bin/python3\nimport os, sys\n"
            "args = sys.argv[1:]\n"
            "args[-2] = args[-2].split(':', 1)[1]\n"
            "real = os.environ['FIXTURE_RSYNC']\n"
            "os.execv(real, [real, *args])\n"
        )
        for script in tools.iterdir():
            script.chmod(0o700)
        self.pair(COMPLETE)
        (self.recordings / (PENDING + ".wav")).write_bytes(b"still queued")
        (self.recordings / "settings.json").write_text("private")
        (self.recordings / "unfinished.pcm.part").write_bytes(b"capturing")

    def pair(self, stem):
        (self.recordings / (stem + ".wav")).write_bytes(b"synthetic audio")
        (self.recordings / (stem + ".txt")).write_text("A disposable transcript")

    def export(self, *args, input=None):
        return subprocess.run([sys.executable, COMMAND, *args], cwd=self.home, env=self.env, input=input,
                              text=True, capture_output=True)

    def device(self, *args, input=None):
        return subprocess.run([sys.executable, "-m", "transcribezero", "--data-dir", self.remote, *args],
                              cwd=self.home, env=self.env, input=input, text=True, capture_output=True)

    def prepare(self):
        configured = self.export("configure", "user@cardputer", str(self.local),
                                 "--remote-data-dir", str(self.remote))
        self.assertEqual(configured.returncode, 0, configured.stderr)
        copied = self.export("export")
        self.assertEqual(copied.returncode, 0, copied.stderr)

    def test_export_uses_saved_destination_from_a_different_directory(self):
        self.recordings.chmod(0o700)
        self.local.mkdir()
        self.local.chmod(0o755)
        self.prepare()
        config = self.home / "config/transcribezero/export.json"
        self.assertEqual(json.loads(config.read_text())["destination"], str(self.local))
        self.assertEqual(config.stat().st_mode & 0o777, 0o600)
        self.assertEqual({p.name for p in self.local.iterdir()}, {
            COMPLETE + ".wav", COMPLETE + ".txt", PENDING + ".wav",
        })
        self.assertEqual(self.local.stat().st_mode & 0o777, 0o755)
        self.assertTrue(all(path.stat().st_mode & 0o777 == 0o600 for path in self.local.iterdir()))
        copy = self.local / (COMPLETE + ".txt")
        copy.write_text("Local edit")
        recopy = self.export("export")
        self.assertEqual(recopy.returncode, 0, recopy.stderr)
        self.assertEqual(copy.read_text(), "Local edit")
        self.assertTrue((self.recordings / (COMPLETE + ".wav")).exists())

    def test_cleanup_is_preview_only_and_needs_confirmation(self):
        self.prepare()
        preview = self.export("cleanup")
        self.assertEqual(preview.returncode, 0, preview.stderr)
        self.assertIn(COMPLETE + ".wav", preview.stdout)
        self.assertNotIn(PENDING, preview.stdout)
        declined = self.export("cleanup", "--apply", input="no\n")
        self.assertEqual(declined.returncode, 0, declined.stderr)
        self.assertTrue((self.recordings / (COMPLETE + ".wav")).exists())

    def test_cleanup_leaves_changed_backups_and_queued_audio(self):
        self.pair(OTHER)
        self.prepare()
        (self.local / (OTHER + ".txt")).write_text("I edited this transcript")
        cleaned = self.export("cleanup", "--apply", input="DELETE\n")
        self.assertEqual(cleaned.returncode, 0, cleaned.stderr)
        self.assertFalse((self.recordings / (COMPLETE + ".wav")).exists())
        self.assertFalse((self.recordings / (COMPLETE + ".txt")).exists())
        self.assertTrue((self.local / (COMPLETE + ".wav")).exists())
        self.assertTrue((self.local / (COMPLETE + ".txt")).exists())
        self.assertTrue((self.recordings / (PENDING + ".wav")).exists())
        self.assertTrue((self.recordings / (OTHER + ".wav")).exists())
        self.assertTrue((self.recordings / (OTHER + ".txt")).exists())

    def test_sftp_export_skips_local_edits_and_only_publishes_completed_downloads(self):
        tool = runpy.run_path(str(COMMAND))
        copy = tool["copy_sftp"]
        config = {"host": "user@cardputer"}
        self.local.mkdir()
        (self.local / (COMPLETE + ".txt")).write_text("Local edit")
        listing = f"{COMPLETE}.wav\0{COMPLETE}.txt\0{PENDING}.wav\0unfinished.pcm.part\0"

        def download(command, input, cwd, **_options):
            self.assertIn('get "/remote data/recordings/' + PENDING + '.wav"', input)
            self.assertNotIn(".txt", input)
            self.assertNotIn(".pcm.part", input)
            for stem in (COMPLETE, PENDING):
                shutil.copyfile(self.recordings / (stem + ".wav"), cwd / (stem + ".wav"))

        with patch.dict(copy.__globals__, {"ssh_device": lambda *_: listing}):
            with patch.object(subprocess, "run", side_effect=download):
                copy(config, "/remote data/recordings", self.local)
        self.assertEqual((self.local / (COMPLETE + ".txt")).read_text(), "Local edit")
        self.assertEqual((self.local / (PENDING + ".wav")).read_bytes(), b"still queued")

    def test_sftp_interruption_leaves_no_partial_recording(self):
        tool = runpy.run_path(str(COMMAND))
        copy = tool["copy_sftp"]
        self.local.mkdir()

        def interrupted(command, input, cwd, **_options):
            (cwd / (COMPLETE + ".wav")).write_bytes(b"partial download")
            raise subprocess.CalledProcessError(1, command)

        with patch.dict(copy.__globals__, {"ssh_device": lambda *_: COMPLETE + ".wav\0"}):
            with patch.object(subprocess, "run", side_effect=interrupted):
                with self.assertRaises(subprocess.CalledProcessError):
                    copy({"host": "user@cardputer"}, "/recordings", self.local)
        self.assertEqual(list(self.local.iterdir()), [])

    def test_device_rejects_changed_pair_before_deleting_any_files(self):
        self.pair(OTHER)
        plan = {stem: {ext: digest(self.recordings / f"{stem}.{ext}") for ext in ("wav", "txt")}
                for stem in (COMPLETE, OTHER)}
        (self.recordings / (OTHER + ".txt")).write_text("Changed on the device")
        result = self.device("--prune-exported", input=json.dumps(plan))
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((self.recordings / (COMPLETE + ".wav")).exists())
        self.assertTrue((self.recordings / (OTHER + ".wav")).exists())

    def test_device_rejects_paths_outside_its_recordings(self):
        plan = {"../settings": {"wav": "0" * 64, "txt": "0" * 64}}
        answer = self.device("--prune-exported", input=json.dumps(plan))
        self.assertNotEqual(answer.returncode, 0)
        self.assertTrue((self.recordings / "settings.json").exists())
        self.assertTrue((self.recordings / (COMPLETE + ".wav")).exists())

    def test_interrupted_cleanup_restores_uncommitted_pair(self):
        holding = self.recordings / f".cleanup-{COMPLETE}"
        holding.mkdir()
        audio = self.recordings / (COMPLETE + ".wav")
        audio.rename(holding / "recording.wav")
        result = self.device("--sync")
        self.assertIn("Set your Ollama server", result.stdout)
        self.assertTrue(audio.exists())
        self.assertFalse(holding.exists())

    def test_explicit_retry_finishes_cleanup_already_committed(self):
        self.prepare()
        holding = self.recordings / f".deleted-{COMPLETE}"
        holding.mkdir()
        for suffix, name in (("wav", "recording.wav"), ("txt", "transcript.txt")):
            (self.recordings / f"{COMPLETE}.{suffix}").rename(holding / name)
        self.assertEqual(self.export("cleanup").returncode, 0)
        self.assertTrue(holding.exists())
        result = self.export("cleanup", "--apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(holding.exists())
        self.assertTrue((self.local / (COMPLETE + ".wav")).exists())

    def test_export_registers_verified_receipts_while_device_app_is_open(self):
        configured = self.export("configure", "user@cardputer", str(self.local),
                                 "--remote-data-dir", str(self.remote))
        self.assertEqual(configured.returncode, 0, configured.stderr)
        with (self.remote / ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = self.export("export", "--record-backup")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("1 pair", result.stdout)
        self.assertEqual(archive.backup_plan(self.recordings), {
            COMPLETE: {ext: digest(self.local / f"{COMPLETE}.{ext}") for ext in ("wav", "txt")},
        })
        self.assertTrue((self.recordings / (COMPLETE + ".wav")).exists())
        self.assertTrue((self.recordings / (PENDING + ".wav")).exists())

    def test_registration_skips_locally_edited_transcript(self):
        self.prepare()
        (self.local / (COMPLETE + ".txt")).write_text("Edited on the desktop")
        result = self.export("export", "--record-backup")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(archive.backup_plan(self.recordings), {})

    def test_device_ignores_receipt_if_the_recording_pair_has_changed(self):
        plan = {COMPLETE: {ext: digest(self.recordings / f"{COMPLETE}.{ext}") for ext in ("wav", "txt")}}
        result = self.device("--register-backups", input=json.dumps(plan))
        self.assertEqual(result.returncode, 0, result.stderr)
        (self.recordings / (COMPLETE + ".txt")).write_text("A different transcript on the Zero")
        self.assertEqual(archive.backup_plan(self.recordings), {})

    def test_export_retires_a_receipt_when_a_workstation_copy_no_longer_matches(self):
        self.prepare()
        first = self.export("export", "--record-backup")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn(COMPLETE, archive.backup_plan(self.recordings))
        (self.local / (COMPLETE + ".txt")).write_text("Changed after backup")
        second = self.export("export", "--record-backup")
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(archive.backup_plan(self.recordings), {})
