"""Inspect old local video proxies. Explicitly confirm one unchanged plan to clear them."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import time

from motionforge.core.media_video import proxy_target
from motionforge.io import regular_file, file_version
from motionforge.versions import task_projects

TASKS = Path(__file__).resolve().parents[1] / "tasks"
PATTERN = re.compile(r"[a-f0-9]{24}(?:\.mp4|\.alpha\.webm)")
MEDIA = {".mp4", ".m4v", ".mov", ".webm", ".mkv", ".avi", ".mts", ".mxf"}


def eligible(project, source, target, cutoff):
    cache = project / ".cache" / "proxy"
    if (target.parent != cache or not PATTERN.fullmatch(target.name)
            or not source.is_relative_to(project / "assets") or source.suffix.lower() not in MEDIA
            or source.resolve() != source or target.resolve() != target):
        return None
    original, proxy = source.lstat(), target.lstat()
    if (not regular_file(original) or not regular_file(proxy) or proxy.st_nlink != 1
            or not original.st_size or not proxy.st_size or max(proxy.st_mtime, proxy.st_ctime) > cutoff):
        return None
    if proxy_target(source, cache, alpha=target.suffix == ".webm") != target:
        return None
    with source.open("rb") as f:
        if not f.read(1):
            return None
    return file_version(original), file_version(proxy), proxy.st_size


def plan(tasks, cutoff):
    if tasks.resolve() != tasks:
        raise ValueError("任务库不能是链接")
    rows = []
    for key, spec in sorted(task_projects(tasks).items()):
        project = tasks / key / "project"
        cache, assets = project / ".cache" / "proxy", project / "assets"
        if (key.startswith("_") or spec != project / "spec.json" or not cache.is_dir()
                or cache.resolve() != cache or not assets.is_dir() or assets.resolve() != assets):
            continue
        pending = {p for p in cache.iterdir() if PATTERN.fullmatch(p.name)}
        for folder, dirs, files in os.walk(assets, followlinks=False):
            if not pending:
                break
            folder = Path(folder)
            dirs[:] = [d for d in dirs if (folder/d).resolve() == folder/d]
            for name in files:
                source = folder/name
                if source.suffix.lower() not in MEDIA or source.resolve() != source:
                    continue
                try:
                    for alpha in (False, True):
                        target = proxy_target(source, cache, alpha=alpha)
                        if target in pending:
                            check = eligible(project, source, target, cutoff)
                            if check:
                                rows.append((project, source, target, check))
                                pending.remove(target)
                except OSError:
                    continue
    rows.sort(key=lambda r:str(r[2]))
    token = hashlib.sha256(json.dumps(rows, default=str, ensure_ascii=False).encode()).hexdigest()[:24]
    return token, rows


def run(tasks, *, confirm="", days=7):
    if days < 1:
        raise ValueError("至少保留最近一天的预览")
    cutoff = time.time() - days*86400
    token, rows = plan(tasks, cutoff)
    summary = dict(count=len(rows), bytes=sum(r[3][-1] for r in rows), removed=0, removedBytes=0,
                   skipped=0, token=token)
    if not confirm:
        return summary
    if token != confirm or not shutil.which("ffmpeg"):
        raise ValueError("清单已变或缺少 FFmpeg，未清理")
    for project, source, target, check in rows:
        try:
            if (not target.is_relative_to(tasks) or eligible(project, source, target, cutoff) != check):
                summary["skipped"] += 1
                continue
            target.unlink()
            summary["removed"] += 1
            summary["removedBytes"] += check[-1]
        except OSError:
            summary["skipped"] += 1
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=7, help="Keep newer previews (default: 7 days)")
    parser.add_argument("--clear", help="After closing previews, confirm the exact token from a prior scan")
    args = parser.parse_args()
    print(json.dumps(run(TASKS, confirm=args.clear, days=args.days)))
