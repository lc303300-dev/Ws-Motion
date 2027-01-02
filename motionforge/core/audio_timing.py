"""Validate and sample the positive, studio-authored subset of the picture clock."""

from dataclasses import dataclass

from .easing import cubic_coordinate, ease_parts


@dataclass(frozen=True)
class SyncSegment:
    start: float
    end: float
    source: float
    span: float
    y1: float = 1/3
    y2: float = 2/3

    def position(self, seconds):
        u = (seconds - self.start) / (self.end - self.start)
        return self.source + self.span * cubic_coordinate(u, self.y1, self.y2)

    def speed(self, u):
        return 3 * self.span / (self.end - self.start) * (
            self.y1*(1-u)**2 + 2*(self.y2-self.y1)*u*(1-u) + (1-self.y2)*u**2)

    def speed_range(self):
        # A cubic's velocity is quadratic. Also test any extremum between keys.
        speeds = [self.speed(0), self.speed(1)]
        quadratic = 1 + 3*(self.y1-self.y2)
        if quadratic:
            u = (2*self.y1-self.y2)/quadratic
            if 0 < u < 1:
                speeds.append(self.speed(u))
        return min(speeds), max(speeds)


def sync_segments(project, track):
    """Source seconds relative to track.mediaStart for a whole linked clip."""
    layer = next((item for item in project.compositions["main"].layers if item.id == track.syncLayerId), None)
    if not layer or layer.type != "video":
        raise ValueError(f"audio:{track.id} 需绑定主画面视频层")
    end = layer.out or project.meta.duration
    if abs(track.start-layer.start) > 1e-7 or abs(track.start+track.dur-end) > 1e-7:
        raise ValueError(f"audio:{track.id} 的起止时间需与 layer:{layer.id} 一致，请同步剪辑或解除绑定")
    curve = layer.timeRemap
    if layer.loop or layer.playbackRate <= 0 or (curve and curve.loop):
        raise ValueError("同期声不支持循环、冻结或倒放")
    if not curve:
        segments = [SyncSegment(0, track.dur, 0, track.dur * layer.playbackRate)]
        source_in = layer.mediaStart
    else:
        keys = curve.k
        if (len(keys) < 2 or abs(keys[0].t - layer.start) > 1e-7 or abs(keys[-1].t - end) > 1e-7):
            raise ValueError("同期声变速曲线须完整覆盖视频片段")
        source_in = keys[0].v
        segments = []
        for a, b in zip(keys, keys[1:]):
            kind, params = ease_parts(a.ease)
            if kind == "linear":
                y1, y2 = 1/3, 2/3
            elif (kind == "cubic" and abs(params[0] - 1/3) < 1e-8 and abs(params[2] - 2/3) < 1e-8):
                y1, y2 = params[1], params[3]
            else:
                raise ValueError("同期声仅支持正向线性及剪辑面板的变速曲线")
            start = 0. if a is keys[0] else a.t-layer.start
            stop = track.dur if b is keys[-1] else b.t-layer.start
            if stop <= start:
                raise ValueError("同期声变速点需严格位于视频片段内")
            segments.append(SyncSegment(start, stop, a.v-source_in, b.v-a.v, y1, y2))
    for segment in segments:
        low, high = segment.speed_range()
        if not .099999 <= low <= high <= 10.00001:
            raise ValueError("同期声仅支持 0.1–10× 正向变速，不能冻结或倒放")
    required = segments[-1].source + segments[-1].span
    for key, start in ((track.assetId, track.mediaStart), (layer.assetId, source_in)):
        limit = project.assets[key].duration
        if limit and start + required > limit + 1e-7:
            raise ValueError(f"同期声绑定的素材 {key} 源时长不足")
    return segments
