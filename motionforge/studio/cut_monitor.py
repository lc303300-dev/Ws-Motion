"""Source-aligned grade monitor. The edit is the sole shot list and recipe."""
import hashlib
import tempfile
from collections import OrderedDict
from pathlib import Path
from threading import Lock

import av
import cv2
import skia

from motionforge.core import cut_color
from motionforge.export import cut_fx, cut_finish
from motionforge.grading import bench
from motionforge.renderer.skia_engine import Renderer
from . import cut_live
from .grade import instruments, jpeg, rgb, scope

_lock = Lock()
_frames = OrderedDict()


def first(path):
    with av.open(str(path)) as stream:
        return cut_finish.plates([next(stream.decode(video=0))])[0]


def decode(project, root, layer, frame, fx, edge, live):
    t = frame / project.meta.fps
    asset = project.assets[layer.assetId]
    path = cut_color.original(root, asset)
    cube = cut_color.recipe(project, root, layer, t)
    key = (path, path.stat().st_mtime_ns, project.meta.fps, frame, edge, live,
           layer.model_dump_json(exclude={"finishMix"}),
           hashlib.sha256(cube[0]).digest() if cube else None,
           fx.model_dump_json() if fx else None)
    if key in _frames:
        _frames.move_to_end(key)
        return _frames[key]
    if live:
        try:
            raw,base,neural = cut_live.single(project,root,layer,frame,fx,edge,cube)
            value = raw,base,neural,True
            _frames[key] = value
            if len(_frames)>5:
                _frames.popitem(last=False)
            return value
        except (RuntimeError,OSError,ValueError,cv2.error):
            cut_live.close()
    cache = root / ".cache" / "cut-fx"
    cache.mkdir(parents=True, exist_ok=True)
    capture = []
    with tempfile.TemporaryDirectory(dir=cache) as folder:
        work = Path(folder)
        source, dest = work / "input.mp4", work / "output.mp4"
        dims = cut_fx.write_input(project, root, layer, frame, frame+1, source, edge, None, capture)
        base = first(source)
        neural = None
        if fx:
            if asset.neural:
                raise ValueError("请使用未增强的原片")
            cut_fx.enhance(work, source, dest, fx.settings, fx.amount, dims, 1, None)
            neural = first(dest)
        value = capture[0], base, neural,False
        _frames[key] = value
        if len(_frames) > 5:
            _frames.popitem(last=False)
        return value


def monitor(project, root, layer, frame, ai, edge=1280, live=False):
    t = frame / project.meta.fps
    composite = layer.type == "precomp"
    fx = cut_color.effect(project, "neural", t) if ai and not composite else None
    with _lock:
        use_live = bool(live and fx and fx.settings.passes==1 and cut_live.available())
        if composite:
            # Render the whole timeline twice only when the selected instance
            # has a grade. No source file or DLSS pass exists for a precomp.
            plates = {"base": None}
            if layer.grade and layer.grade.enabled:
                plates = {"raw": None, **plates}
            frames = {"base"}
            has_model = fast = False
        elif layer.type == "image":
            raw, base, enhanced = cut_fx.still_plates(project, root, layer, fx, t, edge)
            plates = {"raw":raw, "base":base}
            if enhanced is not None:
                plates["ai"] = enhanced
            frames = set(plates) - {"raw"}
            has_model, fast = False, use_live
        else:
            raw, base, neural, fast = decode(project, root, layer, frame, fx, edge, use_live)
            frames = {"base":base}
            plates = {"raw":raw, "base":rgb(base)}
            has_model = cut_finish.model_path(root).is_file()
        if layer.type == "video" and neural:
            frames["ai"] = neural
            plates["ai"] = rgb(neural)
            if has_model or layer.finishMix:
                mask = cut_finish.matte(root, base)
                alpha = cv2.resize(mask[..., 0], (base.width, base.height))[..., None] * (0.6 / 255)
                plates["skin"] = (plates["base"]*(1-alpha) + [64,237,195]*alpha).astype("uint8")
                if layer.finishMix:
                    with cut_fx._gpu:
                        frames["final"] = bench.single((base, neural), mask, layer.finishMix)
                    plates["final"] = rgb(frames["final"])
        canvas = project.meta.renderCanvas
        scale = min(1, edge/max(canvas.width,canvas.height))
        images, scopes = {}, {}
        with Renderer(project,root,preview=True) as renderer:
            for key,pixels in plates.items():
                if composite:
                    renderer.ungraded_precomp = layer.id if key == "raw" else None
                    surface, _ = renderer.render(t, scale=scale)
                    view = surface.makeImageSnapshot().toarray(colorType=skia.kBGRA_8888_ColorType,
                                                               alphaType=skia.kOpaque_AlphaType)
                else:
                    view = cut_live.compose(renderer,layer,frame,pixels,scale)
                visible = cv2.cvtColor(view,cv2.COLOR_BGRA2RGB)
                images[key] = jpeg(visible)
                if key in frames:
                    # Chroma subsampling needs even dimensions, including portrait previews.
                    h,w = visible.shape[:2]
                    output = cut_live.plate(cv2.cvtColor(visible[:h-h%2,:w-w%2],cv2.COLOR_RGB2RGBA))
                    scopes[key] = scope(output)
        images.setdefault("raw", images["base"])
        cacheable = bool("ai" in plates and sum(1 for _ in cut_fx.ranges(project, frame, frame+1)) == 1)
        return {"frame":frame, "images":images, "model":has_model, "live":fast, "cacheable":cacheable,
                "scopes":scopes, "instruments":instruments(output.reformat(format="p010le"))}

