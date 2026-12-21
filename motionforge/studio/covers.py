"""Small, on-demand library covers, independent of editor sessions and proxies."""
import io
from collections import OrderedDict
from threading import Lock

import skia
from PIL import Image, ImageOps

from motionforge.renderer.skia_engine import Renderer
from motionforge.schema.project import load_project
from motionforge.versions import delivery_for


EDGE = 640


def stamp(path):
    try:
        stat = path.stat()
        return stat.st_mtime_ns, stat.st_size, stat.st_ino
    except OSError:
        return None


def sample(path, inputs):
    # A work-in-progress task may have sample stills before its first edit.
    folder = delivery_for(path)
    if not folder.is_dir() or folder.resolve() != folder:
        return None
    inputs[folder] = stamp(folder)
    images = (p for p in folder.iterdir() if p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
              and p.is_file() and p.resolve() == p)
    for file in sorted(images, key=lambda p: p.stat().st_mtime_ns, reverse=True):
        try:
            inputs[file] = stamp(file)
            with Image.open(file) as image:
                image.thumbnail((EDGE, EDGE))
                result = io.BytesIO()
                ImageOps.exif_transpose(image).convert("RGB").save(result, "JPEG", quality=86)
                return result.getvalue()
        except OSError:
            continue
    return None


def render_cover(path, inputs):
    project = load_project(path)
    if not project.compositions["main"].layers:
        return sample(path, inputs)
    sources = {a.src for a in project.assets.values() if a.type != "audio"}
    for font in project.fonts.values():
        sources.update(value for value in (font.file, font.subsetFile) if value)
    for source in sources:
        file = path.parent / source
        inputs[file] = stamp(file)
    size = project.meta.renderCanvas
    scale = min(1, EDGE / max(size.width, size.height))
    renderer = Renderer(project, path.parent, preview=True, playback_edge=EDGE)
    try:
        # Avoid a flat fade or a blank gap without scanning the timeline.
        for fraction in (.28, .62, .86):
            surface, _ = renderer.render(project.meta.duration * fraction, scale=scale, alpha=False)
            pixels = surface.makeImageSnapshot().toarray(colorType=skia.kRGBA_8888_ColorType)
            frame = Image.fromarray(pixels).convert("RGB")
            low, high = frame.convert("L").getextrema()
            if high - low > 12:
                break
        result = io.BytesIO()
        frame.save(result, "JPEG", quality=86)
        return result.getvalue()
    finally:
        renderer.close()


class ProjectCovers:
    def __init__(self):
        self.lock = Lock()
        self.cache = OrderedDict()

    def get(self, path):
        # Serialize cold renders to keep thumbnail requests from opening many
        # video decoders at once. Retain only JPEG bytes and file metadata.
        with self.lock:
            cached = self.cache.get(path)
            if cached and all(stamp(p) == previous for p, previous in cached[0].items()):
                self.cache.move_to_end(path)
                return cached[1]
            inputs = {path: stamp(path)}
            data = render_cover(path, inputs)
            if data:
                self.cache[path] = inputs, data
                self.cache.move_to_end(path)
                if len(self.cache) > 96:
                    self.cache.popitem(last=False)
            return data
