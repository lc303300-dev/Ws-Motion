"""Live host policy. No socket, host launch or OSC import on the offline path."""

import os
import stat
from pathlib import Path

MAJOR = 12
TARGET = f"Ableton Live {MAJOR} Suite"
MANUAL = f"https://www.ableton.com/en/live-manual/{MAJOR}/managing-files-and-sets/"


SWITCH = Path(__file__).resolve().parents[3] / ".motionforge/apps/ableton"


def enabled():
    try:
        info = SWITCH.lstat()
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def require_enabled():
    if not enabled():
        raise ValueError("请先在 Studio 设置 → 本机应用中开启 Ableton Live。")


def installation():
    result = {"target": TARGET, "major": MAJOR}
    if not enabled():
        return dict(result, enabled=False)
    if os.name == "nt":
        path = (
            Path(os.environ.get("PROGRAMDATA", "C:/ProgramData"))
            / "Ableton"
            / f"Live {MAJOR} Suite"
            / "Program"
            / f"{TARGET}.exe"
        )
        result.update(default_executable=str(path), found_at_default_path=path.is_file())
    return result


def require_host(status):
    version = status.get("version") if isinstance(status, dict) else None
    if not isinstance(version, (tuple, list)) or len(version) < 2 or version[0] != MAJOR:
        raise ValueError(f"WsMusic requires {TARGET}. Unexpected host version {version!r}.")
    if status.get("protocol") != 2:
        raise ValueError("Unsupported WsMusicOSC protocol. Check the Live 12 control surface.")
    return status
