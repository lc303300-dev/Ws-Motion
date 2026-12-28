"""Content identity shared by Studio, CLI and the stdio supervisor."""
import hashlib
import os
from functools import lru_cache
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]


@lru_cache(maxsize=2048)
def _file_digest(path, stamp):
    with open(path, "rb") as handle:
        return hashlib.file_digest(handle, "sha256").digest()


def source_stamps(directory, suffixes=(".py", ".js", ".html", ".css")):
    # DirEntry.stat reuses the Windows directory enumeration. Preserve the
    # original path order and digest so old and new MCP hosts can handshake.
    with os.scandir(directory) as entries:
        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                if entry.name != "__pycache__":
                    yield from source_stamps(entry.path, suffixes)
            elif entry.name.endswith(suffixes) and entry.is_file(follow_symlinks=False):
                info = entry.stat()
                yield Path(entry.path), (info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino)


def studio_signature():
    digest = hashlib.sha256()
    for file, stamp in sorted(source_stamps(PACKAGE)):
        digest.update(file.relative_to(PACKAGE).as_posix().encode("utf-8"))
        digest.update(_file_digest(file, stamp))
    return digest.hexdigest()[:16]


LOADED = studio_signature()
