"""Read-only camera observations in source PTS or on the actual main composition."""

import math
import re
from contextlib import closing

import av
import cv2
import numpy as np
from av.sidedata.sidedata import Type

from motionforge.core import camera_motion, cut_color
from motionforge.core.media_video import ALPHA_FORMATS, VideoClip, decode_video
from motionforge.core.render_plan import overlaps
from motionforge.core.timebase import CUT_EPSILON, frame_count
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema import Project
from .cut_retime import number


_MAX_EDGE = 480
_MAX_SAMPLES = 240
_MAX_DECODE = 1536


class _Uncertain(Exception):
    def __init__(self, code, reason):
        self.code = code
        super().__init__(reason)


def _scope(project, item, *, reference):
    if not isinstance(item, dict):
        raise ValueError("运镜测量需要指定对象和时间窗")
    if not reference and item.keys() == {"match"}:
        if type(item["match"]) is not int or not 1 <= item["match"] <= 3:
            raise ValueError("match 需要 1–3 个本地参考动作")
        return dict(item)
    if not reference and item.keys() == {"case", "move"}:
        if (not isinstance(item["case"], str) or not re.fullmatch(r"R[0-9]{3}", item["case"])
                or type(item["move"]) is not int or item["move"] < 1):
            raise ValueError("案例需要 case 编号和从 1 开始的 move 序号")
        return dict(item)
    if item.keys() - {"assetId", "timeline", "start", "end", "exclude", "subject", "focalWidth"}:
        raise ValueError("仅支持视频素材、主合成或已登记的案例动作")
    start, end = number(item.get("start")), number(item.get("end"))
    if start < 0 or not .25 - CUT_EPSILON <= end - start <= 12 + CUT_EPSILON:
        raise ValueError("请选择 0.25–12 秒的单镜头区间")
    if "assetId" in item and "timeline" not in item:
        key = item["assetId"]
        if not isinstance(key, str) or not key or key not in project.assets or project.assets[key].type != "video":
            raise ValueError("请指定本工程已登记的视频素材 assetId")
    elif item.get("timeline") is True and "assetId" not in item:
        if end > min(project.meta.duration, project.compositions["main"].duration) + CUT_EPSILON:
            raise ValueError("测量区间超出主合成")
    else:
        raise ValueError("每段只选 assetId 或 timeline:true，只有 target 可以指定案例动作")
    for name in ("exclude", "subject"):
        if name in item:
            box = item[name]
            if not isinstance(box, list) or len(box) != 4:
                raise ValueError(f"{name} 需要归一化的 [x,y,width,height]")
            x, y, w, h = map(number, box)
            if min(x, y) < 0 or min(w, h) <= 0 or max(x + w, y + h) > 1:
                raise ValueError(f"{name} 必须在画面内且宽高为正")
    if "focalWidth" in item:
        f = number(item["focalWidth"])
        if f <= 0 or not math.isfinite(float(f) * _MAX_EDGE):
            raise ValueError("focalWidth 需要以画面宽度计的正焦距")
    return dict(item)


def _original(root, asset):
    if asset.neural:
        raise _Uncertain("neural", "该素材为神经增强结果，请直接指定原始视频")
    try:
        return cut_color.original(root, asset)
    except (ValueError, OSError, KeyError) as exc:
        raise _Uncertain("offline", "原片离线或超出登记范围，请核对工程素材链接") from exc


def _checked(frames, stream, clock):
    """Count all decoded pictures, including seek preroll, across a window."""
    with closing(frames):
        _time_base(stream)
        previous = None
        for frame in frames:
            if clock["decoded"] >= _MAX_DECODE:
                raise _Uncertain("decodeLimit", "含关键帧回溯的解码量超过上限，请缩短区间")
            clock["decoded"] += 1
            if frame.pts is None or frame.time_base != stream.time_base or frame.is_corrupt:
                raise _Uncertain("missingPts", "解码帧损坏或缺少一致的显示时间戳")
            if previous is not None and frame.pts <= previous:
                raise _Uncertain("nonMonotonicPts", "视频显示时间戳没有严格递增")
            previous = frame.pts
            yield frame


def _time_base(stream):
    if not stream.time_base or stream.time_base <= 0 or stream.start_time is None:
        raise _Uncertain("missingPts", "视频缺少可核验的时间基准或起始时间戳")
    return stream.time_base, stream.start_time


def _orientation(frame):
    """Decompose the display matrix into a right-angle rotation then horizontal mirror."""
    data = frame.side_data.get(Type.DISPLAYMATRIX)
    if data is None:
        return frame.rotation, False
    a, b, u, c, d, v, _, _, _ = map(int, np.frombuffer(data, np.int32))
    if u or v or abs(a) + abs(c) != 65536 or abs(b) + abs(d) != 65536 or abs(a*d - b*c) != 65536**2:
        raise _Uncertain("displayMatrix", "无法可靠归一化此视频的非直角旋转或变形")
    return round(math.degrees(math.atan2(-b, d))), a*d < b*c


def _gray(frame, size, rotation, mirror):
    alpha = frame.format.name.startswith(ALPHA_FORMATS)
    image = frame.reformat(width=size[0], height=size[1], format="rgba" if alpha else "gray").to_ndarray()
    if alpha:
        gray = cv2.cvtColor(image, cv2.COLOR_RGBA2GRAY)
        image = cv2.multiply(gray, image[:, :, 3], scale=1/255)
    image = np.rot90(image, rotation // 90)
    return np.ascontiguousarray(np.fliplr(image) if mirror else image)


def _sample(rows, item):
    """Take real PTS nearest a uniform grid. Keep both ends, even for high-rate VFR."""
    step = (item["end"] - item["start"]) / _MAX_SAMPLES
    selected = next(rows, None)
    if selected is None:
        return
    first, previous, last = selected[1], 0, selected
    for row in rows:
        last = row
        slot = min(_MAX_SAMPLES - 1, round((row[1] - first) / step))
        center = first + slot * step
        if slot != previous:
            yield selected
            selected, previous = row, slot
        elif abs(row[1] - center) < abs(selected[1] - center):
            selected = row
    yield last


def _asset_frames(project, root, item, clock):
    asset = project.assets[item["assetId"]]
    clock.update(kind="sourcePts", source="linkedOriginal" if asset.sourceKey else "projectAsset")
    with _original(root,asset).open("rb") as source, av.open(source, options={"protocol_whitelist":"none"}) as media:
        if not media.streams.video:
            raise _Uncertain("noVideo", "指定素材没有视频流")
        stream = media.streams.video[0]
        stream.codec_context.thread_count = 2
        base, origin = _time_base(stream)
        # Rounded frame durations can miss the exclusive end by one time-base tick.
        end_tolerance = max(CUT_EPSILON,min(float(base),.01)+CUT_EPSILON)
        if (stream.duration is not None and stream.duration > 0 and
                item["end"] > float(stream.duration * base) + end_tolerance):
            raise _Uncertain("sparsePts", "所选时间窗超出登记素材的视频流时长")
        sar = stream.sample_aspect_ratio or 1
        if sar <= 0:
            raise _Uncertain("displayMatrix", "视频像素比例无效")
        clock.update(originPts=origin, timeBase=[base.numerator, base.denominator],
                     pixelAspect=[sar.numerator, sar.denominator])
        if item["start"] > 0:
            media.seek(origin + math.floor(item["start"] / base), stream=stream, backward=True, any_frame=False)

        def rows():
            signature = None
            last_end = None
            for frame in _checked(decode_video(media, stream), stream, clock):
                t = float((frame.pts - origin) * base)
                if t < item["start"] - CUT_EPSILON:
                    continue
                if t >= item["end"] - CUT_EPSILON:
                    return
                current = frame.width, frame.height, *_orientation(frame)
                if signature is not None and signature != current:
                    raise _Uncertain("displayChanged", "区间内画幅或显示方向发生变化")
                signature = current
                last_end = t + float(frame.duration * base) if frame.duration and frame.duration > 0 else None
                clock["available"] += 1
                yield frame.pts, t, frame, current
            if last_end is not None and item["end"] > last_end + end_tolerance:
                raise _Uncertain("sparsePts", "片尾显示时间未覆盖所选区间")

        for tick, t, frame, (w, h, rotation, mirror) in _sample(rows(), item):
            scale = min(1., _MAX_EDGE / max(w * sar, h))
            size = max(1, round(w * sar * scale)), max(1, round(h * scale))
            clock.update(rotation=rotation, mirrored=mirror)
            yield tick, t, _gray(frame, size, rotation, mirror)


class _WindowClip(VideoClip):
    """Keep Skia's exact frame selection, including cadence, trim and reverse seeks."""

    def __init__(self, path, clock):
        self.clock = clock
        self._file = path.open("rb")
        try:
            super().__init__(path, cpu_raster=True)
        except BaseException:
            self._file.close()
            raise

    def _open_container(self, path):
        # A registered file may not reference more local or network resources.
        return av.open(self._file, options={"protocol_whitelist":"none"})

    def close(self):
        try:
            super().close()
        finally:
            self._file.close()

    @property
    def decoder(self):
        return self._frames

    @decoder.setter
    def decoder(self, frames):
        # VideoClip installs a fresh generator on every seek.
        self._frames = _checked(frames, self.stream, self.clock)


class _WindowRenderer(Renderer):
    def clip(self, layer, layer_path, prepared=None):
        key = layer_path, layer.assetId
        self.active_clips.add(key)
        if key not in self.videos:
            source = _original(self.root, self.project.assets[layer.assetId])
            self.videos[key] = _WindowClip(source, self.clock)
        return self.videos[key]


def _timeline_frames(project, root, item, clock):
    fps = project.meta.fps
    window = tuple(frame_count(item[k], fps) for k in ("start", "end"))
    count = window[1] - window[0]
    clock.update(kind="timelineFrame", fps=fps, available=count)
    if any(a.enabled and a.amount and a.kind == "neural" and overlaps(a.start, a.end, fps, window)
           for a in project.adjustments):
        raise _Uncertain("neural", "该窗口含神经增强，离线读取无法重建增强画面")
    canvas = project.meta.renderCanvas
    scale = min(1., _MAX_EDGE / max(canvas.width, canvas.height))
    with _WindowRenderer(project, root, streaming=True) as renderer:
        renderer.clock = clock
        width, height = renderer.size(scale)
        for index in np.linspace(0, count - 1, min(count, _MAX_SAMPLES)):
            n = window[0] + round(index)
            pixels = renderer.rgba(n / fps, scale=scale)
            rgba = np.frombuffer(pixels, np.uint8).reshape(height, width, 4)
            yield n, n / fps, cv2.cvtColor(rgba, cv2.COLOR_RGBA2GRAY)


def _measure(project, root, item, detail):
    clock = dict(available=0, decoded=0)
    result = dict(**item, clock=clock)
    if "subject" in result:
        result["subjectBox"] = result.pop("subject")
    ticks, times = [], []
    keyframes = {}
    desired = np.linspace(item["start"], item["end"], 16) if "focalWidth" in item else ()
    read = _asset_frames if "assetId" in item else _timeline_frames

    def samples(source):
        for tick, t, gray in source:
            if not ticks:
                clock["pixels"] = list(gray.shape[::-1])
                if min(gray.shape) < 24:
                    raise _Uncertain("dimensions", "灰度画幅短边不足 24 像素")
            ticks.append(tick)
            times.append(t)
            for at in desired:
                if at not in keyframes or abs(t - at) < abs(keyframes[at][0] - at):
                    keyframes[at] = t, gray
            yield t, gray

    try:
        with closing(read(project, root, item, clock)) as source:
            motion = camera_motion.measure(samples(source), exclude=item.get("exclude"),
                                           subject=item.get("subject"), detail=detail)
        if motion["status"] == "measured":
            if len(times) < 2 or max(times[0] - item["start"], item["end"] - times[-1]) > max(
                    .1, 2.5 * float(np.median(np.diff(times)))):
                raise _Uncertain("sparsePts", "可用显示时间戳未覆盖所选区间")
            if keyframes:
                from motionforge.core.camera_geometry import analyze
                frames = list(dict(keyframes.values()).items())
                focal = item["focalWidth"] * clock["pixels"][0]
                if "subjectLost" in motion["flags"]:
                    geometry = dict(status="unknown",scale="unknown",reason="subject_lost")
                else:
                    geometry = analyze(frames, focal=focal, exclude=item.get("exclude"),
                                       subject=item.get("subject"), detail=detail)
                result["geometry"] = dict(geometry,samples=len(frames),focalPixels=focal)
        result.update(motion)
    except _Uncertain as exc:
        result.update(status="inconclusive", code=exc.code, reason=str(exc))
    except FileNotFoundError:
        result.update(status="inconclusive", code="offline", reason="画面依赖的本地素材离线")
    except (OSError, av.error.FFmpegError, cv2.error, ValueError, RuntimeError, ArithmeticError):
        result.update(status="inconclusive", code="decode", reason="无法可靠解码或渲染该窗口的画面")
    clock["samples"] = len(ticks)
    if ticks:
        clock.update(first=ticks[0], last=ticks[-1])
        if detail:
            clock["ticks"] = ticks
    return result


def report(path, doc, options, *, tasks=None):
    """Validate selectors before touching either source. No preview or external application."""
    if (not isinstance(options, dict) or options.keys() - {"reference", "target", "detail"}
            or "reference" not in options or type(options.get("detail", False)) is not bool):
        raise ValueError("options 需要 reference，可选 target 和布尔值 detail")
    project = Project.model_validate(doc)
    reference = _scope(project, options["reference"], reference=True)
    target = _scope(project, options["target"], reference=False) if "target" in options else None
    detail = options.get("detail", False)
    first = _measure(project, path.parent, reference, detail)
    result = dict(reference=first, status=first["status"])
    if target is None:
        return result
    if first["status"] != "measured":
        result["target"] = dict(**target, status="skipped", reason="参考画面证据不足，未读取比较对象")
        return result
    if "match" in target:
        from motionforge.core.camera_library import matches
        result["examples"] = matches(first, target["match"])
        return result
    if "case" in target:
        from motionforge.core.camera_library import exemplar
        second = {**target, **exemplar(target["case"], target["move"])}
    else:
        second = _measure(project, path.parent, target, detail)
    result["target"] = second
    if second["status"] == "measured":
        result["comparison"] = camera_motion.compare(first, second)
        result["status"] = result["comparison"]["status"]
    else:
        result["status"] = "inconclusive"
    return result
