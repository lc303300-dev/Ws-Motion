"""Identify unchanged, verified Studio movies during this server session."""

import hashlib
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from motionforge.core.cut_color import original
from motionforge.core.font_registry import FontRegistry
from motionforge.core.render_plan import active_layers, audio_tracks, overlaps, timeline_assets
from motionforge.core.timebase import frame_count
from motionforge.io import file_digest, file_version, regular_file
from motionforge.schema.project import resolve_asset
from .patch_plan import PicturePlan


def movie_inputs(project, root, bitrate, frame_range=None):
    """Hash the snapshot, reachable source files, input LUTs and resolved font faces."""
    try:
        fps = project.meta.fps
        span = frame_range or (0, frame_count(project.meta.duration, fps))
        assets = timeline_assets(project, span, include_audio=False)
        media = {key: original(root, asset) if asset.type == "video" else resolve_asset(root, asset.src)
                 for key, asset in assets.items()}
        luts = {asset.inputLut for asset in assets.values() if asset.inputLut}
        luts.update(fx.lut for fx in project.adjustments
                    if fx.kind == "lut" and fx.enabled and fx.amount and fx.lut
                    and overlaps(fx.start, fx.end, fps, span))
        fonts = FontRegistry(project, root)
        faces = {}
        looks = {}
        for layer in active_layers(project, span):
            if layer.grade and layer.grade.enabled and layer.grade.inputLut:
                luts.add(layer.grade.inputLut)
            if layer.type != "text":
                continue
            text = ("".join(row.text for row in layer.source_positions)
                    if layer.source_positions else layer.text)
            selected, _ = fonts.selection(layer.fontId, text, layer.preferFullFont)
            faces[layer.fontId, text, layer.preferFullFont] = selected
            looks.update((("font", face.path), face.path) for face in selected)
        looks.update((("lut", name), resolve_asset(root, name)) for name in luts)
        # A file may back both a video and an audio track. Keep it in the
        # picture signature in that case, even when exporting a silent copy.
        tracks = audio_tracks(project.audio, span[0] / fps, span[1] / fps)
        audio = {key: resolve_asset(root, project.assets[key].src) for key in {t.assetId for t in tracks}}
        audio_only = {key for key, asset in project.assets.items() if asset.type == "audio" and key not in media}
        spec = project.model_dump_json(by_alias=True, exclude={"audio": True, "assets": audio_only})
        settings = hashlib.sha256(spec.encode()).digest(), bitrate, span, faces, media, looks
        sound = hashlib.sha256(project.audio.model_dump_json(by_alias=True).encode()).digest(), audio
        return settings, sound, set(looks.values()).union(media.values()), set(audio.values())
    except (OSError, ValueError, KeyError):
        # Unused assets or fonts may be missing. Let the renderer decide.
        return None


def fingerprints(paths, check_cancel):
    """Hash the files themselves, including replacements that preserve timestamps."""
    paths = tuple(paths)

    def digest(path):
        return path, file_digest(path, check_cancel)

    try:
        if len(paths) < 3:
            return dict(map(digest, paths))
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="media-digest") as pool:
            return dict(pool.map(digest, paths))
    except OSError:
        return None


@dataclass(frozen=True)
class Picture:
    spec: bytes
    bitrate: float
    span: tuple
    faces: dict
    media: dict
    looks: dict
    files: dict


@dataclass(frozen=True)
class MovieKey:
    picture: Picture
    audio: tuple


def movie_key(project, root: Path, bitrate, check_cancel, frame_range=None):
    inputs = movie_inputs(project, root, bitrate, frame_range)
    if inputs is None:
        return None
    settings, sound, paths, audio = inputs
    files = fingerprints(sorted(paths | audio), check_cancel)
    if files is not None:
        return MovieKey(Picture(*settings, {path: files[path] for path in paths}),
                        (sound, {path: files[path] for path in audio}))


@dataclass(frozen=True)
class VerifiedMovie:
    key: MovieKey
    origin: tuple
    name: str
    outputs: dict
    render: dict
    inspection: dict
    plan: PicturePlan | None

    @property
    def path(self):
        return Path(self.render["output"])

    def intact(self, check_cancel):
        try:
            return (all(regular_file(p.lstat()) for p in self.outputs)
                    and self.inspection["movieFile"]["version"] == file_version(self.path.stat())
                    and fingerprints(self.outputs, check_cancel) == self.outputs)
        except OSError:
            return False


class MovieHistory:
    """Bounded, session-only references to deliveries. Never scan the output folder for inputs."""

    def __init__(self):
        self.recent = deque(maxlen=8)

    def remember(self, key, origin, name, path, render, inspection, check_cancel, plan=None):
        outputs = fingerprints((path.with_suffix(".verify.json"),), check_cancel)
        if outputs is not None:
            # capture() hashed the same movie just before its atomic rename.
            outputs[path] = inspection["storyOrigin"]["sha256"]
            self.recent.appendleft(VerifiedMovie(key, origin, name, outputs, render, inspection, plan))

    def patch_source(self, plan, check_cancel):
        """Prefer the smallest redraw. On a tie the most recent delivery wins."""
        compatible = []
        for movie in self.recent:
            span = plan.changes(movie.plan)
            if span:
                compatible.append((movie, span))
        compatible.sort(key=lambda pair: pair[1][1] - pair[1][0])
        return next((pair for pair in compatible if pair[0].intact(check_cancel)), None)

    def find(self, key, origin, name, path, check_cancel):
        """Return an exact delivery first, then a verified MP4 with the same picture."""
        # Repeating the last request for this name can return the file itself.
        # Rolling settings back must create a new delivery, not jump backwards
        # in the user's history, even if its picture can be copied verbatim.
        seen_name = False
        picture = []
        for movie in self.recent:
            if movie.path.suffix != path.suffix:
                continue
            same_name = movie.name == name and movie.path.parent == path.parent
            latest = same_name and not seen_name
            seen_name |= same_name
            if movie.key.picture != key.picture:
                continue
            if latest and movie.key == key and movie.origin == origin:
                if movie.intact(check_cancel):
                    return movie, None
            elif path.suffix == ".mp4":
                picture.append(movie)
        return None, next((m for m in picture if m.intact(check_cancel)), None)
