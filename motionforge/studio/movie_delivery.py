"""Stage, validate and publish one Studio movie on the export worker."""

import shutil
import tempfile
import time
from pathlib import Path

from motionforge.export.delivery import next_output, publish_movie
from motionforge.export.ffmpeg_pipe import render_project
from motionforge.export.movie_range import mute
from motionforge.export.remix import remix
from motionforge.export.splice import splice
from motionforge.export.verify import refresh_audio_delivery, verify
from motionforge.studio.movie_cache import movie_key
from motionforge.studio.patch_plan import picture_plan
from motionforge.studio.story_trace import capture


def _patch(project, root, pending, bitrate, plan, base, report, cancel):
    previous, span = base
    # Do not consume the space needed for an ordinary single-file render.
    if shutil.disk_usage(pending.parent).free < previous.path.stat().st_size * 4:
        return None
    started = time.monotonic()
    with tempfile.TemporaryDirectory(dir=pending.parent) as work:
        patch = Path(work) / "patch.mp4"
        joined = Path(work) / "video.mp4"
        report("patching")
        update = render_project(mute(project), root, patch, bitrate_mbps=bitrate, check_cancel=cancel,
                                frame_range=span, progress=lambda n, total: report("patching", n, total))
        report("assembling")
        splice(previous.path, patch, joined, span, plan.frames, plan.group, cancel)
        if not previous.intact(cancel):
            return None
        result = remix(project, root, joined, pending, None, cancel)
        result.pop("videoReused")
        result.update(encoder=update["encoder"], encoderFallback=update["encoderFallback"],
                      redrawn={"firstFrame": span[0], "lastFrame": span[1] - 1},
                      copiedFrames=plan.frames - (span[1] - span[0]),
                      seconds=round(time.monotonic() - started, 3))
        return result


def _render(project, root, pending, frame_range, bitrate, picture, plan, base, report, cancel, resume_mib=0):
    if base:
        try:
            result = _patch(project, root, pending, bitrate, plan, base, report, cancel)
            if result:
                return result
        except (OSError, RuntimeError, ValueError, IndexError, ArithmeticError, StopIteration):
            # Different reorder delay, parameter sets or IDR grid require a
            # clean full encode. No partially spliced stream may be published.
            cancel()
        pending.unlink(missing_ok=True)
    if picture:
        report("remixing")
        try:
            result = remix(project, root, picture.path, pending, frame_range, cancel)
            if picture.intact(cancel):
                return result
        except (OSError, RuntimeError):
            # A previously delivered file can be moved or replaced while FFmpeg
            # is reading it. Fall back to the original project, never its partial copy.
            cancel()
        pending.unlink(missing_ok=True)
    report("rendering")
    return render_project(project, root, pending, bitrate_mbps=bitrate, check_cancel=cancel,
                          **({"resume_mib": resume_mib} if resume_mib else {}),
                          frame_range=frame_range,
                          progress=lambda n, total: report("rendering", n, total) if n < total
                          else report("finalizing"))


def _music_batch(variants, root, origin, pending, first, inspection, frame_range, report, cancel):
    """Keep the verified first picture private until every requested mix passes QC."""
    staged = []
    for index, (title, mix) in enumerate(variants):
        cancel()
        if index == 0:
            file, render, check = pending, first, inspection
        else:
            file = pending.parent / f".mix-{index}.mp4"
            report("remixing")
            render = remix(mix, root, pending, file, frame_range, cancel)
            report("verifying")
            check = verify(file, mix, frame_range=frame_range, expect_silent=not mix.audio.tracks,
                           progress=lambda n, total: report("verifying", index * total + n, len(variants) * total))
        if not check["pass"]:
            raise ValueError(f"「{title}」质检未通过，整批未交付 · " + " · ".join(check["issues"][:3]))
        check["storyOrigin"] = capture(mix, *origin, file, check, cancel)
        check["bgm"] = [dict(track.model_dump(), src=mix.assets[track.assetId].src)
                        for track in mix.audio.tracks if track.group == "BGM" and track.enabled]
        staged.append((title, file, render, check))
    return staged


def deliver_movie(item, project, job, folder, name, bitrate, frame_range, report, cancel, begin_publish,
                  *, variants=None):
    started = time.monotonic()
    kind = job["format"]
    path = next_output(folder, name, "." + kind) if name else folder / f"studio.{kind}"
    path.parent.mkdir(parents=True, exist_ok=True)
    origin = job["projectId"], job["revision"], job["sourceFingerprint"]
    history = item.verified_movies
    key = movie_key(project, item.root, bitrate, cancel, frame_range)
    # External neural model state is not represented in the project snapshot.
    reusable = key is not None and not any(
        fx.kind == "neural" and fx.enabled and fx.amount for fx in project.adjustments)
    picture = plan = base = None
    if reusable:
        cached, picture = history.find(key, origin, name, path, cancel)
        if cached and variants:
            # A matching first mix says nothing about the rest of this batch.
            picture = cached
        elif cached:
            refresh_audio_delivery(cached.path, cached.inspection, cancel)
            begin_publish()
            result = {**cached.render, "reused": True, "seconds": round(time.monotonic() - started, 3)}
            return dict(status="done", progress=1, render=result, verification=cached.inspection,
                        warning="工程、素材和成片均未变化，已复用上次通过质检的文件。")
        if kind == "mp4" and frame_range is None:
            plan = picture_plan(project, key.picture)
            if plan and not picture:
                base = history.patch_source(plan, cancel)

    with tempfile.TemporaryDirectory(prefix=".studio-export-", dir=path.parent) as directory:
        pending = Path(directory) / path.name
        while True:
            result = _render(project, item.root, pending, frame_range, bitrate, picture, plan, base, report, cancel,
                             **({"resume_mib": job["resumeMiB"]} if job.get("resumeMiB") else {}))
            report("verifying")
            inspection = verify(pending, project, frame_range=frame_range, expect_silent=not project.audio.tracks,
                                progress=lambda n, total: report("verifying", n, total * (len(variants) if variants else 1)))
            if inspection["pass"] or not (result.get("copiedFrames") or result.get("videoReused")):
                break
            # A failed fast path gets one fresh encode with the same snapshot.
            picture = base = None
            pending.unlink(missing_ok=True)
        if not inspection["playable"]:
            inspection.pop("path", None)
            return dict(status="failed", progress=1, verification=inspection,
                        error="导出未通过检查，未交付 · " + " · ".join(inspection["issues"][:3]))
        if variants:
            staged = _music_batch(variants, item.root, origin, pending, result, inspection, frame_range, report, cancel)
        else:
            inspection["storyOrigin"] = capture(project, *origin, pending, inspection, cancel)
            staged = [(name, pending, result, inspection)]
        if key is not None and key != movie_key(project, item.root, bitrate, cancel, frame_range):
            raise ValueError("导出期间原片、字体或调色文件已变化，未交付混用不同素材的成片。")
        begin_publish()
        warnings, outputs = [], []
        for title, file, render, check in staged:
            target = next_output(folder, title, "." + kind) if title else path
            output, notes = publish_movie(file, target, check)
            render["output"] = str(output)
            warnings.extend(notes)
            if variants:
                render = dict(render, audioDelivery=check.get("audio", {}).get("delivery"))
            outputs.append(render)
        if reusable and inspection["pass"] and not warnings:
            history.remember(key, origin, name, Path(result["output"]), result, inspection, cancel, plan)
        if variants:
            result = dict(result, variants=outputs, seconds=round(time.monotonic() - started, 3))
    return dict(status="done" if inspection["pass"] else "failed", progress=1,
                render=result, verification=inspection, warning=" · ".join(warnings) or None)
