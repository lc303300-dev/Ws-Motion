"""Local review attachments. Clipboard paths never come from HTTP parameters."""

import base64
import hashlib
import io
import json
import os
import re
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
from PIL import Image


LIMIT = 24 * 1024 * 1024
TYPES = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}


def unpack(images):
    if len(images) > 20 or sum(map(len, images)) > LIMIT * 4 // 3 + 2048:
        raise HTTPException(413, "每条最多 20 张图片，合计不超过 24 MB。")
    for data in images:
        try:
            raw = base64.b64decode(data.split(",", 1)[1], validate=True)
            with Image.open(io.BytesIO(raw), formats=list(TYPES)) as im:
                if im.width * im.height > 32000000:
                    raise ValueError
                ext = TYPES[im.format]
                im.load()
        except (ValueError, IndexError, OSError, Image.DecompressionBombError) as error:
            raise HTTPException(422, "图片无法读取，请粘贴 JPG、PNG 或 WebP 截图。") from error
        yield ext, raw


def attachment(sheet, name):
    path = sheet.parent / (sheet.name + ".images") / name
    if not re.fullmatch(r"[a-f0-9]{32}\.(jpg|png|webp)", name) or path.resolve() != path:
        raise HTTPException(403, "无效的审阅附件。")
    return path


def clipboard_files(tasks, images):
    """Cache only the selected image bytes, independently of any review sheet."""
    folder = tasks / "_cache" / "wechat"
    if folder.resolve() != folder:
        raise HTTPException(403, "微信图片缓存不能使用链接路径。")
    files = []
    try:
        for ext, raw in list(unpack(images)):
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / f"{hashlib.sha256(raw).hexdigest()}.{ext}"
            if path.resolve() != path:
                raise HTTPException(403, "无效的图片缓存路径。")
            if not path.exists() or path.read_bytes() != raw:
                tmp = folder / f"{uuid4().hex}.tmp"
                try:
                    tmp.write_bytes(raw)
                    tmp.replace(path)
                finally:
                    tmp.unlink(missing_ok=True)
            files.append(path.as_posix())
    except OSError as error:
        raise HTTPException(503, "无法缓存微信图片，请检查磁盘空间和权限。") from error
    return files


def save_images(sheet, images, created):
    for ext, raw in unpack(images):
        path = attachment(sheet, f"{uuid4().hex}.{ext}")
        path.parent.mkdir(exist_ok=True)
        with path.open("xb") as f:
            created.append(path)
            f.write(raw)
    return [p.name for p in created]


def wechat_messages(messages, drops):
    lines, images = [], []
    total = 0
    for item in messages:
        text = item.get("text", "")
        if "file" in item:
            source = Path(item["file"])
            if (str(source) not in drops or not source.is_absolute() or source.drive.startswith("\\\\")
                    or "RWTemp" not in source.parts or "xwechat_files" not in source.parts
                    or source.resolve() != source or source.suffix.lower()[1:] not in TYPES.values()):
                raise HTTPException(422, "微信附件不可用或不是图片，请重新复制图文或直接粘贴截图。")
            total += source.stat().st_size
            if total > LIMIT or len(images) >= 20:
                raise HTTPException(413, "请分批复制，每次最多 20 张、合计 24 MB。")
            encoded = base64.b64encode(source.read_bytes()).decode("ascii")
            mime = "jpeg" if source.suffix.lower() == ".jpg" else source.suffix[1:].lower()
            images.append(f"data:image/{mime};base64,{encoded}")
            text = text.rpartition("\n")[0] + f"\n[图 {len(images)}]"
        elif "[图片]" in text:
            raise HTTPException(422, "微信只提供了图片占位符，请重新复制或粘贴截图。")
        lines.append(text.strip())
    return {"text": "\n\n".join(lines), "images": images}


def wechat_format(cb):
    """Check advertised formats only. Never open or read the clipboard here."""
    messages = cb.RegisterClipboardFormat("x-xwechat-multiselect-copy")
    if cb.IsClipboardFormatAvailable(messages):
        return "messages", messages
    if cb.IsClipboardFormatAvailable(cb.RegisterClipboardFormat("WeChatScreenshotFormat")):
        png = cb.RegisterClipboardFormat("image/png")
        if cb.IsClipboardFormatAvailable(png):
            return "screenshot", png
    return None, None


def wechat_clipboard():
    if os.name != "nt":
        return None
    import win32clipboard as cb
    import pywintypes

    try:
        cb.OpenClipboard()
        try:
            kind, fmt = wechat_format(cb)
            if not kind:
                return None
            raw = cb.GetClipboardData(fmt)
            if kind == "screenshot":
                if len(raw) > LIMIT:
                    raise HTTPException(413, "截图超过 24 MB，请缩小后再粘贴。")
                return {"text": "[图 1]", "images": [
                    "data:image/png;base64," + base64.b64encode(raw).decode("ascii")]}
            drops = cb.GetClipboardData(15) if cb.IsClipboardFormatAvailable(15) else ()
        finally:
            cb.CloseClipboard()
        return wechat_messages(json.loads(raw.rstrip(b"\0")), drops)
    except (pywintypes.error, OSError, ValueError, TypeError, AttributeError) as error:
        raise HTTPException(422, "微信图文读取失败，请重新复制或粘贴聊天截图。") from error
