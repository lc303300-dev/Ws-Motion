"""Publish a verified movie and its report together, without replacing earlier deliveries."""

from pathlib import Path
from uuid import uuid4

from motionforge.io import atomic_json, file_version, publish_with_reports


def next_output(folder, title, suffix):
    number = 0
    while True:
        stem = title if not number else f"{title}({number})"
        path = folder / (stem + suffix)
        report = path.with_suffix(".verify.json")
        if not path.exists() and not path.is_symlink() and (
                suffix.lower() not in (".mp4", ".mov", ".webm") or not (report.exists() or report.is_symlink())):
            return path
        number += 1


def publish_movie(pending: Path, target: Path, inspection: dict):
    """Publish a verified movie and its matching report without overwriting another export."""
    warnings = []
    if not inspection.get("playable", True):
        raise ValueError("导出文件未通过检查，未交付 · " + " · ".join(inspection.get("issues", [])[:3]))
    video = inspection.get("video") or {}
    if target.suffix.lower() == ".mp4":
        if video.get("fastStart") is False:
            raise ValueError("MP4 索引未前置，未交付。")
        if video.get("shortGop") is False:
            raise ValueError("MP4 关键帧间隔过长或首帧不可定位，未交付。")
        if video and (video.get("codec"), video.get("pixelFormat")) != ("h264", "yuv420p"):
            raise ValueError("MP4 编码格式与 H.264 YUV 4:2:0 不符，未交付。")
    if inspection.get("pass") is False:
        target = target.with_name(target.stem + "-待复核" + target.suffix)
        warnings.append("画面质检待复核 · " + " · ".join(inspection.get("issues", [])[:3]))
    alpha = inspection.get("alpha")
    if alpha:
        if not alpha["channel"]:
            raise ValueError("未检测到承诺的 Alpha 通道，未交付透明成片。")
        if not alpha["framesWithTransparency"]:
            warnings.append("所有帧均不透明，请选择要隐藏的底图")
        elif not alpha["max"]:
            warnings.append("所有帧均完全透明，请检查可见图层")
    report = pending.with_name(f".{uuid4().hex}.json")
    stamp = pending.stat()
    inspection["movieFile"] = {"size": stamp.st_size, "mtimeNs": str(stamp.st_mtime_ns),
                               "version": file_version(stamp)}
    try:
        for _ in range(8):
            path = next_output(target.parent, target.stem, target.suffix)
            inspection["path"] = str(path)
            atomic_json(report, inspection)
            try:
                publish_with_reports(pending, path, [(report, path.with_suffix(".verify.json"))])
            except FileExistsError:
                continue
            if path != target:
                warnings.append(f"已保留同名文件，另存为 {path.name}")
            return path, warnings
        raise FileExistsError("保存目录中的同名文件持续变化，请更换导出名称")
    finally:
        report.unlink(missing_ok=True)
