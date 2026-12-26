"""Local review attachments. Clipboard paths never come from HTTP parameters."""

import base64
import hashlib
import io
import json
import os
import re
import shutil
import threading
import time
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException
from PIL import Image


LIMIT = 24 * 1024 * 1024
TYPES = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}
VIDEO_TYPES = {".mp4", ".mov", ".m4v", ".webm"}
DOCUMENT_TYPES = {".pdf", ".docx", ".xlsx", ".pptx", ".doc", ".xls", ".ppt", ".txt", ".md", ".csv", ".rtf"}
_tickets = {}
_lock = threading.Lock()


def video_ticket(path):
    """Keep paths server-side. Only explicitly selected videos are cached."""
    stat = path.stat()
    if not 0 < stat.st_size <= 512 * 1024 ** 2:
        raise ValueError("video size")
    with path.open("rb") as stream:
        header = stream.read(12)
    if not (header[4:8] == b"ftyp" if path.suffix.lower() != ".webm" else header.startswith(b"\x1aE\xdf\xa3")):
        raise ValueError("video format")
    return issue_ticket(path, stat)


def issue_ticket(path, stat):
    ticket = uuid4().hex
    with _lock:
        while len(_tickets) >= 128:
            _tickets.pop(next(iter(_tickets)))
        _tickets[ticket] = (path, stat.st_size, stat.st_mtime_ns, time.monotonic())
    return ticket


def ticket_source(ticket, allowed):
    with _lock:
        entry = _tickets.get(ticket)
    if entry:
        path, size, stamp, created = entry
        try:
            stat = path.stat()
            if (path.suffix.lower() in allowed and time.monotonic() - created < 3600 and path.resolve() == path
                    and (size, stamp) == (stat.st_size, stat.st_mtime_ns)):
                return path
        except OSError:
            pass
    raise HTTPException(410, "微信附件已过期或文件已变动，请重新复制。")


def clipboard_attachments(tasks, tickets, allowed):
    folder = tasks / "_cache" / "wechat"
    if folder.resolve() != folder or len(tickets) > 20:
        raise HTTPException(422, "无效缓存目录或附件数量超过 20 条。")
    sources = [ticket_source(ticket, allowed) for ticket in tickets]
    files = []
    try:
        for source in sources:
            folder.mkdir(parents=True, exist_ok=True)
            tmp = folder / f"{uuid4().hex}.tmp"
            try:
                shutil.copyfile(source, tmp)
                with tmp.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                path = folder / (digest + source.suffix.lower())
                if path.resolve() != path:
                    raise HTTPException(403, "无效的附件缓存路径。")
                tmp.replace(path)
                files.append(path.as_posix())
            finally:
                tmp.unlink(missing_ok=True)
    except OSError as error:
        raise HTTPException(503, "微信附件缓存失败，请检查源文件和磁盘空间。") from error
    return files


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


def media_path(sheet, name):
    path = sheet.parent / (sheet.name + ".media") / name
    if (not re.fullmatch(r"[a-f0-9]{32}\.[a-z0-9]+", name)
            or path.suffix not in VIDEO_TYPES | DOCUMENT_TYPES or path.resolve() != path):
        raise HTTPException(403, "无效的审阅附件。")
    return path


def save_media(sheet, tickets, created, *, video):
    names = []
    for ticket in tickets:
        source = ticket_source(ticket, VIDEO_TYPES if video else DOCUMENT_TYPES)
        dest = media_path(sheet, uuid4().hex + source.suffix.lower())
        dest.parent.mkdir(parents=True, exist_ok=True)
        created.append(dest)
        shutil.copyfile(source, dest)
        names.append(dest.name)
    return names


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
    lines, images, videos, documents = [], [], [], []
    total = 0
    for item in messages:
        text = item.get("text", "").replace("\r", "")
        if item.get("file"):
            prefix = text.rpartition("\n")[0]
            source = Path(item["file"])
            try:
                if (str(source) not in drops or not source.is_absolute() or source.drive.startswith("\\\\")
                        or "RWTemp" not in source.parts or "xwechat_files" not in source.parts
                        or source.resolve() != source):
                    raise ValueError
                ext = source.suffix.lower()
                if ext in DOCUMENT_TYPES:
                    stat = source.stat()
                    if not 0 < stat.st_size <= 128 * 1024 ** 2:
                        raise ValueError
                    name = text.split("\n")[-1].removeprefix("[文件]").strip()
                    if not name.lower().endswith(ext):
                        name = source.name
                    documents.append({"ticket": issue_ticket(source, stat), "name": Path(name).name,
                                      "size": stat.st_size, "type": ext[1:]})
                    text = f"{prefix}\n[文档 {len(documents)}]"
                elif ext in VIDEO_TYPES:
                    videos.append(video_ticket(source))
                    text = f"{prefix}\n[视频 {len(videos)}]"
                elif ext[1:] in (*TYPES.values(), "jpeg"):
                    size = source.stat().st_size
                    if total + size > LIMIT or len(images) >= 20:
                        raise ValueError
                    total += size
                    encoded = base64.b64encode(source.read_bytes()).decode("ascii")
                    mime = "jpeg" if ext == ".jpg" else ext[1:]
                    images.append(f"data:image/{mime};base64,{encoded}")
                    text = f"{prefix}\n[图 {len(images)}]"
                else:
                    raise ValueError
            except (OSError, ValueError):
                label = "视频" if source.suffix.lower() in VIDEO_TYPES else "附件"
                text = f"{prefix}\n[{label}未附带，请重新复制或补发]"
        else:
            text = re.sub(r"(?m)^\[(图片|视频|文件)\].*$", r"[\1未附带，请重新复制或补发]", text)
        lines.append(text.strip())
    result = {"text": "\n\n".join(lines), "images": images}
    if documents:
        result["documents"] = documents
    if videos:
        result["videos"] = videos
    return result


def wechat_owner(cb):
    import win32api
    import win32process
    import pywintypes

    try:
        hwnd = cb.GetClipboardOwner()
        if not hwnd:
            return False
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        handle = win32api.OpenProcess(0x0410, False, pid)
        try:
            return Path(win32process.GetModuleFileNameEx(handle, 0)).name.lower() in {"weixin.exe", "wechat.exe"}
        finally:
            handle.Close()
    except pywintypes.error:
        return False


def plain_feedback(text):
    text = text.replace("\r", "").strip()
    if not text or text.startswith(("Motion 微信反馈 ·", "Motion 审阅意见 ·")):
        return None
    if (re.match(r"^[^\n]+\n\d{4}年\d{1,2}月\d{1,2}日[ \t]+\d{1,2}:\d{2}(?::\d{2})?\n", text)
            or re.match(r"^\[(视频号|文件|链接|小程序|公众号|视频|文章|小红书|B站|哔哩哔哩|抖音|快手)\]", text)
            or re.search(r"https?://(?:[\w-]+\.)*(?:xiaohongshu\.com|xhslink\.com|bilibili\.com|b23\.tv|"
                         r"weixin\.qq\.com|douyin\.com|kuaishou\.com|weibo\.com|weibo\.cn|v\.qq\.com)(?=[/?#\s]|$)", text, re.I)):
        return wechat_messages([{"text": text}], ())
    return None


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
                drops = cb.GetClipboardData(15) if cb.IsClipboardFormatAvailable(15) and wechat_owner(cb) else ()
                if not drops:
                    return plain_feedback(cb.GetClipboardData(13)) if cb.IsClipboardFormatAvailable(13) else None
                entries = [{"file": path} for path in drops]
            else:
                raw = cb.GetClipboardData(fmt)
            if kind == "screenshot":
                if len(raw) > LIMIT:
                    raise HTTPException(413, "截图超过 24 MB，请缩小后再粘贴。")
                return {"text": "[图 1]", "images": [
                    "data:image/png;base64," + base64.b64encode(raw).decode("ascii")]}
            fallback = cb.GetClipboardData(13) if cb.IsClipboardFormatAvailable(13) else ""
            drops = cb.GetClipboardData(15) if cb.IsClipboardFormatAvailable(15) else ()
        finally:
            cb.CloseClipboard()
        if not kind:
            return wechat_messages(entries, drops)
        try:
            entries = json.loads(raw.rstrip(b"\0"))
            if entries and isinstance(entries, list):
                return {**wechat_messages(entries, drops), "multiselect": True}
        except (TypeError, ValueError, AttributeError):
            pass
        return plain_feedback(fallback)
    except (pywintypes.error, OSError, ValueError, TypeError, AttributeError) as error:
        raise HTTPException(422, "微信图文读取失败，请重新复制或粘贴聊天截图。") from error
