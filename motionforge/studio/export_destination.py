"""Resolve Studio output names independently of the source project."""
import re
import subprocess
import sys
from pathlib import Path

from motionforge.versions import delivery_for

INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
DEVICE = re.compile(r"^(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\..*)?$", re.I)
DEFAULT_PREFIX = "奕尚影像丨"


def export_name(title, kind=None):
    name = title.strip().rstrip(". ")
    if kind:
        suffix = "." + {"jianying": "zip", "bundle_full": "zip", "bundle_light": "zip", "premiere": "xml", "ae": "aep"}.get(kind, kind)
        if name.lower().endswith(suffix):
            name = name[:-len(suffix)].rstrip(". ")
        if not name or name.startswith(".") or INVALID.search(name) or DEVICE.fullmatch(name):
            raise ValueError("请填写有效的文件名称，不要包含路径或系统保留字符")
        return name
    name = INVALID.sub("_", name).lstrip(". ")
    if name.startswith(DEFAULT_PREFIX):
        name = name[len(DEFAULT_PREFIX):].lstrip(". ")
    base = name[:120 - len(DEFAULT_PREFIX)].rstrip(". ") or "未命名工程"
    if DEVICE.fullmatch(base):
        base = "项目-" + base
    return DEFAULT_PREFIX + base


def destination(spec, directory, approved, tasks):
    default = delivery_for(spec).resolve()
    if not directory:
        return default
    folder = Path(directory).resolve()
    if folder == default:
        return default
    if folder not in approved and not folder.is_relative_to(tasks.resolve()):
        raise ValueError("请通过文件夹按钮选择导出位置")
    if not folder.is_dir():
        raise ValueError("保存目录不存在，请重新选择")
    return folder


def next_output(folder, title, suffix):
    number = 0
    while True:
        stem = title if not number else f"{title}({number})"
        path = folder / (stem + suffix)
        if not path.exists() and not path.is_symlink() and (
                suffix not in (".mp4", ".mov") or not path.with_suffix(".verify.json").exists()):
            return path
        number += 1


def pick_folder(initial):
    # Keep Tk and its event loop on an isolated main thread.
    result = subprocess.run([sys.executable, "-I", "-X", "utf8", "-c",
        "import sys, tkinter as tk; from tkinter import filedialog; "
        "root=tk.Tk(); root.withdraw(); root.attributes('-topmost',True); "
        "print(filedialog.askdirectory(parent=root,initialdir=sys.argv[1],"
        "title='选择导出位置',mustexist=True) or ''); root.destroy()", str(initial)],
        capture_output=True, encoding="utf-8", errors="replace")
    if result.returncode:
        raise ValueError("无法打开系统文件夹选择器，请在本机桌面启动 Studio")
    return result.stdout.strip()
