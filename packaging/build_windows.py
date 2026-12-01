"""Build a native portable Windows x64 release from a Windows build environment."""

import argparse
import hashlib
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile

from build_deb import DESKTOP_VERSION, ROOT, copy_documentation, icon


def build(output):
    from PIL import Image

    if os.name != "nt" or platform.machine().lower() not in ("amd64", "x86_64") or sys.maxsize <= 2**32:
        raise ValueError("Build this package using 64-bit Python on x64 Windows.")
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="transcribezero-build-") as directory:
        work = Path(directory)
        icon(work / "icon.png")
        with Image.open(work / "icon.png") as image:
            image.save(work / "icon.ico")
        scripts = ROOT / "scripts"
        entry = work / "desktop.py"
        shutil.copyfile(scripts / "transcribezero-desktop", entry)
        for worker in ("export", "speakers"):
            shutil.copyfile(scripts / f"transcribezero-{worker}", work / f"transcribezero_{worker}_worker.py")
        subprocess.run([
            sys.executable, "-m", "PyInstaller", "--noconfirm", "--onedir", "--hide-console", "hide-early",
            "--name", "TranscribeZero", "--icon", str(work / "icon.ico"), "--specpath", str(work),
            "--workpath", str(work / "build"), "--distpath", str(work / "dist"),
            "--paths", str(work), "--hidden-import", "transcribezero_export_worker",
            "--hidden-import", "transcribezero_speakers_worker",
            "--collect-all", "faster_whisper", "--collect-all", "sherpa_onnx",
            "--collect-all", "ctranslate2", "--collect-all", "onnxruntime",
            "--copy-metadata", "huggingface-hub", "--hidden-import", "msvcrt",
            "--log-level", "WARN", str(entry),
        ], check=True)
        distribution = work / "dist" / "TranscribeZero"
        for worker in ("export", "speakers"):
            subprocess.run([distribution / "TranscribeZero.exe", "--worker", f"transcribezero-{worker}", "--help"],
                           check=True, stdout=subprocess.DEVNULL)
        copy_documentation(distribution)
        shutil.copyfile(ROOT / "LICENSE", distribution / "LICENSE")
        package = Path(shutil.make_archive(str(output / f"transcribezero-desktop_{DESKTOP_VERSION}_windows-x64"),
                                           "zip", root_dir=distribution.parent, base_dir=distribution.name))
    with package.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    (output / "SHA256SUMS").write_text(f"{digest}  {package.name}\n", encoding="ascii")
    return package


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist" / "windows")
    print(build(parser.parse_args().output.resolve()))
