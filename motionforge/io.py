"""Project output paths and atomic UTF-8 writes."""

import hashlib
import json
import os
import shutil
import stat
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4


@contextmanager
def writer_lock(path, *, wait=True):
    """Coordinate processes via a sibling lock file. Closing releases the lock."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a+b") as handle:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK if wait else msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def read_spec(path: Path) -> dict:
    """Read a UTF-8 project without importing validation or rendering dependencies."""
    return json.loads(path.read_text(encoding="utf-8-sig"))


def regular_file(info):
    """An ordinary file from a non-following stat, excluding Windows reparse points."""
    return (stat.S_ISREG(info.st_mode)
            and not (os.name == "nt" and info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT))


def file_version(info):
    """Opaque selection ID. A replacement may retain the same size and timestamps."""
    value = f"{info.st_ino}:{info.st_size}:{info.st_mtime_ns}"
    return hashlib.sha256(value.encode("ascii")).hexdigest()[:24]


def file_digest(file: Path, check_cancel=lambda: None):
    """Cancellable SHA-256 over all bytes, reusing one bounded buffer."""
    value = hashlib.sha256()
    check_cancel()
    with file.open("rb", buffering=0) as stream:
        size = os.fstat(stream.fileno()).st_size
        block = memoryview(bytearray(max(4096, min(1024**2, size))))
        while count := stream.readinto(block):
            value.update(block[:count])
            check_cancel()
    return value.hexdigest()


def project_delivery_directory(project_root: Path) -> Path:
    task_root = project_root.parent if project_root.name.casefold() == "project" else project_root
    return task_root / "04-deliver"


def _move_file(operation, source, target):
    """Retry only the rename during a transient Windows sharing violation."""
    for delay in (.01, .025, .05, .1, None):
        try:
            return operation(source, target)
        except PermissionError as exc:
            if (os.name != "nt" or delay is None
                    or getattr(exc, "winerror", None) not in (None, 5, 32, 33)):
                raise
            time.sleep(delay)


def replace_file(source, target):
    """Atomically replace a file. Call publish_new for exclusive delivery."""
    _move_file(os.replace, source, target)


def atomic_text(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}", suffix=".tmp")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        replace_file(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def atomic_json(path: Path, value, *, ascii_only=False):
    atomic_text(path, json.dumps(value, ensure_ascii=ascii_only, indent=2, allow_nan=False) + "\n")


def publish_new(pending: Path, target: Path):
    """Publish a private staging file on the same volume without overwriting a late arrival."""
    if os.name == "nt":
        _move_file(os.rename, pending, target)
    else:
        # POSIX rename() would replace an existing target. Only link a private
        # temporary file, never the original artwork or camera media.
        os.link(pending, target)
        pending.unlink()


def publish_with_reports(pending: Path, target: Path, reports, *, replace=False):
    """Install staged reports first. On failure leave the previous delivery intact."""
    written = []
    try:
        for source, destination in reports:
            previous = None
            if replace and destination.exists():
                if destination.is_symlink() or not destination.is_file():
                    raise ValueError(f"无效的报告文件：{destination.name}")
                previous = source.with_name(f".previous-{uuid4().hex}")
                shutil.copyfile(destination, previous)
            stamp = source.stat()
            if previous is not None:
                replace_file(source, destination)
            else:
                publish_new(source, destination)
            written.append((destination, previous, stamp))
        if replace:
            replace_file(pending, target)
        else:
            publish_new(pending, target)
    except BaseException:
        for path, previous, expected in reversed(written):
            try:
                current = path.lstat()
                if (not os.path.samestat(current, expected) or current.st_size != expected.st_size
                        or current.st_mtime_ns != expected.st_mtime_ns):
                    continue
                if previous is None:
                    path.unlink()
                else:
                    replace_file(previous, path)
            except FileNotFoundError:
                continue
        raise
