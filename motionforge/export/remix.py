"""Copy an already verified Studio H.264 stream into a private staging file."""

import time

from motionforge.core.timebase import frame_count
from motionforge.export.audio_mix import prepared_audio
from motionforge.export.process import run_checked


def remix(project, root, source, pending, frame_range, check_cancel):
    """Keep the full video clock, replacing all audio from the current snapshot."""
    started = time.monotonic()
    fps = project.meta.fps
    canvas = project.meta.renderCanvas
    first, stop = frame_range or (0, frame_count(project.meta.duration, fps))
    with prepared_audio(project.audio, project.assets, root, stop / fps, ".mp4", pending.parent,
                        cancel=check_cancel, start=first / fps, project=project) as (inputs, mix):
        run_checked(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-xerror", "-n",
                     "-i", source, *inputs, "-map", "0:v:0", "-c:v", "copy", *mix,
                     "-map_metadata", "-1", "-movflags", "+faststart", pending],
                    check_cancel, pending.parent)
    return {"output": str(pending), "width": canvas.width, "height": canvas.height, "fps": fps,
            "frames": stop - first, "alpha": False, "audio": bool(inputs), "videoReused": True,
            "encoder": "copy", "encoderFallback": False, "seconds": round(time.monotonic() - started, 3)}
