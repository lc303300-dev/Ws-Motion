"""Lightweight Studio paths and desktop checks shared by CLI and MCP clients."""
import sys
from pathlib import Path

TASKS = Path(__file__).resolve().parents[2] / "tasks"


def tasks_root():
    """Respect an embedded Studio's task root without importing its render stack."""
    return getattr(sys.modules.get("motionforge.studio.server"), "TASKS", TASKS)


def is_isolated_desktop():
    if sys.platform != "win32":
        return False
    import ctypes

    class _StartupInfo(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_uint32), ("lpReserved", ctypes.c_wchar_p),
            ("lpDesktop", ctypes.c_wchar_p), ("lpTitle", ctypes.c_wchar_p),
            ("dwX", ctypes.c_uint32), ("dwY", ctypes.c_uint32),
            ("dwXSize", ctypes.c_uint32), ("dwYSize", ctypes.c_uint32),
            ("dwXCountChars", ctypes.c_uint32), ("dwYCountChars", ctypes.c_uint32),
            ("dwFillAttribute", ctypes.c_uint32), ("dwFlags", ctypes.c_uint32),
            ("wShowWindow", ctypes.c_uint16), ("cbReserved2", ctypes.c_uint16),
            ("lpReserved2", ctypes.c_void_p), ("hStdInput", ctypes.c_void_p),
            ("hStdOutput", ctypes.c_void_p), ("hStdError", ctypes.c_void_p),
        ]

    info = _StartupInfo()
    info.cb = ctypes.sizeof(info)
    ctypes.windll.kernel32.GetStartupInfoW(ctypes.byref(info))
    return bool(info.lpDesktop and info.lpDesktop.lower().startswith("exebox-"))
