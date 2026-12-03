"""Rasterize the full reference and text-free artboard with PyMuPDF."""

from pathlib import Path

import pymupdf
from PIL import Image


def render_page(page, size, *, alpha=False):
    matrix = pymupdf.Matrix(size[0] / page.rect.width, size[1] / page.rect.height)
    pixels = page.get_pixmap(matrix=matrix, colorspace=pymupdf.csRGB, alpha=alpha)
    image = Image.frombytes("RGBA" if alpha else "RGB", (pixels.width, pixels.height), pixels.samples)
    if image.size != tuple(size):
        image = image.resize(size, Image.Resampling.LANCZOS)
    return image


def export_plates(document, index: int, size, directory: Path):
    directory.mkdir(parents=True, exist_ok=True)
    page = document[index]
    reference = render_page(page, size)
    reference.save(directory / "reference.png")
    with pymupdf.open() as copy:
        copy.insert_pdf(document, from_page=index, to_page=index)
        editable = copy[0]
        if editable.get_texttrace():
            editable.add_redact_annot(editable.rect * editable.derotation_matrix, fill=False, cross_out=False)
            editable.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                                       graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                                       text=pymupdf.PDF_REDACT_TEXT_REMOVE)
        render_page(editable, size).save(directory / "background.png")
    return directory / "reference.png", directory / "background.png"
