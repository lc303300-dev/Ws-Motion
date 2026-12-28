"""Local task references shared with edits derived from the same project."""
import hashlib
import subprocess
from threading import Lock
from urllib.parse import quote
from uuid import uuid4

import av


VIDEO_TYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime"}
_proxy_lock = Lock()


def folder_for(root):
    return (root.parent if root.name == "project" else root) / "01-ref"


def needs_proxy(file):
    try:
        with av.open(str(file)) as video:
            return video.streams.video[0].name not in {"h264", "vp8", "vp9", "av1"}
    except (OSError, IndexError, ValueError):
        return False


def local_references(sources):
    items, seen = [], set()
    for key, root in sources:
        folder = folder_for(root)
        if not folder.is_dir() or folder.resolve() != folder:
            continue
        for file in sorted(folder.iterdir()):
            if file.suffix.lower() not in VIDEO_TYPES or not file.is_file() or file.resolve() != file:
                continue
            identity = (file.name.casefold(), file.stat().st_size)
            if identity in seen:
                continue
            seen.add(identity)
            url = f"/project-reference/{quote(file.name, safe='')}?project={quote(key, safe='')}"
            preview = {"original": url}
            if needs_proxy(file):
                preview["playback"] = url + "&compatible=true"
            items.append({"title_zh": file.stem, "timing_table": [], "local": True, "preview": preview})
    # A music bed supplied as an MP4 should not displace an explicit reference.
    return sorted(items, key=lambda item: not any(word in item["title_zh"].casefold()
                                                 for word in ("参考", "原片", "reference")))


def compatible_video(source, root):
    """Keep sound and frame timing in the browser copy. Never touch the source."""
    directory = root / ".cache" / "references"
    if directory.resolve() != directory:
        raise ValueError("无效的参考缓存目录")
    stat = source.stat()
    key = hashlib.sha256(f"{source}:{stat.st_size}:{stat.st_mtime_ns}".encode("utf-8")).hexdigest()
    path = directory / (key + ".mp4")
    with _proxy_lock:
        if path.is_file() and path.resolve() == path:
            return path
        directory.mkdir(parents=True, exist_ok=True)
        temporary = directory / f"{uuid4().hex}.tmp.mp4"
        try:
            subprocess.run([
                "ffmpeg", "-nostdin", "-v", "error", "-i", str(source), "-map", "0:v:0", "-map", "0:a:0?",
                "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-fps_mode", "passthrough",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", "-preset", "veryfast", "-threads", "4",
                "-c:a", "aac", "-b:a", "192k", "-g", "12", "-movflags", "+faststart", str(temporary)
            ], check=True, capture_output=True, encoding="utf-8", errors="replace", timeout=600,
               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return path
