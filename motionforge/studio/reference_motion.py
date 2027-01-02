"""Read-only measurements of one local translation on each requested clock."""

import math
from contextlib import ExitStack, closing

import av
import cv2
import numpy as np

from motionforge.core.media_video import ALPHA_FORMATS, decode_video
from motionforge.core.timebase import frame_count
from motionforge.schema import Project
from motionforge.schema.project import resolve_asset
from .cut_retime import number


class _Uncertain(Exception):
    def __init__(self, code, reason):
        self.code = code
        super().__init__(reason)


def _scope(project, item, *, reference):
    if not isinstance(item, dict) or item.keys() - {"assetId", "layer", "start", "end", "roi", "audio"}:
        raise ValueError("每个动作需要素材或图层 ID、start、end 和 roi")
    start, end = number(item.get("start")), number(item.get("end"))
    if start < 0 or not .25-1e-8 <= end-start <= 4+1e-8:
        raise ValueError("请选择 0.25–4 秒的局部区间")
    roi = item.get("roi")
    if not isinstance(roi, list) or len(roi) != 4:
        raise ValueError("roi 需要归一化的 [x,y,width,height]")
    x, y, w, h = map(number, roi)
    if min(x,y) < 0 or min(w,h) <= 0 or max(x+w,y+h) > 1+1e-9:
        raise ValueError("roi 必须在画面内且宽高为正")
    if "assetId" in item and "layer" not in item and "audio" not in item:
        key = item["assetId"]
        if not isinstance(key, str) or key not in project.assets or project.assets[key].type != "video":
            raise ValueError("请明确指定本工程已登记的视频素材 assetId")
    elif not reference and "layer" in item and "assetId" not in item:
        main = project.compositions["main"]
        layer = next((l for l in main.layers if "layer:"+l.id == item["layer"]), None)
        if not layer or not layer.enabled or layer.type == "null":
            raise ValueError("比较对象需要单个已启用的主时间线图层 layer:稳定ID")
        if start < layer.start or end > min(layer.out or main.duration, main.duration, project.meta.duration)+1e-8:
            raise ValueError("比较区间须在图层播放区间内")
        if len(_frames(item, project.meta.fps)) > 120:
            raise ValueError("主时间线一次最多测量 120 帧")
        if "audio" in item and not any("audio:"+t.id == item["audio"] and t.enabled and
                                       t.start < end and t.start+t.dur > start for t in project.audio.tracks):
            raise ValueError("请指定与比较区间重叠的已启用音轨 audio:稳定ID")
    else:
        raise ValueError("reference 需要 assetId，target 需要 assetId 或 layer，audio 只适用于图层")
    return dict(item)


def _frames(item, fps):
    return range(*(frame_count(item[k], fps) for k in ("start","end")))


def _region(image, roi):
    height, width = image.shape[:2]
    x, y, w, h = roi
    crop = image[round(y*height):round((y+h)*height), round(x*width):round((x+w)*width)]
    if min(crop.shape[:2]) < 16:
        raise _Uncertain("smallRegion", "测量区域不足 16 像素，请扩大区域")
    return crop


def _asset_frames(project, root, item, clock):
    asset = project.assets[item["assetId"]]
    if asset.sourceKey:
        from motionforge.core.cut_color import original
        source = original(root, asset)
    else:
        source = resolve_asset(root, asset.src)
    with av.open(str(source), options={"protocol_whitelist":"file"}) as media:
        if not media.streams.video:
            raise ValueError("指定素材没有视频流")
        stream = media.streams.video[0]
        stream.codec_context.thread_count = 2
        origin = stream.start_time or 0
        base = stream.time_base
        if not base:
            raise _Uncertain("missingPts", "视频缺少时间基准")
        clock.update(kind="sourcePts", originPts=origin, timeBase=[base.numerator, base.denominator],
                     source="linkedOriginal" if asset.sourceKey else "projectAsset")
        if item["start"] > 0:
            media.seek(origin + math.floor(item["start"]/base), stream=stream, backward=True, any_frame=False)
        used = 0
        for n, frame in enumerate(decode_video(media, stream)):
            if n >= 512:
                raise _Uncertain("decodeLimit", "回溯关键帧超出本次解码预算")
            if frame.pts is None or frame.time_base != base or frame.is_corrupt:
                raise _Uncertain("missingPts", "解码帧损坏或缺少一致的原始显示时间戳")
            t = float((frame.pts-origin)*base)
            if t < item["start"]-1e-8:
                continue
            if t >= item["end"]-1e-8:
                break
            used += 1
            if used > 240:
                raise _Uncertain("frameLimit", "素材窗口超过 240 个显示帧，请缩短区间")
            if frame.format.name.startswith(ALPHA_FORMATS):
                rgba = _region(frame.to_ndarray(format="rgba"), item["roi"])
                grey = cv2.cvtColor(rgba, cv2.COLOR_RGBA2GRAY).astype(np.float32)
                yield frame.pts, t, np.rint((.25+.75*grey/255)*rgba[:,:,3]).astype(np.uint8)
                continue
            if frame.format.name in {"yuv420p","yuv422p","yuv444p","gray","nv12"}:
                plane = frame.planes[0]
                image = np.ndarray((frame.height,frame.width), dtype=np.uint8, buffer=plane,
                                   strides=(plane.line_size,1))
            else:
                image = frame.to_ndarray(format="gray")
            yield frame.pts, t, _region(image, item["roi"])


def _layer_frames(project, root, item, clock):
    from motionforge.renderer.skia_engine import Renderer
    from motionforge.schema.temporal import transition_windows
    from .motion_check import isolated, pixels

    layers = project.compositions["main"].layers
    i = next(i for i, l in enumerate(layers) if "layer:"+l.id == item["layer"])
    layer = layers[i]
    fps = project.meta.fps
    frames = _frames(item, fps)
    clock.update(kind="timelineFrame", fps=fps, remapped=bool(layer.timeRemap or layer.playbackRate != 1),
                 shutter=bool(layer.shutter and layer.shutter.active))
    if any(layer.id in (w.left,w.right) and w.start < frames.stop and w.end > frames.start
           for w in transition_windows(project)):
        raise _Uncertain("transition", "所选时间含双源转场，单层不足以表示可见动作")
    above = [l for l in layers[i+1:] if l.enabled and l.type != "null" and
             l.start < item["end"] and (l.out or project.meta.duration) > item["start"]]
    if any(l.blend != "normal" for l in [layer,*above]):
        raise _Uncertain("blend", "该混合模式不能仅用透明度判断目标遮挡")
    canvas = project.meta.renderCanvas
    scale = min(1., 640/max(canvas.width,canvas.height))
    with ExitStack() as stack:
        subject = stack.enter_context(Renderer(isolated(project, i, i+1), root))
        cover = stack.enter_context(Renderer(isolated(project, i+1, len(layers)), root)) if above else None
        for n in frames:
            t = n/fps
            rgba = _region(pixels(subject,t,scale)[0], item["roi"])
            if cover:
                alpha = rgba[:,:,3].astype(np.float32)
                upper = _region(pixels(cover,t,scale)[0], item["roi"])[:,:,3]
                if np.sum(alpha*upper) > 255*.05*np.sum(alpha):
                    raise _Uncertain("occluded", "区域内目标受上层遮挡，建议用 motionCheck 核对")
            # Premultiplied grey plus an alpha term keeps a black shape trackable.
            grey = cv2.cvtColor(rgba, cv2.COLOR_RGBA2GRAY)
            yield n, t, cv2.addWeighted(grey, .75, rgba[:,:,3], .25, 0)


def _translation(previous, current):
    """Require a coherent set of corners with consistent forward and backward flow."""
    diff = cv2.absdiff(previous, current)
    changed = (diff > 8).astype(np.uint8)
    if np.mean(diff) > 42 or np.mean(diff > 32) > .5:
        raise _Uncertain("sceneChange", "区域大面积突变，可能有切镜、闪光或背景运动")
    if int(changed.sum()) < 3:
        return (0.,0.), 0.
    mask = cv2.dilate(changed, np.ones((7,7), np.uint8))
    points = cv2.goodFeaturesToTrack(previous, 128, .015, 4, mask=mask)
    if points is None or len(points) < 2:
        raise _Uncertain("weakFeatures", "区域缺乏可相互印证的运动特征")
    args = dict(winSize=(15,15), maxLevel=2)
    moved, valid, error = cv2.calcOpticalFlowPyrLK(previous, current, points, None, **args)
    back, reverse, _ = cv2.calcOpticalFlowPyrLK(current, previous, moved, None, **args)
    vectors = (moved-points)[:,0,:]
    good = ((valid[:,0] != 0) & (reverse[:,0] != 0) & (error[:,0] < 16) &
            (np.linalg.norm((back-points)[:,0,:],axis=1) < .8) & (np.linalg.norm(vectors,axis=1) > .12))
    if good.sum() < 2:
        if changed.mean() < .003:
            return (0.,0.), 0.
        raise _Uncertain("lostTrack", "相邻帧缺乏可靠对应，可能有跳切或遮挡")
    shift = np.median(vectors[good], axis=0)
    coherent = np.linalg.norm(vectors[good]-shift, axis=1) <= max(.55,.22*np.linalg.norm(shift))
    if coherent.sum() < 2 or coherent.mean() < .72:
        raise _Uncertain("multipleMotions", "区域内有多个运动方向或不同速度，请缩小范围")
    scale = np.array(current.shape[::-1])
    spread = np.ptp(points[good,0,:][coherent],axis=0)/scale
    if (spread > .67).all():
        raise _Uncertain("backgroundMotion", "运动覆盖大部分区域，不能区分镜头移动和主体运动")
    shift = np.median(vectors[good][coherent], axis=0)/scale
    if np.linalg.norm(shift) > .2:
        raise _Uncertain("abruptJump", "单帧位移过大，无法确认前后为同一主体")
    return shift, float(coherent.mean())


def _events(item, ticks, times, shifts, support, clock):
    if len(times) < 7:
        raise _Uncertain("tooFewSamples", "该窗口不足 7 个实测显示时点")
    t = np.asarray(times)
    dt = np.diff(t)
    step = float(np.median(dt))
    clock.update(samples=len(times), first=ticks[0], last=ticks[-1], medianStepMs=round(step*1000,3),
                 maxStepMs=round(float(dt.max())*1000,3))
    if (dt.max() > max(2.75*step, .08) or dt.max() > .2 or t[0]-item["start"] > 2*step or
            item["end"]-t[-1] > 2*step):
        raise _Uncertain("sparsePts", "采样存在长缺口或未覆盖所选区间")
    vectors = np.asarray(shifts)
    travel = np.linalg.norm(vectors, axis=1)
    total = float(travel.sum())
    if total < .03 or np.count_nonzero(travel) < 3:
        raise _Uncertain("noMotion", "区域内没有足够的持续位移")
    net = vectors.sum(axis=0)
    distance = float(np.linalg.norm(net))
    if distance < .55*total:
        raise _Uncertain("multipleMotions", "往返或弯折过多，无法确定同一次落点动作")

    # Weights use elapsed time, not a fixed number of frames. Event brackets
    # below always point back to the actual adjacent presentation timestamps.
    mid = (t[:-1]+t[1:])/2
    weights = np.maximum(0., 1-np.abs(mid[:,None]-mid)/max(.065, 1.5*step))
    smooth = (weights @ travel)/(weights @ dt)
    speed = travel/dt
    active = np.flatnonzero(speed >= max(.01, .06*smooth.max()))
    if len(active) < 3:
        raise _Uncertain("noMotion", "只有孤立突变，无法定位连续动作")
    start, stop = int(active[0]), int(active[-1])
    for a, b in zip(active, active[1:]):
        if mid[b]-mid[a] > max(.15,3*step) and min(travel[:a+1].sum(),travel[b:].sum()) > .2*total:
            raise _Uncertain("multipleBursts", "所选时段有多个明显动作，请缩短窗口")
    near = np.flatnonzero(smooth >= .92*smooth.max())
    if smooth[near[0]:near[-1]+1].min() < .5*smooth.max():
        raise _Uncertain("multiplePeaks", "存在相互分离且强度接近的速度峰")
    peak = int(np.argmax(smooth))

    def event(index, at, lo=None, hi=None):
        a = index if lo is None else int(lo)
        b = index if hi is None else int(hi)
        offset = float(at)-item["start"]
        return dict(seconds=round(float(at),6), fromStart=round(offset,6),
                    fraction=round(offset/(item["end"]-item["start"]),5),
                    interval=[round(float(t[j])-item["start"],6) for j in (a, b+1)],
                    ticks=[ticks[a],ticks[b+1]], bracketMs=round(float(t[b+1]-t[a])*1000,3))

    events = dict(onset=event(start,t[start]) if start > 0 else None,
                  peak=event(peak,(t[near[0]]+t[near[-1]+1])/2,near[0],near[-1]),
                  settled=event(stop,t[stop+1]) if t[-1]-t[stop+1] >= max(.05,1.5*step) else None)
    positions = np.cumsum(vectors,axis=0)
    overshoot = float((positions @ (net/distance)).max())/distance-1
    return dict(events=events, displacement=[round(float(v),5) for v in net],
                travel=round(total,5), peakSpeed=round(float(smooth[peak]),5),
                overshootRatio=round(max(0.,overshoot),5) if events["settled"] else None,
                evidence=dict(movingPairs=int(len(active)), medianInlierRatio=round(float(np.median(
                    np.asarray(support)[active])),3)))


def _measure(project, root, item):
    clock, times, ticks, shifts, support = {}, [], [], [], []
    result = dict(**item, clock=clock)
    frames = _asset_frames if "assetId" in item else _layer_frames
    previous = None
    try:
        with closing(frames(project,root,item,clock)) as source:
            for tick, t, image in source:
                if times and t <= times[-1]:
                    raise _Uncertain("nonMonotonicPts", "显示时间戳不严格递增")
                h, w = image.shape
                scale = min(1., 256/max(w,h))
                crop = cv2.resize(image, (max(1,round(w*scale)),max(1,round(h*scale))), interpolation=cv2.INTER_AREA)
                if min(crop.shape) < 12:
                    raise _Uncertain("smallRegion", "区域过窄，无法辨认运动")
                if previous is not None:
                    if previous.shape != crop.shape:
                        raise _Uncertain("resolutionChanged", "区间内测量分辨率发生变化")
                    shift, ratio = _translation(previous, crop)
                    shifts.append(shift)
                    support.append(ratio)
                else:
                    clock["regionPixels"] = list(crop.shape[::-1])
                times.append(t)
                ticks.append(tick)
                previous = crop
        result.update(_events(item,ticks,times,shifts,support,clock), status="measured")
    except _Uncertain as exc:
        result.update(status="inconclusive", code=exc.code, reason=str(exc), checked=len(times))
    except (OSError, av.error.FFmpegError, cv2.error):
        result.update(status="inconclusive", code="decode", reason="无法可靠读取该窗口的本地画面")
    return result


def _audio(project, root, item, measured):
    from .rhythm import analyze

    track = next(t for t in project.audio.tracks if "audio:"+t.id == item["audio"])
    data = analyze(project, root, dict(target=item["audio"], start=max(item["start"],track.start),
                                      end=min(item["end"],track.start+track.dur), details=True))
    offsets = {}
    for name, event in measured["events"].items():
        hits = [r["time"] for r in data["onsets"] if event and abs(r["time"]-event["seconds"]) <= .12]
        if len(hits) == 1:
            offsets[name] = dict(onset=hits[0], visualMinusAudioMs=round(1000*(event["seconds"]-hits[0]),2),
                                 visualBracketMs=event["bracketMs"])
    return dict(status="measured" if offsets else "inconclusive", matches=offsets, audioStepMs=10)


def _compare(reference, target):
    result = {}
    for name, a in reference["events"].items():
        b = target["events"][name]
        if not a or not b:
            result[name] = None
            continue
        delta = round((b["fromStart"]-a["fromStart"])*1000,3)
        low = round((b["interval"][0]-a["interval"][1])*1000,3)
        high = round((b["interval"][1]-a["interval"][0])*1000,3)
        timing = "later" if low > 0 else "earlier" if high < 0 else "unresolved"
        result[name] = dict(deltaMs=delta, timing=timing, rangeMs=[low,high],
                            resolutionMs=round((high-low)/2,3),
                            fractionDelta=round(b["fraction"]-a["fraction"],5))
    return result


def report(path, project, options, *, tasks=None):
    """No project mutation, clip rendering to disk, media lookup by name or returned frame data."""
    if not isinstance(options, dict) or options.keys()-{"reference","target"} or "reference" not in options:
        raise ValueError("options 需要 reference，可选 target")
    project = Project.model_validate(project)
    reference = _scope(project, options["reference"], reference=True)
    target = _scope(project, options["target"], reference=False) if "target" in options else None
    result = dict(reference=_measure(project,path.parent,reference),
                  units="区间内秒数，位移按区域宽高归一化，峰速单位为区域长度/秒",
                  limits="仅估计单一主体平移。宽峰、边界未覆盖及画面叠字会降低时间精度，不能证明逐帧同步。")
    result["status"] = result["reference"]["status"]
    if target and result["status"] == "measured":
        result["target"] = measured = _measure(project,path.parent,target)
        if measured["status"] == "measured":
            if "audio" in target:
                measured["audioTiming"] = _audio(project,path.parent,target,measured)
            result.update(status="compared", comparison=_compare(result["reference"], measured),
                          comparisonBasis="相对各自窗口起点，正值为目标较晚，负值为目标较早")
        else:
            result["status"] = "inconclusive"
    elif target:
        result["target"] = dict(**target, status="skipped", reason="参考动作证据不足，未再读取比较对象")
    return result
