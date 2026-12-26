"""Compile independently trimmed and delayed audio tracks for FFmpeg."""

from pathlib import Path

from motionforge.schema.project import Audio, resolve_asset


def audio_args(audio: Audio, assets, root: Path, duration: float, extension: str):
    inputs, filters, outputs = [], [], []
    source_indexes = {}
    for track in audio.tracks:
        if not track.enabled or track.start >= duration:
            continue
        source = resolve_asset(root, assets[track.assetId].src)
        if source not in source_indexes:
            source_indexes[source] = len(source_indexes) + 1
            inputs.extend(("-i", str(source)))
        label = f"a{len(outputs)}"
        i = source_indexes[source]
        filters_for_track = [f"atrim=start={track.mediaStart:.9f}:duration={track.dur:.9f}",
                             "asetpts=PTS-STARTPTS", "aresample=48000",
                             "aformat=channel_layouts=stereo", f"volume={track.gainDb:.6f}dB"]
        if track.fadeIn:
            filters_for_track.append(f"afade=t=in:st=0:d={track.fadeIn:.9f}")
        if track.fadeOut:
            filters_for_track.append(f"afade=t=out:st={track.dur - track.fadeOut:.9f}:d={track.fadeOut:.9f}")
        if track.start:
            filters_for_track.append(f"adelay={round(track.start * 48000)}S:all=1")
        filters.append(f"[{i}:a:0]" + ",".join(filters_for_track) + f"[{label}]")
        outputs.append(f"[{label}]")
    if not outputs:
        return [], ["-an"]
    # Delayed/resampled inputs can carry discontinuous PTS after amix. All
    # timeline offsets are already represented by samples of leading silence.
    filters.append("".join(outputs) + f"amix=inputs={len(outputs)}:normalize=0:dropout_transition=0,"
                   f"apad=whole_dur={duration:.9f},asetpts=N/SR/TB,atrim=duration={duration:.9f}[audio]")
    codec = {".mp4": ["-c:a", "aac", "-b:a", "256k"], ".mov": ["-c:a", "pcm_s24le"],
             ".webm": ["-c:a", "libopus", "-b:a", "192k"]}[extension]
    return inputs, ["-filter_complex", ";".join(filters), "-map", "[audio]", *codec]
