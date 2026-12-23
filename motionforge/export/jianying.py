"""Stage a new, linked-media Jianying draft for a reviewed interview cut.

Never open or write a user's existing draft or the application index here.
"""
import hashlib
import json
import re
import time
import uuid
from pathlib import Path

import skia

from motionforge.export.interview import captions
from motionforge.io import atomic_json
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema import load_project
from motionforge.schema.project import resolve_asset
from motionforge.versions import delivery_for, version_name
from motionforge.core import cut_color
from motionforge.export.native_grade import attach_grades, bind_local_luts, register_sources, check_editable


def us(t):
    return round(t * 1_000_000)


def placement(layer, width, height):
    """Convert design-canvas anchors to Jianying's centre-relative half-canvas units."""
    tr = layer.transform
    if (layer.parent or layer.baseMatrix or layer.blend != "normal" or layer.effects or layer.masks
            or tr.skew != 0 or tr.rotation != 0 or tr.opacity != 100
            or not isinstance(tr.scale, tuple) or not isinstance(tr.anchor, tuple)
            or not all(isinstance(v, (float, int)) for v in (tr.x, tr.y))
            or layer.width != width or layer.height != height or layer.fit != "cover"):
        raise ValueError(f"{layer.id} 仅支持等比例静态全幅视频，请先合成复杂变换")
    sx, sy = (v / 100 for v in tr.scale)
    if sx != sy or sx <= 0:
        raise ValueError(f"{layer.id} 不支持非等比或反向缩放")
    x = tr.x + sx * (width / 2 - tr.anchor[0])
    y = tr.y + sy * (height / 2 - tr.anchor[1])
    return dict(scale_x=sx, scale_y=sy, transform_x=2*x/width-1, transform_y=1-2*y/height)


def _card(project, root, layers, t, dest):
    copy = project.model_copy(deep=True)
    copy.compositions["main"].layers = layers
    with Renderer(copy, root) as renderer:
        surface, _ = renderer.render(t, alpha=True)
        surface.makeImageSnapshot().save(str(dest))


def subtitle_size(font_size, height):
    # Jianying 12 desktop renders size 5 at about 5% of the picture height.
    return max(5, round(100 * font_size / height))


def install_new(source, library):
    """Copy only this new draft. The app discovers it on launch and owns the index."""
    library = library.resolve(strict=True)
    source = source.resolve(strict=True)
    receipt = json.loads((source.parent / "verified.json").read_text(encoding="utf-8"))
    meta = json.loads((source / "draft_meta_info.json").read_text(encoding="utf-8"))
    if (not receipt["verified"] or Path(receipt["folder"]) != source
            or receipt["id"] != meta["draft_id"] or meta["draft_name"] != source.name):
        raise ValueError("草稿回读记录不符")
    dest = library / source.name
    meta.update(draft_root_path=library.as_posix(), draft_fold_path=dest.as_posix())
    content = (source / "draft_content.json").read_bytes()
    cover = (source / "draft_cover.jpg").read_bytes()
    if hashlib.sha256(content).hexdigest() != receipt["contentSha256"]:
        raise ValueError("草稿内容已经变更")
    data = json.loads(content)
    if bind_local_luts(data):
        content = json.dumps(data, ensure_ascii=False).encode("utf-8")
    dest.mkdir(exist_ok=False)
    for filename, payload in (("draft_content.json", content), ("draft_cover.jpg", cover),
                              ("draft_meta_info.json", json.dumps(meta, ensure_ascii=False).encode("utf-8"))):
        with (dest / filename).open("xb") as f:
            f.write(payload)
    return dest


def verify_draft(data, expected, duration):
    """Read back targets, trims, asset references and caption text after serialization."""
    if data["duration"] != us(duration) or len(data["tracks"]) != len(expected):
        raise ValueError("草稿总长或轨道数量不符")
    for track, (kind, specs) in zip(data["tracks"], expected):
        if track["type"] != kind or len(track["segments"]) != len(specs):
            raise ValueError(f"轨道类型或段数不符 {kind}")
        materials = {m["id"]: m for m in data["materials"][kind+"s"]}
        last = 0
        for segment, (start, length, source, value) in zip(track["segments"], specs):
            target = segment["target_timerange"]
            if (target["start"], target["duration"]) != (start, length) or start < last or length <= 0:
                raise ValueError(f"时间线不符 {start}")
            last = start + length
            if last > us(duration):
                raise ValueError("时间线越界")
            material = materials[segment["material_id"]]
            if kind == "text":
                if json.loads(material["content"])["text"] != value:
                    raise ValueError(f"字幕不符 {start}")
            else:
                trim = segment["source_timerange"]
                speed = segment.get("speed", 1)
                if (trim["start"], trim["duration"]) != (source, round(length*speed)):
                    raise ValueError(f"源入出点不符 {start}")
                if not Path(material["path"]).samefile(value):
                    raise ValueError(f"素材引用不符 {start}")


def verify_finished_tracks(data, shots, project, root):
    """The normal handoff uses each chosen picture once. Only cards can overlay it."""
    videos = {m["id"]: Path(m["path"]) for m in data["materials"]["videos"]}
    tracks = data["tracks"]
    main = tracks[0]["segments"]
    if tracks[0]["type"] != "video" or len(main) < len(shots):
        raise ValueError("主画面轨缺少成片镜头")
    if any(data["materials"].get(k) for k in ("effects", "filters", "adjusts")):
        raise ValueError("成片交接不应附加调节或滤镜")
    neural = 0
    for layer, seg in zip(shots, main):
        asset = project.assets[layer.assetId]
        path = resolve_asset(root, asset.src)
        if (not path.samefile(videos[seg["material_id"]]) or seg["volume"] != 0
                or seg["clip"]["alpha"] != 1):
            raise ValueError(f"{layer.id} 应使用已选成片素材，全不透明且静音")
        if asset.neural:
            source = project.assets.get(asset.neural.sourceId)
            if not source or source.neural or resolve_asset(root, source.src).samefile(path):
                raise ValueError(f"{layer.id} 的神经素材应关联独立的增强前底片")
            neural += 1
    cards = main[len(shots):] + [s for t in tracks[1:] if t["type"] == "video"
                                for s in t["segments"]]
    if any(videos[s["material_id"]].suffix.lower() != ".png" for s in cards):
        raise ValueError("成片主轨以外只允许图文静帧和落版")
    return neural


def verify_neural_tracks(data, opacity):
    """Catch shifts in the packaged comparison, even if both tracks play in isolation."""
    base, neural = data["tracks"][:2]
    lower = {s["target_timerange"]["start"]: s for s in base["segments"]}
    for upper in neural["segments"]:
        t = upper["target_timerange"]["start"]
        bottom = lower.get(t)
        if not bottom or any(upper[k] != bottom[k] for k in ("source_timerange", "target_timerange")):
            raise ValueError(f"增强层和调色底片时间码错位 {t}")
        if (bottom["clip"].get("alpha") != 1 or upper["clip"] != dict(bottom["clip"], alpha=opacity)
                or bottom["volume"] != 0 or upper["volume"] != 0):
            raise ValueError(f"增强层透明度、几何变换或静音状态不符 {t}")


def plate_pair(project, root, key, fps, cache):
    """A/B needs two versions of exactly the same stored frame sequence."""
    import av

    asset = project.assets[key]
    if not asset.neural:
        return key
    base = asset.neural.sourceId
    if base == key or base not in project.assets or project.assets[base].neural:
        raise ValueError(f"{key} 缺少增强前的调色底片")
    for k in (base, key):
        if k in cache:
            continue
        with av.open(str(resolve_asset(root, project.assets[k].src))) as media:
            if not media.streams.video:
                raise ValueError(f"{k} 素材中缺少视频轨")
            stream = media.streams.video[0]
            if not stream.frames or stream.average_rate != fps or stream.start_time not in (0, None):
                raise ValueError(f"{k} 需要从零开始、帧率一致且帧数已知的素材")
            cache[k] = (stream.frames, stream.width, stream.height, stream.color_range,
                        stream.colorspace, stream.color_primaries, stream.color_trc)
    if cache[base] != cache[key]:
        raise ValueError(f"{key} 增强前后尺寸、帧数或色彩标记不同")
    return base


def create_draft(path: Path, *, neural_percent=None, snapshot=None, delivery=None):
    try:
        import pyJianYingDraft as jy
    except ImportError as exc:
        raise RuntimeError("请先在工作区虚拟环境安装 pyJianYingDraft==0.3.1") from exc
    project = snapshot if snapshot is not None else load_project(path)
    comp = project.compositions["main"]
    check_editable(project)
    native = bool(project.adjustments or any(a.sourceKey or a.inputLut for a in project.assets.values())
                  or any(l.grade or l.playbackRate != 1 for l in comp.layers if l.type=="video"))
    duration = project.meta.duration
    canvas = project.meta.renderCanvas
    fps = int(project.meta.fps)
    if fps != project.meta.fps or abs(canvas.width / canvas.height - comp.width / comp.height) > .002:
        raise ValueError("此草稿接口要求整数帧率及等比例画布")
    layers = [l for l in comp.layers if l.enabled]
    shots = sorted((l for l in layers if l.type == "video"), key=lambda l: l.start)
    if not shots:
        raise ValueError("主画面需要至少一段视频")
    lines = sorted((l for l in layers if captions(l)), key=lambda l: l.start)
    end = shots[-1].out or duration
    pair_cache = {}
    bases = {}
    if neural_percent is not None:
        if not 0 <= neural_percent <= 100:
            raise ValueError("神经层不透明度必须在 0 到 100 之间")
        for shot in shots:
            k = shot.assetId
            bases[k] = plate_pair(project, path.parent, k, fps, pair_cache)
        if not any(k != v for k, v in bases.items()):
            raise ValueError("本版没有带 sourceId 的神经增强素材")
    code = uuid.uuid4().hex[:8]
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", project.meta.title)[:28]
    name = f"{name} - {version_name(path) or '主版'} - {code}"
    package = (delivery or delivery_for(path)) / "jianying" / code
    cards = package / "graphics"
    cards.mkdir(parents=True, exist_ok=False)
    folder = package / name
    draft = jy.DraftFolder(str(package)).create_draft(name, canvas.width, canvas.height, fps,
                                                       maintrack_adsorb=False)
    draft_id = str(uuid.uuid4()).upper()
    draft.content["id"] = draft_id
    draft.content["name"] = name
    expected = []

    def track(kind, title):
        ref = draft.append_track(jy.TrackSpec(jy.TrackType[kind], name=title))
        specs = []
        expected.append((kind, specs))

        def put(seg, target, value, source=0):
            draft.add_segment(seg, ref)
            specs.append((target.start, target.duration, source, value))
        return put

    def span(lo, hi):
        return jy.Timerange(us(lo), us(hi) - us(lo))

    put = track("video", "调色底片" if bases else "访谈与走访")
    videos = {}

    def add_shot(layer, key, target_track, alpha):
        if key not in videos:
            asset = cut_color.original(path.parent, project.assets[key])
            origin = project.assets[key].neural
            videos[key] = jy.VideoMaterial(str(asset), material_name=origin.sourceId if origin else asset.name)
        media = videos[key]
        asset = Path(media.path)
        if abs(media.width/media.height - comp.width/comp.height) > .002:
            raise ValueError(f"{key} 需先按画布比例裁切")
        target = span(layer.start, layer.out or duration)
        trim = jy.Timerange(us(layer.mediaStart), round(target.duration * layer.playbackRate))
        clip = jy.ClipSettings(alpha=alpha, **placement(layer, comp.width, comp.height))
        seg = jy.VideoSegment(media, target, source_timerange=trim, volume=0, clip_settings=clip)
        target_track(seg, target, asset, trim.start)

    for layer in shots:
        add_shot(layer, bases.get(layer.assetId, layer.assetId), put, 1.)
    if bases:
        enhanced = track("video", "神经增强 · 选段调整不透明度")
        for layer in shots:
            if layer.assetId != bases[layer.assetId]:
                add_shot(layer, layer.assetId, enhanced, neural_percent / 100)

    # Use a base still on the main track for the tail; move its lettering to a separate overlay.
    groups = {}
    for l in layers:
        if l.type == "video" or captions(l):
            continue
        if l.type not in ("solid", "image", "text", "shape") or l.parent or l.blend != "normal":
            raise ValueError(f"{l.id} 不支持此类图文合成")
        if l.start >= end:
            key = "片尾文字"
        elif (l.out or duration) > end:
            key = "落版底图"
        else:
            key = l.group or l.id
        groups.setdefault(key, []).append(l)
    if end < duration:
        if "落版底图" not in groups:
            raise ValueError("片尾需要覆盖末帧的落版底图")
        image = cards / "end.png"
        _card(project, path.parent, groups["落版底图"], (duration+end)/2, image)
        target = span(end, duration)
        put(jy.VideoSegment(str(image), target), target, image)

    # Combine non-overlapping lower thirds into one track. Cards preserve Skia typography.
    occupied = []
    for idx, (label, group) in enumerate(groups.items()):
        lo = min(l.start for l in group)
        hi = max(l.out or duration for l in group)
        snapshot = (lo+hi)/2
        if label == "落版底图":
            hi = end
        if hi <= lo:
            continue
        slot = next((s for s in occupied if s[0] <= lo), None)
        if slot is None:
            slot = [0, track("video", f"图文 {len(occupied)+1}")]
            occupied.append(slot)
        slot[0] = hi
        image = cards / f"card-{idx:02}.png"
        _card(project, path.parent, group, snapshot, image)
        target = span(lo, hi)
        seg = jy.VideoSegment(jy.VideoMaterial(str(image), material_name=label), target)
        if any(hasattr(l.transform.opacity, "k") for l in group):
            fade = min(us(.44), target.duration//2)
            for offset, alpha in ((0, 0), (fade, 1)):
                seg.add_keyframe(jy.KeyframeProperty.alpha, offset, alpha)
            if label != "落版底图" and target.duration > fade*2:
                seg.add_keyframe(jy.KeyframeProperty.alpha, target.duration-fade, 1)
                seg.add_keyframe(jy.KeyframeProperty.alpha, target.duration, 0)
        slot[1](seg, target, image)
    put = track("text", "对白字幕")
    for l in lines:
        target = span(l.start, l.out or duration)
        if (not isinstance(l.fontSize, (int, float)) or not isinstance(l.transform.y, (int, float))
                or l.align != "center" or l.transform.x != comp.width / 2):
            raise ValueError(f"{l.id} 仅支持居中的静态对白字幕")
        style = jy.TextStyle(size=subtitle_size(l.fontSize, comp.height),
                             color=(1., .992, .965), align=1)
        clip = jy.ClipSettings(transform_y=1-2*l.transform.y/comp.height)
        seg = jy.TextSegment(l.text, target, style=style, clip_settings=clip,
                             font=jy.FontType.思源中宋, shadow=jy.TextShadow(alpha=.88, distance=3))
        put(seg, target, l.text)
    for tr in project.audio.tracks:
        if not tr.enabled:
            continue
        if tr.fadeIn or tr.fadeOut:
            raise ValueError("请先把淡入淡出写入独立声音素材")
        title = tr.comment or tr.id
        put = track("audio", title)
        asset = resolve_asset(path.parent, project.assets[tr.assetId].src)
        target = span(tr.start, tr.start+tr.dur)
        trim = jy.Timerange(us(tr.mediaStart), target.duration)
        seg = jy.AudioSegment(jy.AudioMaterial(str(asset), material_name=title),
                              target, source_timerange=trim, volume=10**(tr.gainDb/20))
        put(seg, target, asset, trim.start)

    data = json.loads(draft.dumps())
    if native:
        attach_grades(data, shots, project, path.parent, package)
    atomic_json(folder / "draft_content.json", data)
    saved = json.loads((folder / "draft_content.json").read_text(encoding="utf-8"))
    verify_draft(saved, expected, duration)
    if native:
        neural_shots = 0
        for shot, seg in zip(shots, saved["tracks"][0]["segments"], strict=False):
            if abs(seg["speed"]-shot.playbackRate)>1e-6:
                raise ValueError(f"{shot.id} 变速回读不一致")
    elif bases:
        verify_neural_tracks(saved, neural_percent / 100)
        neural_shots = len(expected[1][1])
    else:
        neural_shots = verify_finished_tracks(saved, shots, project, path.parent)
    with Renderer(project, path.parent) as renderer:
        cover, _ = renderer.render(min(2., duration/2), scale=min(1, 720/canvas.width))
        cover.makeImageSnapshot().save(str(folder / "draft_cover.jpg"), skia.kJPEG, 92)
    meta_path = folder / "draft_meta_info.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if native:
        register_sources(meta, data, len(shots))
    now = time.time_ns() // 1000
    meta.update(draft_id=draft_id, draft_name=name, draft_cover="draft_cover.jpg",
                draft_fold_path=folder.as_posix(), draft_root_path=package.as_posix(),
                tm_draft_create=now, tm_draft_modified=now, tm_duration=us(duration))
    atomic_json(meta_path, meta)
    result = dict(folder=str(folder), id=draft_id, duration=duration, fps=fps,
                  shots=len(shots), subtitles=len(lines), tracks=len(expected),
                  mode="originals" if native else "neural-comparison" if bases else "finished",
                  neuralPercent=neural_percent, neuralShots=neural_shots,
                  layout=[dict(name=t["name"], type=t["type"], segments=len(t["segments"]))
                          for t in saved["tracks"]],
                  linkedMedia=True, graphics=list(groups), verified=True,
                  specSha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                  contentSha256=hashlib.sha256((folder / "draft_content.json").read_bytes()).hexdigest())
    atomic_json(package / "verified.json", result)
    return result
