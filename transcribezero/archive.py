"""Inventory and verified removal of completed recordings on the device."""

import fcntl
from functools import lru_cache
import hashlib
import json
import os
import re
import stat
import tempfile

STEM = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{6}Z-[0-9a-f]{10}")
FILES = {"wav": "recording.wav", "txt": "transcript.txt"}
RECEIPTS = ".verified-exports.json"


def _hash(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as recording:
        if not stat.S_ISREG(os.fstat(recording.fileno()).st_mode):
            raise ValueError("Expected a regular recording file")
        result = hashlib.sha256()
        for block in iter(lambda: recording.read(262144), b""):
            result.update(block)
        return result.hexdigest()


def _pair(recordings, stem):
    return {suffix: _hash(recordings / f"{stem}.{suffix}") for suffix in FILES}


def inventory(recordings):
    result = {}
    for audio in sorted(recordings.glob("*.wav")):
        if not STEM.fullmatch(audio.stem):
            continue
        transcript = audio.with_suffix(".txt")
        if audio.is_symlink() or transcript.is_symlink() or not (audio.is_file() and transcript.is_file()):
            continue
        try:
            result[audio.stem] = _pair(recordings, audio.stem)
        except FileNotFoundError:
            continue
    return result


def _sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _restore_stage(recordings, stage, stem):
    for suffix, name in FILES.items():
        staged = stage / name
        if not staged.exists():
            continue
        original = recordings / f"{stem}.{suffix}"
        if os.path.lexists(original):
            raise ValueError(f"Cannot recover {stem}: a file already exists")
        staged.rename(original)
    _sync_directory(recordings)
    _sync_directory(stage)
    stage.rmdir()
    _sync_directory(recordings)


def _discard_stage(stage):
    for name in FILES.values():
        (stage / name).unlink(missing_ok=True)
    _sync_directory(stage)
    stage.rmdir()
    _sync_directory(stage.parent)


def recover_prunes(recordings):
    for prefix in (".cleanup-", ".deleted-"):
        for stage in recordings.glob(prefix + "*"):
            stem = stage.name.removeprefix(prefix)
            if not STEM.fullmatch(stem) or stage.is_symlink() or not stage.is_dir():
                continue
            if prefix == ".cleanup-":
                _restore_stage(recordings, stage, stem)
            else:
                _discard_stage(stage)


def _validate_plan(plan, allow_empty=False):
    if not isinstance(plan, dict) or (not plan and not allow_empty):
        raise ValueError("Expected a nonempty verified recording inventory")
    for stem, expected in plan.items():
        if (not STEM.fullmatch(stem) or not isinstance(expected, dict)
                or expected.keys() != FILES.keys()
                or any(not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value)
                       for value in expected.values())):
            raise ValueError("Invalid verified recording inventory")


def _verify_pairs(recordings, plan):
    for stem, expected in plan.items():
        try:
            matches = _pair(recordings, stem) == expected
        except FileNotFoundError:
            matches = False
        if not matches:
            raise ValueError(f"Recording pair changed or is missing: {stem}")


def _file_versions(recordings, stem):
    result = {}
    for suffix in FILES:
        info = (recordings / f"{stem}.{suffix}").lstat()
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Expected a regular recording file")
        result[suffix] = [info.st_size, info.st_mtime_ns, info.st_ino]
    return result


def register_backups(recordings, plan):
    """Record durable workstation backups without taking the app's capture lock."""
    _validate_plan(plan, allow_empty=True)
    versions = {stem: _file_versions(recordings, stem) for stem in plan}
    _verify_pairs(recordings, plan)
    with (recordings / ".backup-lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        receipts = {}
        for stem, digests in plan.items():
            if _file_versions(recordings, stem) != versions[stem]:
                raise ValueError(f"Recording pair changed during backup: {stem}")
            receipts[stem] = {"sha256": digests, "files": versions[stem]}
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=recordings, delete=False) as output:
            temporary = recordings / os.path.basename(output.name)
            try:
                json.dump(receipts, output)
                output.flush()
                os.fsync(output.fileno())
                temporary.replace(recordings / RECEIPTS)
            finally:
                temporary.unlink(missing_ok=True)
        _sync_directory(recordings)
    return len(plan)


@lru_cache(maxsize=4)
def _read_receipts(path, version):
    return json.loads(path.read_text(encoding="utf-8"))


def _receipts(recordings):
    path = recordings / RECEIPTS
    try:
        info = path.lstat()
        if stat.S_ISREG(info.st_mode):
            receipts = _read_receipts(path, (info.st_ino, info.st_mtime_ns, info.st_size))
            if isinstance(receipts, dict):
                return receipts
    except (OSError, ValueError):
        pass
    return {}


def _current_receipt(recordings, stem, receipt):
    if not STEM.fullmatch(stem):
        return None
    try:
        plan = {stem: receipt["sha256"]}
        _validate_plan(plan)
        if receipt["files"] == _file_versions(recordings, stem):
            return receipt["sha256"]
    except (OSError, ValueError, TypeError, KeyError):
        return None
    return None


def backup_receipt(recordings, stem):
    """Return a receipt for a pair that still matches its backup metadata."""
    return _current_receipt(recordings, stem, _receipts(recordings).get(stem))


def backup_plan(recordings):
    return {stem: digest for stem, receipt in _receipts(recordings).items()
            if (digest := _current_receipt(recordings, stem, receipt))}


def prune_recorded_backups(recordings, plan):
    with (recordings / ".backup-lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        current = backup_plan(recordings)
        if any(current.get(stem) != digest for stem, digest in plan.items()):
            raise ValueError("A verified backup changed after preview")
        return prune(recordings, plan)


def prune(recordings, plan):
    _validate_plan(plan)
    _verify_pairs(recordings, plan)
    removed = 0
    for stem in plan:
        stage = recordings / f".cleanup-{stem}"
        stage.mkdir(mode=0o700)
        _sync_directory(recordings)
        try:
            for suffix, name in FILES.items():
                (recordings / f"{stem}.{suffix}").rename(stage / name)
            staged = {suffix: _hash(stage / name) for suffix, name in FILES.items()}
            if staged != plan[stem]:
                raise ValueError(f"Recording pair changed during cleanup: {stem}")
            _sync_directory(stage)
            _sync_directory(recordings)
            deleted = recordings / f".deleted-{stem}"
            stage.rename(deleted)
        except (OSError, ValueError):
            _restore_stage(recordings, stage, stem)
            raise
        _sync_directory(recordings)
        _discard_stage(deleted)
        removed += 1
    return removed
