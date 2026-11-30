import json
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import wave

COMMAND = Path(__file__).resolve().parents[1] / "scripts" / "transcribezero-speakers"


class SpeakerTests(unittest.TestCase):
    def setUp(self):
        self.functions = runpy.run_path(str(COMMAND))
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.audio = Path(work.name) / "interview.wav"
        self.audio.write_bytes(b"existing audio")
        self.audio.with_suffix(".txt").write_text("existing Ollama transcript")

    def test_labels_follow_first_spoken_turn_and_leave_ambiguous_words_unassigned(self):
        spans = [(0, 1.7, 77), (1.3, 1.7, 40), (2, 3, 40), (4, 5, 77)]
        words = [(0, .4, " Hello"), (.45, .7, " there."), (1.35, 1.6, " Overlap."),
                 (2.1, 2.7, " Goodbye."), (3.2, 3.6, " Gap."), (4.1, 4.5, " Back.")]
        turns = self.functions["label_words"](words, spans)
        self.assertEqual([(turn["speaker"], turn["text"]) for turn in turns], [
            (1, "Hello there."), (None, "Overlap."), (2, "Goodbye."), (None, "Gap."), (1, "Back."),
        ])

    def test_small_timestamp_difference_does_not_drop_a_clear_short_reply(self):
        words = [(29.26, 30.24, " Okay."), (31, 31.05, " Hi.")]
        spans = [(28.23, 29.489, 1), (29.751, 30.47, 3), (31, 31.015, 3)]
        self.assertEqual([t["speaker"] for t in self.functions["label_words"](words, spans)], [1, None])

    def test_nemotron_uses_local_model_and_reads_its_segments(self):
        local = self.audio.parent / "models"
        args = SimpleNamespace(audio=self.audio, models_dir=local, threads=2)
        command = self.functions["nemotron_spans"]
        engine, model = self.functions["nemotron_paths"](local)
        for path in (engine, model):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        result = SimpleNamespace(returncode=0, stdout=json.dumps({"segments": [
            {"start": 3.2, "end": 4.1, "speaker": 2},
        ]}))
        with patch.dict(command.__globals__, {"platform": SimpleNamespace(system=lambda: "Linux", machine=lambda: "x86_64")}):
            with patch.object(subprocess, "run", return_value=result) as launch:
                self.assertEqual(command(args), [(3.2, 4.1, 2)])
        argv = launch.call_args.args[0]
        self.assertEqual(argv[:3], [engine, "diarize", self.audio])
        self.assertEqual(argv[argv.index("--model") + 1], model)
        self.assertIn("cpu", argv)

    def test_nemotron_selects_the_native_windows_archive(self):
        paths = self.functions["nemotron_paths"]
        with patch.dict(paths.__globals__, {"platform": SimpleNamespace(system=lambda: "Windows", machine=lambda: "AMD64")}):
            engine, model = paths(self.audio.parent)
        self.assertEqual(engine.name, "nemo-speech.exe")
        self.assertEqual(engine.parent.parent.name, "nemo-speech-0.3.0-windows-x86_64-cpu")
        self.assertEqual(model.name, "Nemotron-3-Diarization.q8_0.gguf")

    def test_suggests_names_from_clear_first_person_introductions(self):
        annotation = {"names": {}, "turns": [
            {"speaker": 1, "text": "My name is Priya."},
            {"speaker": 2, "text": "Hello, my name is Greg Weir."},
            {"speaker": 3, "text": "Thanks for joining. This is Jean-Luc O’Neill speaking."},
            {"speaker": 1, "text": "This is Priya speaking."},
        ]}
        self.assertEqual(self.functions["suggest_names"](annotation), {
            1: "Priya", 2: "Greg Weir", 3: "Jean-Luc O’Neill",
        })

    def test_ignores_mentions_greetings_and_quoted_self_introductions(self):
        annotation = {"names": {}, "turns": [
            {"speaker": 1, "text": "Priya sent the notes."},
            {"speaker": 2, "text": "Hi, Greg Weir. This is Priya from accounting."},
            {"speaker": 3, "text": "Meet Priya. Her name is Priya."},
            {"speaker": 4, "text": 'She answered, "Hello. My name is Priya. Welcome back."'},
            {"speaker": 5, "text": "Hi, I’m Canadian. I’m ready."},
            {"speaker": 6, "text": "My name is Priya?"},
            {"speaker": 7, "text": "She said, 'Hello. My name is Priya."},
            {"speaker": 8, "text": "Hi, I’m Team Canada."},
            {"speaker": 9, "text": "This is Jordan's speaking."},
        ]}
        self.assertEqual(self.functions["suggest_names"](annotation), {})

    def test_ignores_unassigned_confirmed_and_conflicting_names(self):
        annotation = {"names": {"1": "Host"}, "turns": [
            {"speaker": None, "text": "My name is Priya."},
            {"speaker": 1, "text": "My name is Greg."},
            {"speaker": 2, "text": "My name is Alex. My name is Jamie."},
            {"speaker": 3, "text": "My name is Sam."},
            {"speaker": 4, "text": "This is Sam speaking."},
            {"speaker": 5, "text": "This is Renée speaking."},
        ]}
        self.assertEqual(self.functions["suggest_names"](annotation), {5: "Renée"})

    def test_cli_suggestions_leave_saved_files_untouched(self):
        self.functions["save_annotation"](self.audio, {
            "names": {},
            "turns": [{"start": 0, "end": 2, "speaker": 1, "text": "My name is Priya."}],
        })
        saved_files = {path: path.read_bytes() for path in self.audio.parent.iterdir()}
        result = subprocess.run([sys.executable, str(COMMAND), "suggest-names", str(self.audio)],
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "Speaker 1: Priya\n")
        self.assertEqual({path: path.read_bytes() for path in self.audio.parent.iterdir()}, saved_files)

    def test_manual_name_updates_only_labelled_output(self):
        self.functions["save_annotation"](self.audio, {
            "names": {},
            "turns": [
                {"start": 4.1, "end": 5.6, "speaker": 1, "text": "Hello."},
                {"start": 6.0, "end": 7.1, "speaker": 2, "text": "Hi."},
            ],
        })
        command = subprocess.run(
            [sys.executable, str(COMMAND), "rename", str(self.audio), "1", "Greg"],
            text=True, capture_output=True,
        )
        self.assertEqual(command.returncode, 0, command.stderr)
        data = json.loads(self.audio.with_suffix(".speakers.json").read_text())
        self.assertEqual(data["names"], {"1": "Greg"})
        self.assertEqual(self.audio.with_suffix(".speakers.txt").read_text(),
                         "00:00:04  Greg: Hello.\n00:00:06  Speaker 2: Hi.\n")
        self.assertEqual(self.audio.with_suffix(".txt").read_text(), "existing Ollama transcript")
        self.assertEqual(self.audio.read_bytes(), b"existing audio")

    def test_speaker_text_can_be_rebuilt_from_saved_labels(self):
        self.functions["save_annotation"](self.audio, {
            "names": {"1": "Guest"},
            "turns": [{"start": 0, "end": 2, "speaker": 1, "text": "Ready."}],
        })
        output = self.audio.with_suffix(".speakers.txt")
        output.unlink()
        result = subprocess.run([sys.executable, str(COMMAND), "show", str(self.audio), "--write"],
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(output.read_text(), "00:00:00  Guest: Ready.\n")

    def test_relabelling_archives_old_labels_and_names(self):
        original = {"names": {"2": "Guest"}, "turns": [
            {"start": 0, "end": 2, "speaker": 2, "text": "Ready."},
        ]}
        self.functions["save_annotation"](self.audio, original)
        turns = [{"start": 0, "end": 2, "speaker": 1, "text": "Ready."}]
        command = self.functions["recording_command"]
        args = SimpleNamespace(mode="label", audio=self.audio, replace=True, detector="sherpa")
        with patch.dict(command.__globals__, {"infer": lambda args: turns}):
            command(args)
        self.assertEqual(json.loads(self.audio.with_suffix(".speakers.json").read_text()),
                         {"names": {}, "turns": turns})
        history = self.audio.parent / ".transcribezero-speaker-history"
        saved, = history.glob("*/interview.speakers.json")
        self.assertEqual(json.loads(saved.read_text()), original)
        self.assertEqual(saved.with_suffix(".txt").read_text(), "00:00:00  Guest: Ready.\n")
        self.assertEqual(self.audio.with_suffix(".txt").read_text(), "existing Ollama transcript")
        self.assertEqual(self.audio.read_bytes(), b"existing audio")

    def test_failed_relabelling_keeps_saved_labels(self):
        old = self.audio.with_suffix(".speakers.txt")
        old.write_text("Saved legacy labels")
        command = self.functions["recording_command"]
        args = SimpleNamespace(mode="label", audio=self.audio, replace=True, detector="sherpa")
        with patch.dict(command.__globals__, {"infer": self.fail_inference}):
            with self.assertRaisesRegex(ValueError, "Could not infer"):
                command(args)
        self.assertEqual(old.read_text(), "Saved legacy labels")
        self.assertFalse(self.audio.with_suffix(".speakers.json").exists())

    @staticmethod
    def fail_inference(_args):
        raise ValueError("Could not infer")

    def test_assigning_a_turn_then_merging_a_duplicate_speaker(self):
        turns = [{"start": i, "end": i + 1, "speaker": speaker, "text": f"Turn {i}"}
                 for i, speaker in enumerate([1, 2, 3, 3, 3])]
        self.functions["save_annotation"](self.audio, {"names": {"2": "Guest"}, "turns": turns})
        metadata = self.audio.with_suffix(".speakers.json")
        initial_revision = self.functions["sha256"](metadata)

        def assign(turn, speaker, *opts):
            return subprocess.run([sys.executable, str(COMMAND), "assign", str(self.audio),
                                   str(turn), speaker, *opts], text=True, capture_output=True)

        result = assign(3, "new", "--revision", initial_revision)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([t["speaker"] for t in json.loads(metadata.read_text())["turns"]], [1, 2, 4, 3, 3])
        result = assign(4, "2", "--all-turns", "--revision", initial_revision)
        self.assertIn("labels changed", result.stderr)
        result = assign(4, "2", "--all-turns")
        self.assertEqual(result.returncode, 0, result.stderr)
        result = assign(3, "2", "--all-turns")
        self.assertEqual(result.returncode, 0, result.stderr)
        revised = json.loads(metadata.read_text())
        self.assertEqual([t["speaker"] for t in revised["turns"]], [1, 2, 2, 2, 2])
        self.assertEqual(revised["names"], {"2": "Guest"})
        self.assertEqual([t["text"] for t in revised["turns"]], [t["text"] for t in turns])
        self.assertEqual(self.audio.with_suffix(".txt").read_text(), "existing Ollama transcript")
        self.assertEqual(self.audio.read_bytes(), b"existing audio")

    def test_read_pcm_accepts_cardputer_wav_without_a_multimedia_decoder(self):
        samples = b"\xff\x7f\x00\x80"
        with wave.open(str(self.audio), "wb") as output:
            output.setparams((1, 2, 16000, 0, "NONE", ""))
            output.writeframes(samples)
        self.assertEqual(self.functions["read_pcm"](self.audio, 16000), samples)
