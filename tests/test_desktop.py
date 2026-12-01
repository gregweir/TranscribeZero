from http.client import HTTPConnection
from io import BytesIO
import json
import os
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
COMMAND = SCRIPTS / "transcribezero-desktop"


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(COMMAND.is_file(), "the desktop entry point is missing")
        self.desktop = runpy.run_path(str(COMMAND))
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.home = Path(work.name)
        environment = patch.dict(os.environ, {
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.home / "config"),
            "XDG_DATA_HOME": str(self.home / "data"),
        })
        environment.start()
        self.addCleanup(environment.stop)
        self.tools = self.desktop["Workstation"]()

    def test_settings_are_shared_with_the_existing_export_command(self):
        config = self.tools.config_path
        destination = self.home / "recordings folder"
        self.assertEqual(self.tools.load_settings()["destination"],
                         str(self.home / "Documents" / "TranscribeZero"))
        self.tools.save_settings({"host": "user@zero", "destination": str(destination),
                                  "remote_data_dir": "/home/user/custom folder"})
        self.assertEqual(config, self.home / "config/transcribezero/export.json")
        self.assertEqual(config.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.tools.load_settings(), json.loads(config.read_text()))
        self.assertEqual(self.tools.load_settings()["remote_data_dir"], "/home/user/custom folder")
        self.assertFalse(destination.exists())

    def test_export_invokes_verified_backup_without_an_interactive_ssh_prompt(self):
        with patch.object(self.tools, "run_command", return_value="1 pair registered") as launch:
            self.assertEqual(self.tools.export(), "1 pair registered")
        command = launch.call_args.args[0]
        self.assertEqual(command, [sys.executable, SCRIPTS / "transcribezero-export", "--config",
                                   self.tools.config_path, "export", "--record-backup"])
        self.assertEqual(launch.call_args.kwargs["env"]["TRANSCRIBEZERO_SSH_BATCH"], "1")

    def test_command_error_surfaces_child_diagnostics(self):
        with self.assertRaisesRegex(ValueError, "Permission denied"):
            self.tools.run_command([sys.executable, "-c",
                                    "import sys; print('Permission denied', file=sys.stderr); sys.exit(1)"])

    def test_speaker_setup_uses_a_private_xdg_environment_and_reports_progress(self):
        progress = []
        venv = self.home / "data/transcribezero/speaker-env"
        with patch.object(self.tools, "run_command", return_value="ready") as launch:
            self.assertEqual(self.tools.setup_speakers(progress.append), "ready")
        launched = [call.args[0] for call in launch.call_args_list]
        self.assertEqual(launched[0], [sys.executable, "-m", "venv", venv])
        self.assertEqual(launched[1][:3], [venv / "bin/python", "-m", "pip"])
        self.assertEqual(launched[2], [venv / "bin/python", SCRIPTS / "transcribezero-speakers", "setup"])
        self.assertEqual(len(progress), 3)

    def test_recordings_show_both_versions_and_preserve_originals_when_naming(self):
        destination = self.home / "recordings folder"
        destination.mkdir()
        meeting = destination / "second.WAV"
        meeting.write_bytes(b"synthetic audio")
        first = destination / "first.wav"
        first.touch()
        (destination / "orphan.txt").touch()
        (destination / "nested.wav").mkdir()
        self.assertEqual(self.tools.recordings(destination), [meeting, first])

        original = meeting.with_suffix(".txt")
        original.write_text("Original transcript", encoding="utf-8")
        annotation = {"names": {"2": "Already named"}, "turns": [
            {"start": 0, "end": 2, "speaker": 1, "text": "My name is Priya."},
            {"start": 2, "end": 4, "speaker": 2, "text": "My name is Jordan."},
            {"start": 5, "end": 6, "speaker": None, "text": "Overlap."},
        ]}
        self.tools.speakers["save_annotation"](meeting, annotation)
        self.assertEqual(self.tools.original_transcript(meeting), "Original transcript")
        labelled, names, suggestions = self.tools.speaker_transcript(meeting)
        self.assertIn("Speaker 1: My name is Priya.", labelled)
        self.assertEqual(names, {1: "", 2: "Already named"})
        self.assertEqual(suggestions, {1: "Priya"})
        self.assertEqual(json.loads(meeting.with_suffix(".speakers.json").read_text()), annotation)

        self.tools.rename(meeting, 1, "  -The edited guest  ")
        labelled, names, suggestions = self.tools.speaker_transcript(meeting)
        self.assertIn("-The edited guest: My name is Priya.", labelled)
        self.assertEqual(names[1], "-The edited guest")
        self.assertNotIn(1, suggestions)
        self.assertEqual(original.read_text(), "Original transcript")
        self.assertEqual(meeting.read_bytes(), b"synthetic audio")

    def test_existing_labelled_text_only_is_readable(self):
        meeting = self.home / "legacy.wav"
        labelled = meeting.with_suffix(".speakers.txt")
        labelled.write_text("Earlier labelled transcript", encoding="utf-8")
        self.assertTrue(self.tools.has_labels(meeting))
        self.assertEqual(self.tools.speaker_transcript(meeting), ("Earlier labelled transcript", {}, {}))

    def test_relabelling_passes_the_requested_count(self):
        with patch.object(self.tools, "run_command", return_value="ready") as launch:
            recording = self.home / "two voices.wav"
            self.assertEqual(self.tools.label(recording, "2", replace=True), "ready")
        self.assertEqual(launch.call_args.args[0][2:], ["label", recording, "--speaker-count", "2", "--replace"])

    def test_nemotron_label_passes_the_selected_detector(self):
        recording = self.home / "voices.wav"
        with patch.object(self.tools, "run_command", return_value="ready") as launch:
            self.tools.label(recording, "", replace=True, detector="nemotron")
        self.assertEqual(launch.call_args.args[0][2:], ["label", recording, "--replace", "--detector", "nemotron"])


    def test_translation_directions_save_separately_and_keep_recording_intact(self):
        languages = self.desktop["TRANSLATION_LANGUAGES"]
        self.assertEqual(set(languages), {
            "en-CA", "fr-CA", "fr", "ar", "yue-Hant-HK", "it", "ja", "ko", "zh-Hans",
            "pa-Guru", "pa-Arab", "ru", "es", "tl", "vi",
        })
        recording = self.home / "interview.wav"
        recording.write_bytes(b"audio fixture")
        original = recording.with_suffix(".txt")
        original.write_text("Bonjour.", encoding="utf-8")
        previous = recording.with_suffix(".translation.fr-CA.es.txt")
        previous.write_text("Hola.\n", encoding="utf-8")

        with patch.object(self.tools, "translate_chunk", return_value="Hello.") as translate:
            output = self.tools.translate(recording, "fr-CA", "en-CA", lambda _status: None)

        translate.assert_called_once_with("Bonjour.", "fr-CA", "en-CA")
        self.assertEqual(output.name, "interview.translation.fr-CA.en-CA.txt")
        self.assertEqual(output.read_text(encoding="utf-8"), "Hello.\n")
        self.assertEqual(previous.read_text(encoding="utf-8"), "Hola.\n")
        self.assertEqual(original.read_text(encoding="utf-8"), "Bonjour.")
        self.assertEqual(recording.read_bytes(), b"audio fixture")

    def test_translation_failure_keeps_previous_output(self):
        recording = self.home / "interview.wav"
        recording.with_suffix(".txt").write_text("First paragraph.\n\nSecond paragraph.", encoding="utf-8")
        previous = recording.with_suffix(".translation.en-CA.fr-CA.txt")
        previous.write_text("Earlier translation.\n", encoding="utf-8")
        progress = []
        with patch.object(self.tools, "translate_chunk", side_effect=["Premier.", ValueError("Server stopped")]):
            with self.assertRaisesRegex(ValueError, "Server stopped"):
                self.tools.translate(recording, "en-CA", "fr-CA", progress.append)
        self.assertEqual(len(progress), 2)
        self.assertEqual(previous.read_text(encoding="utf-8"), "Earlier translation.\n")

    def test_punjabi_uses_alternate_model_and_rejects_the_wrong_script(self):
        payload = BytesIO(json.dumps({"message": {"content": "यह बैठक कल है।"},
                                     "done_reason": "stop"}).encode())
        payload.status = 200
        with patch.object(HTTPConnection, "getresponse", return_value=payload):
            with patch.object(HTTPConnection, "request") as request:
                with self.assertRaisesRegex(ValueError, "Gurmukhi"):
                    self.tools.translate_chunk("The meeting is tomorrow.", "en-CA", "pa-Guru")
        verb, path, body, _headers = request.call_args.args
        self.assertEqual((verb, path), ("POST", "/api/chat"))
        self.assertEqual(json.loads(body)["model"], "gemma4:e4b")

    def test_translation_server_is_saved_separately_from_export_settings(self):
        self.assertEqual(self.tools.translation_url, "http://127.0.0.1:11434")
        self.tools.save_translation_server(" https://ollama.example.test:8443/ollama/ ")
        loaded = self.desktop["Workstation"](self.tools.config_path)
        self.assertEqual(loaded.translation_url, "https://ollama.example.test:8443/ollama")
        self.assertFalse(loaded.config_path.exists())
        with self.assertRaisesRegex(ValueError, "Ollama server"):
            loaded.save_translation_server("https://user:secret@ollama.example.test")
        self.assertEqual(loaded.translation_url, "https://ollama.example.test:8443/ollama")


if __name__ == "__main__":
    unittest.main()
