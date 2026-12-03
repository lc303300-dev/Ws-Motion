"""Read-only, content-addressed PDF-compatible Illustrator extraction cache."""

import hashlib
from pathlib import Path

import pymupdf


CACHE = Path(__file__).resolve().parents[3] / "tasks/_cache/ai"


def fingerprint(source: Path):
    with source.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def open_artboards(source: Path):
    try:
        document = pymupdf.open(source)
    except (pymupdf.FileDataError, ValueError) as error:
        raise ValueError(f"{source.name}: open a PDF-compatible Illustrator file or use the saved pages.spec.json bundle") from error
    if not document.is_pdf or not len(document):
        document.close()
        raise ValueError(f"{source.name}: no PDF-compatible artboards")
    return document
