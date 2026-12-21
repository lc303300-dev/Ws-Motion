"""Read-only Studio inventory. Only the local GPU acceptance script records success."""
import hashlib
import json
import shutil
import sys
from importlib.util import find_spec

from motionforge.export import dlss5, neural

REPORT = dlss5.INSTALL / "verified.json"


def inventory():
    missing = []
    keys = ["preview-v1"]
    if sys.platform != "win32" or sys.maxsize <= 2**32 or sys.version_info[:2] != (3, 11):
        missing.append("Windows x64 · Python 3.11 x64")
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            missing.append(tool)
    for module in ("moderngl", "scipy", "soundfile"):
        if not find_spec(module):
            missing.append(module)
    try:
        keys.append(dlss5._runtime()[-1])
    except (OSError, ValueError) as exc:
        missing.append(str(exc) if isinstance(exc, ValueError) else "无法读取本地运行库")
    try:
        keys.append(dlss5._digest(dlss5.INSTALL / "preview.exe"))
    except OSError:
        missing.append("剪辑实时预览组件 preview.exe")
    try:
        keys.append(dlss5._digest(neural.executable()))
    except (OSError, ValueError):
        missing.append("Visual Enhancer · VE_CLI.exe")
    return missing, hashlib.sha256("|".join(keys).encode()).hexdigest()


def status():
    missing, key = inventory()
    try:
        report = json.loads(REPORT.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        report = {}
    verified = isinstance(report, dict) and report.get("fingerprint") == key
    return dict(state="missing" if missing else "verified" if verified else "verify",
                missing=missing)
