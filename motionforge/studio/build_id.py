"""Content identity shared by Studio, CLI and the stdio supervisor."""
import hashlib
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]


def studio_signature():
    digest = hashlib.sha256()
    for file in sorted(PACKAGE.rglob("*")):
        if file.suffix in {".py", ".js", ".html", ".css"} and file.is_file():
            digest.update(file.relative_to(PACKAGE).as_posix().encode("utf-8"))
            digest.update(hashlib.sha256(file.read_bytes()).digest())
    return digest.hexdigest()[:16]


LOADED = studio_signature()
