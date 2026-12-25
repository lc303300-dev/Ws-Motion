"""Read-only previews. Never start Office, follow document links or run macros."""

import base64
import re
import threading
from zipfile import ZipFile

from defusedxml.ElementTree import fromstring
from fastapi import HTTPException


_pdf_lock = threading.Lock()
_limit = 6000


def _pdf(path, page):
    import pymupdf
    with _pdf_lock, pymupdf.open(path) as doc:
        if doc.needs_pass:
            return {"text": "PDF 已加密，需密码才能查看正文。"}
        if not 1 <= page <= len(doc):
            raise HTTPException(404, "页码超出范围。")
        sheet = doc[page - 1]
        scale = 1280 / max(sheet.rect.width, sheet.rect.height)
        pix = sheet.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
        encoded = base64.b64encode(pix.tobytes("jpeg", jpg_quality=85)).decode("ascii")
        return {"image": "data:image/jpeg;base64," + encoded, "pages": len(doc)}


def _office(path, ext, page):
    with ZipFile(path) as archive:
        def xml(name):
            if archive.getinfo(name).file_size > 8 * 1024 ** 2:
                raise ValueError("preview too large")
            return fromstring(archive.read(name), forbid_dtd=True)

        def text_of(element):
            return "".join(t.text or "" for t in element.findall(".//{*}t"))

        if ext == ".docx":
            root = xml("word/document.xml")
            return "\n".join(text_of(p) for p in root.findall(".//{*}p")), 1
        slides = ext == ".pptx"
        pattern = r"ppt/slides/slide(\d+)\.xml" if slides else r"xl/worksheets/sheet(\d+)\.xml"
        entries = sorted((int(m[1]), name) for name in archive.namelist()
                         if (m := re.fullmatch(pattern, name)))
        if not 1 <= page <= len(entries):
            raise HTTPException(404, "页码超出范围。")
        root = xml(entries[page - 1][1])
        if slides:
            return "\n".join(text_of(p) for p in root.findall(".//{*}p")), len(entries)
        strings = []
        if "xl/sharedStrings.xml" in archive.namelist():
            strings = [text_of(s) for s in xml("xl/sharedStrings.xml").findall("{*}si")]
        lines = []
        size = 0
        for row in root.iterfind(".//{*}row"):
            values = []
            for cell in row.iterfind("{*}c"):
                value = cell.findtext("{*}v", "")
                if cell.get("t") == "s":
                    value = strings[int(value)]
                elif cell.get("t") == "inlineStr":
                    value = text_of(cell)
                values.append(value[:_limit + 1])
                size += len(values[-1]) + 1
                if size > _limit:
                    break
            lines.append("\t".join(values))
            if size > _limit:
                break
        return "\n".join(lines), len(entries)


def preview(path, page):
    ext = path.suffix.lower()
    try:
        if ext == ".pdf":
            return _pdf(path, page)
        if ext in (".docx", ".xlsx", ".pptx"):
            text, pages = _office(path, ext, page)
        elif ext in (".txt", ".md", ".csv"):
            with path.open("rb") as stream:
                raw = stream.read(32768)
            try:
                text = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = raw.decode("gb18030", errors="replace")
            pages = 1
        else:
            return {"text": "该格式仅支持传递原文件。"}
        text = text.strip()
        return {"text": (text[:_limit] or "未提取到文字，原文件仍可传递。") +
                ("…（仅预览前 6000 字）" if len(text) > _limit else ""), "pages": pages}
    except HTTPException:
        raise
    except Exception as error:
        raise HTTPException(422, "无法预览正文，可继续复制原文件。") from error
