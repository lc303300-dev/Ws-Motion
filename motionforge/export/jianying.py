"""Stage a new linked-media Jianying draft, including overlapping timelines.

Never open or write a user's existing draft or the application index here.
"""
import hashlib
import json
import math
import re
import time
import uuid
from pathlib import Path

import skia

from motionforge.core.easing import value_at
from motionforge.core.timebase import frame_count
from motionforge.export.interchange import aligned_sources, audio_spans, gain_envelope, keyframes, prepare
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
            or (layer.width or width) != width or (layer.height or height) != height or (layer.fit or "cover") != "cover"):
        raise ValueError(f"{layer.id} 仅支持等比例静态全幅视频，请先合成复杂变换")
    sx, sy = (v / 100 for v in tr.scale)
    if sx != sy or sx <= 0:
        raise ValueError(f"{layer.id} 不支持非等比或反向缩放")
    x = tr.x + sx * (width / 2 - tr.anchor[0])
    y = tr.y + sy * (height / 2 - tr.anchor[1])
    return dict(scale_x=sx, scale_y=sy, transform_x=2*x/width-1, transform_y=1-2*y/height)


def subtitle_size(font_size, height):
    # Jianying 12 desktop renders size 5 at about 5% of the picture height.
    return max(5, round(100 * font_size / height))


def install_new(source, library):
    """Copy only this new draft. The app discovers it on launch and owns the index."""
    from motionforge.studio.local_apps import require_enabled
    require_enabled("jianying")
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
    require_enabled("jianying")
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


def verify_finished_tracks(data, shots, project, root, *, aligned=None):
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
        expected = aligned.get(layer.assetId, path) if aligned else path
        if (not expected.samefile(videos[seg["material_id"]]) or seg["volume"] != 0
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


MIX = {"screen": "滤色", "multiply": "正片叠底", "overlay": "叠加", "lighten": "变亮", "darken": "变暗",
       "soft-light": "柔光", "hard-light": "强光", "linear-burn": "线性加深", "color-dodge": "颜色减淡",
       "color-burn": "颜色加深"}


def _visual_segment(jy, clip, media, project, target, alpha=1.):
    poses = clip.poses(project, media.width, media.height)
    canvas = project.meta.renderCanvas
    fit = min(canvas.width / media.width, canvas.height / media.height)
    sx, sy, x, y, rotation, opacity = poses[0][1]
    settings = jy.ClipSettings(alpha=opacity*alpha, scale_x=abs(sx)/fit, scale_y=abs(sy)/fit,
                               flip_horizontal=sx < 0, flip_vertical=sy < 0, rotation=rotation,
                               transform_x=2*x, transform_y=-2*y)
    layer = clip.use.layer
    speed = layer.playbackRate if clip.kind == "source" else 1
    trim = jy.Timerange(us(max(0, clip.use.source_in)) if clip.kind == "source" else 0,
                        round(target.duration * speed))
    # MediaInfo may round a full source to milliseconds, while the target
    # uses microseconds. Only tolerate sub-millisecond metadata rounding.
    if 0 < trim.end - media.duration <= 1000:
        media.duration = trim.end
    seg = jy.VideoSegment(media, target, source_timerange=trim, volume=0, clip_settings=settings)
    if layer.blend != "normal":
        if layer.blend not in MIX:
            raise ValueError(f"{clip.use.path} 的混合模式 {layer.blend} 不受剪映支持")
        seg.set_mix_mode(jy.MixModeType[MIX[layer.blend]])
    seg.uniform_scale = math.isclose(abs(sx), abs(sy))
    props = ("scale_x", "scale_y", "position_x", "position_y", "rotation", "alpha")
    for i, factor in enumerate((1/fit, 1/fit, 2, -2, 1, alpha)):
        for t, value in keyframes(poses, i):
            if i < 2:
                value = abs(value)
            seg.add_keyframe(jy.KeyframeProperty[props[i]], min(target.duration, us(t)), value*factor)
    return seg, trim.start


def create_draft(path: Path, *, neural_percent=None, snapshot=None, delivery=None, cancel=lambda: None,
                 portable=False):
    try:
        import pyJianYingDraft as jy
    except ImportError as exc:
        raise RuntimeError("请先在工作区虚拟环境安装 pyJianYingDraft==0.3.1") from exc
    project = snapshot if snapshot is not None else load_project(path)
    comp = project.compositions["main"]
    check_editable(project)
    canvas = project.meta.renderCanvas
    fps = project.meta.fps
    duration = frame_count(project.meta.duration, fps) / fps
    pair_cache, bases = {}, {}
    if neural_percent is not None and not 0 <= neural_percent <= 100:
        raise ValueError("神经层不透明度必须在 0 到 100 之间")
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

    lanes, lines = prepare(project, path.parent, cards, cancel)
    audio = list(audio_spans(project, path.parent))
    if not lanes and not lines and not audio:
        raise ValueError("没有启用的图层或声音")
    clips = [clip for lane in lanes for clip in lane]
    originals = [clip for clip in clips if clip.kind == "source"]
    isolated = [clip.use.path for clip in clips if clip.kind == "isolated"]
    if neural_percent is not None:
        for clip in originals:
            key = clip.use.layer.assetId
            bases[key] = plate_pair(project, path.parent, key, fps, pair_cache)
        if not any(k != v for k, v in bases.items()):
            raise ValueError("本版没有带 sourceId 的神经增强素材")
        if any(clip not in lanes[0] for clip in originals):
            raise ValueError("增强对比需要单条主视频轨")
    shots, locators = [], []
    videos = {}

    def add(clip, put, source, alpha=1., *, record=True):
        cancel()
        if source not in videos:
            label = (clip.use.layer.name or clip.use.path) if clip.kind != "source" else source.name
            videos[source] = jy.VideoMaterial(str(source), material_name=label)
        media = videos[source]
        target = span(clip.use.start, clip.use.end)
        seg, start = _visual_segment(jy, clip, media, project, target, alpha)
        if record and clip.kind == "source":
            shots.append(clip.use.on_timeline())
            locators.append((len(expected)-1, len(expected[-1][1])))
        put(seg, target, source, start)

    for index, lane in enumerate(lanes):
        put = track("video", ("调色底片" if bases else "主画面") if not index else f"叠加 {index}")
        for clip in lane:
            key = clip.use.layer.assetId
            source = (cut_color.original(path.parent, project.assets[bases[key]])
                      if bases and clip.kind == "source" else clip.file)
            add(clip, put, source)
        if bases and index == 0:
            enhanced = track("video", "神经增强 · 选段调整不透明度")
            for clip in originals:
                key = clip.use.layer.assetId
                if key != bases[key]:
                    add(clip, enhanced, clip.file, neural_percent / 100, record=False)

    subtitles = []
    for use in lines:
        cancel()
        l = use.layer
        target = span(use.start, use.end)
        slot = next((s for s in subtitles if s[0] <= use.start), None)
        if slot is None:
            slot = [0, track("text", "字幕" if not subtitles else f"字幕 {len(subtitles)+1}")]
            subtitles.append(slot)
        slot[0] = use.end
        local = use.start - use.origin
        size = subtitle_size(value_at(l.fontSize, local), comp.height)
        fill = value_at(l.fill, local) if l.fill else "#ffffff"
        color = tuple(int(fill[i:i+2],16)/255 for i in (1,3,5))
        style = jy.TextStyle(size=size, color=color, align={"left":0,"right":2}.get(l.align,1))
        settings = jy.ClipSettings(transform_x=2*value_at(l.transform.x,local)/comp.width-1,
                                   transform_y=1-2*value_at(l.transform.y,local)/comp.height)
        seg = jy.TextSegment(l.text, target, style=style, clip_settings=settings,
                             font=jy.FontType.思源中宋, shadow=jy.TextShadow(alpha=.88, distance=3))
        slot[1](seg, target, l.text)
    sounds = {}
    fades, envelopes = [], {}
    for tr, end in audio:
        cancel()
        title = tr.comment or tr.id
        put = track("audio", title)
        asset = resolve_asset(path.parent, project.assets[tr.assetId].src)
        if asset not in sounds:
            sounds[asset] = jy.AudioMaterial(str(asset), material_name=title)
        media = sounds[asset]
        target = span(tr.start, end)
        trim = jy.Timerange(us(tr.mediaStart), target.duration)
        if 0 < trim.end - media.duration <= 1000:
            media.duration = trim.end
        seg = jy.AudioSegment(media, target, source_timerange=trim, volume=10**(tr.gainDb/20))
        # A native fade is relative to the segment's *new* end. A trimmed
        # fade must retain the level at the cut, not fade prematurely to zero.
        if tr.gainEnvelope or tr.duckEnvelope or ((tr.fadeIn or tr.fadeOut) and end < tr.start + tr.dur - 1e-7):
            levels = {min(us(t), target.duration): v for t, v in gain_envelope(tr, end - tr.start, fps)}
            for t, value in levels.items():
                seg.add_keyframe(t, value)
            envelopes[seg.segment_id] = levels
        elif tr.fadeIn or tr.fadeOut:
            fade = (min(target.duration, us(tr.fadeIn)), min(target.duration, us(tr.fadeOut)))
            seg.add_fade(*fade)
            fades.append(fade)
        put(seg, target, asset, trim.start)

    draft.duration = us(duration)
    data = json.loads(draft.dumps())
    native = not bases and (any(f.enabled and f.amount for f in project.adjustments)
        or any(project.assets[l.assetId].sourceKey or project.assets[l.assetId].inputLut
               or l.grade or l.playbackRate != 1 for l in shots))
    source_segments = [data["tracks"][i]["segments"][j] for i,j in locators]
    if native:
        attach_grades(data, shots, project, path.parent, package, segments=source_segments,
                      in_main=[c.use.composition == "main" for c in originals], portable=portable)
    atomic_json(folder / "draft_content.json", data)
    saved = json.loads((folder / "draft_content.json").read_text(encoding="utf-8"))
    verify_draft(saved, expected, duration)
    if saved["fps"] != fps:
        raise ValueError("草稿帧率回读不一致")
    actual_fades = sorted((f["fade_in_duration"], f["fade_out_duration"])
                          for f in saved["materials"].get("audio_fades", []))
    if sorted(fades) != actual_fades:
        raise ValueError("音频淡入淡出回读不一致")
    if envelopes:
        actual = {s["id"]: {key["time_offset"]: key["values"][0] for key in curve["keyframe_list"]}
                  for track in saved["tracks"] if track["type"] == "audio" for s in track["segments"]
                  for curve in s["common_keyframes"] if curve["property_type"] == "KFTypeVolume"}
        if actual != envelopes:
            raise ValueError("截短音频的音量曲线回读不一致")
    for shot, (i,j) in zip(shots, locators, strict=True):
        seg = saved["tracks"][i]["segments"][j]
        if abs(seg["speed"] - shot.playbackRate) * seg["target_timerange"]["duration"] > 1:
            raise ValueError(f"{shot.id} 变速回读不一致")
    if bases:
        verify_neural_tracks(saved, neural_percent / 100)
        neural_shots = len(expected[1][1])
    elif (shots and not native and not isolated and locators == [(0,i) for i in range(len(shots))]
          and all(l.transform.opacity == 100 and l.blend == "normal" for l in shots)):
        aligned = {c.use.layer.assetId: c.file for c in originals if c.original}
        neural_shots = verify_finished_tracks(saved, shots, project, path.parent, aligned=aligned)
    else:
        neural_shots = sum(bool(project.assets[l.assetId].neural) for l in shots)
    cancel()
    with Renderer(project, path.parent) as renderer:
        cover, _ = renderer.render(min(2., duration/2), scale=min(1, 720/canvas.width))
        cover.makeImageSnapshot().save(str(folder / "draft_cover.jpg"), skia.kJPEG, 92)
    meta_path = folder / "draft_meta_info.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if native:
        register_sources(meta, data, source_segments)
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
                  linkedMedia=True, graphics=[c.use.path for c in clips if c.kind == "graphic"],
                  isolatedLayers=isolated, alignedSources=aligned_sources(originals),
                  audioFades=len(fades)+len(envelopes), verified=True,
                  specSha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                  contentSha256=hashlib.sha256((folder / "draft_content.json").read_bytes()).hexdigest())
    atomic_json(package / "verified.json", result)
    return result
