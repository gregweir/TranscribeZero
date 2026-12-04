from io import BytesIO
from pathlib import Path
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest


class PackageTests(unittest.TestCase):
    def test_arm64_package_paths_are_readable_by_launcher_user(self):
        with TemporaryDirectory() as directory:
            subprocess.run([sys.executable, "packaging/build_deb.py", "--output", directory],
                           check=True, capture_output=True)
            package, = Path(directory).glob("*_arm64.deb")
            self.assertEqual(subprocess.check_output(["dpkg-deb", "-f", package, "Architecture"]).strip(), b"arm64")
            dependencies = subprocess.check_output(["dpkg-deb", "-f", package, "Depends"])
            self.assertIn(b"fonts-dejavu-mono", dependencies)
            self.assertIn(b"rsync (>= 3)", dependencies)
            payload = subprocess.check_output(["dpkg-deb", "--fsys-tarfile", package])
            with tarfile.open(fileobj=BytesIO(payload)) as files:
                entries = {member.name.removeprefix("./"): member for member in files}
                self.assertEqual(entries["."].mode, 0o755)
                for entry in entries.values():
                    if entry.isdir():
                        self.assertEqual(entry.mode, 0o755, entry.name)
                    else:
                        self.assertFalse(entry.mode & 0o022, entry.name)
                self.assertEqual(entries["usr/bin/transcribezero"].mode, 0o755)
                self.assertTrue(any(name.startswith("usr/lib/transcribezero/") for name in entries))
                self.assertFalse(any(name.startswith("usr/lib/python3/") for name in entries))
                copyright = files.extractfile(entries["usr/share/doc/transcribezero/copyright"])
                self.assertIn(b"MIT License", copyright.read())
            self.assertIn(b"Greg Weir VA1GW <gweir@tartanleaf.com>",
                          subprocess.check_output(["dpkg-deb", "-f", package, "Maintainer"]))
            companion, = Path(directory).glob("*_workstation.tar.gz")
            with tarfile.open(companion) as archive:
                self.assertEqual(set(archive.getnames()), {
                    "transcribezero-tools/LICENSE", "transcribezero-tools/README.md",
                    "transcribezero-tools/docs/images/desktop-linux.png",
                    "transcribezero-tools/docs/images/desktop-windows.png",
                    "transcribezero-tools/transcribezero-desktop", "transcribezero-tools/transcribezero-export",
                    "transcribezero-tools/transcribezero-speakers",
                })

    def test_linux_desktop_package_has_an_application_menu_launcher(self):
        with TemporaryDirectory() as output:
            subprocess.run([sys.executable, "packaging/build_deb.py", "--desktop-only", "--output", output],
                           check=True, capture_output=True)
            package, = Path(output).glob("transcribezero-desktop_*_all.deb")
            self.assertEqual(package.name, "transcribezero-desktop_0.4.0~preview.1-1_all.deb")
            self.assertEqual(list(Path(output).glob("*_arm64.deb")), [])
            fields = subprocess.check_output(["dpkg-deb", "-f", package, "Package", "Architecture", "Depends"])
            self.assertIn(b"Package: transcribezero-desktop", fields)
            self.assertIn(b"Architecture: all", fields)
            self.assertIn(b"python3-tk", fields)
            payload = subprocess.check_output(["dpkg-deb", "--fsys-tarfile", package])
            with tarfile.open(fileobj=BytesIO(payload)) as files:
                launcher = files.extractfile("./usr/share/applications/transcribezero-desktop.desktop")
                self.assertIn(b"Exec=/usr/bin/transcribezero-desktop", launcher.read())
                self.assertEqual(files.getmember("./usr/bin/transcribezero-desktop").mode, 0o755)
                for name in ("desktop-linux.png", "desktop-windows.png"):
                    asset = files.extractfile(f"./usr/share/doc/transcribezero-desktop/docs/images/{name}")
                    self.assertEqual(asset.read(), (Path("docs/images") / name).read_bytes())

    def test_device_launcher_can_find_its_private_runtime(self):
        with TemporaryDirectory() as output:
            subprocess.run([sys.executable, "packaging/build_deb.py", "--output", output],
                           check=True, capture_output=True)
            package, = Path(output).glob("*_arm64.deb")
            unpacked = Path(output) / "device"
            subprocess.run(["dpkg-deb", "-x", package, unpacked], check=True)
            help = subprocess.run([unpacked / "usr/bin/transcribezero", "--help"], cwd=unpacked,
                                  check=True, capture_output=True, text=True)
            self.assertIn("--data-dir", help.stdout)
