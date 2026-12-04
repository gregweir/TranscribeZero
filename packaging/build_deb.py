"""Build a local ARM64 Debian package for APPLaunch."""

import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
NAME = "transcribezero"
DESKTOP = "transcribezero-desktop"
VERSION = "0.2.0-1"
DESKTOP_VERSION = "0.4.0~preview.1-1"
MAINTAINER = "Greg Weir VA1GW <gweir@tartanleaf.com>"
WORKSTATION_SCRIPTS = (DESKTOP, "transcribezero-export", "transcribezero-speakers")
DOCUMENTATION = ("README.md", "docs/images/desktop-linux.png", "docs/images/desktop-windows.png")


def icon(destination):
    from PIL import Image, ImageDraw

    image = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((7, 7, 248, 248), radius=54, fill="#192436")
    draw.rounded_rectangle((105, 48, 151, 134), radius=23, fill="#70dcc7")
    draw.arc((84, 76, 172, 158), 0, 180, width=9, fill="#f3f7fb")
    draw.line((128, 155, 128, 192), width=9, fill="#f3f7fb")
    draw.rounded_rectangle((102, 189, 154, 200), radius=5, fill="#f3f7fb")
    image.save(destination)


def copy_documentation(destination):
    for file in DOCUMENTATION:
        path = destination / file
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / file, path)


def deb(staging, package, executables):
    staging.chmod(0o755)
    for entry in staging.rglob("*"):
        entry.chmod(0o755 if entry.is_dir() or entry in executables else 0o644)
    subprocess.run(["dpkg-deb", "--root-owner-group", "--build", str(staging), str(package)], check=True)
    digest = hashlib.sha256(package.read_bytes()).hexdigest()
    package.with_suffix(".deb.sha256").write_text(f"{digest}  {package.name}\n", encoding="ascii")
    return package


def build(output, maintainer):
    if not maintainer.strip() or "\n" in maintainer or "\r" in maintainer:
        raise ValueError("Maintainer must be a nonempty single line")
    output.mkdir(parents=True, exist_ok=True)
    package = output / f"{NAME}_{VERSION}_arm64.deb"
    with tempfile.TemporaryDirectory(prefix="transcribezero-deb-") as temporary:
        staging = Path(temporary)
        runtime = f"usr/lib/{NAME}/{NAME}"
        directories = (
            "DEBIAN", "usr/bin", runtime,
            "usr/share/APPLaunch/applications", "usr/share/APPLaunch/share/images",
            f"usr/share/doc/{NAME}",
        )
        for path in directories:
            (staging / path).mkdir(parents=True, exist_ok=True)
        (staging / "DEBIAN/control").write_text(
            f"Package: {NAME}\nVersion: {VERSION}\nSection: sound\nPriority: optional\n"
            f"Architecture: arm64\nMaintainer: {maintainer}\n"
            "Depends: python3 (>= 3.9), python3-evdev, python3-pil (>= 9.2), pulseaudio-utils, "
            "fonts-dejavu-mono | fonts-dejavu-core (<= 2.37-6), rsync (>= 3), ca-certificates\n"
            "Description: Portable voice recorder with self-hosted Ollama transcription\n"
            " Record offline on Cardputer Zero and sync audio when your server is reachable.\n",
            encoding="utf-8",
        )
        for source in sorted((ROOT / NAME).glob("*.py")):
            shutil.copyfile(source, staging / runtime / source.name)
        command = staging / f"usr/bin/{NAME}"
        shutil.copyfile(ROOT / "packaging" / NAME, command)
        shutil.copyfile(ROOT / "packaging" / f"{NAME}.desktop",
                        staging / f"usr/share/APPLaunch/applications/{NAME}.desktop")
        copy_documentation(staging / f"usr/share/doc/{NAME}")
        shutil.copyfile(ROOT / "LICENSE", staging / f"usr/share/doc/{NAME}/copyright")
        icon(staging / f"usr/share/APPLaunch/share/images/{NAME}.png")
        return deb(staging, package, {command})


def build_desktop(output, maintainer):
    package = output / f"{DESKTOP}_{DESKTOP_VERSION}_all.deb"
    with tempfile.TemporaryDirectory(prefix=f"{DESKTOP}-") as temporary:
        staging = Path(temporary)
        paths = ("DEBIAN", "usr/bin", f"usr/lib/{DESKTOP}", "usr/share/applications",
                 "usr/share/icons/hicolor/256x256/apps", f"usr/share/doc/{DESKTOP}")
        for path in paths:
            (staging / path).mkdir(parents=True, exist_ok=True)
        (staging / "DEBIAN/control").write_text(
            f"Package: {DESKTOP}\nVersion: {DESKTOP_VERSION}\nSection: sound\nPriority: optional\n"
            f"Architecture: all\nMaintainer: {maintainer}\n"
            "Depends: python3 (>= 3.9), python3-tk, python3-venv, openssh-client, rsync (>= 3), xdg-utils, ca-certificates\n"
            "Description: Desktop companion for the TranscribeZero recorder\n"
            " Export and verify recordings, translate transcripts and generate reports.\n",
            encoding="utf-8",
        )
        scripts = staging / f"usr/lib/{DESKTOP}"
        for name in WORKSTATION_SCRIPTS:
            shutil.copyfile(ROOT / "scripts" / name, scripts / name)
        launcher = staging / f"usr/bin/{DESKTOP}"
        launcher.write_text(f'#!/bin/sh\nexec /usr/bin/python3 /usr/lib/{DESKTOP}/{DESKTOP} "$@"\n', encoding="ascii")
        shutil.copyfile(ROOT / "packaging" / f"{DESKTOP}.desktop",
                        staging / "usr/share/applications" / f"{DESKTOP}.desktop")
        copy_documentation(staging / f"usr/share/doc/{DESKTOP}")
        shutil.copyfile(ROOT / "LICENSE", staging / f"usr/share/doc/{DESKTOP}/copyright")
        icon(staging / "usr/share/icons/hicolor/256x256/apps" / f"{DESKTOP}.png")
        return deb(staging, package, {launcher, *scripts.iterdir()})


def build_workstation_tools(output):
    package = output / f"{NAME}_{DESKTOP_VERSION}_workstation.tar.gz"
    files = [(ROOT / name, name) for name in ("LICENSE", *DOCUMENTATION)]
    files.extend((ROOT / "scripts" / name, name) for name in WORKSTATION_SCRIPTS)
    with tarfile.open(package, "w:gz") as archive:
        for file, name in files:
            entry = archive.gettarinfo(str(file), arcname=f"transcribezero-tools/{name}")
            entry.uid = entry.gid = 0
            entry.uname = entry.gname = ""
            entry.mode = 0o755 if file.parent.name == "scripts" else 0o644
            with file.open("rb") as contents:
                archive.addfile(entry, contents)
    return package


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--maintainer", default=MAINTAINER)
    parser.add_argument("--desktop-only", action="store_true", help="build only the desktop Debian package")
    arguments = parser.parse_args()
    arguments.output.mkdir(parents=True, exist_ok=True)
    if arguments.desktop_only:
        artifacts = (build_desktop(arguments.output, arguments.maintainer),)
    else:
        artifacts = (build(arguments.output, arguments.maintainer),
                     build_desktop(arguments.output, arguments.maintainer),
                     build_workstation_tools(arguments.output))
    checksums = "".join(f"{hashlib.sha256(file.read_bytes()).hexdigest()}  {file.name}\n" for file in artifacts)
    (arguments.output / "SHA256SUMS").write_text(checksums, encoding="ascii")
    for file in artifacts:
        print(file)
