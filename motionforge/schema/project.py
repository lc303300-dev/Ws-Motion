"""Typed project documents and reference validation."""

import re
from pathlib import Path, PureWindowsPath
from typing import Annotated, Generic, Literal, TypeVar

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationInfo, model_validator

from motionforge.core.defaults import DEFAULT_FPS
from motionforge.io import read_spec
from motionforge.schema.scene3d import Scene3D, SceneID
from motionforge.schema.finish_mix import Mix
from motionforge.schema.story import Shot, validate_story
from motionforge.schema.drama import Episode, validate_drama
from motionforge.schema.cue_links import DEFER_CUE_PROJECTION, CueBinding, CueRef, CueSource, validate_cue_links


def validate_ease(value: str) -> str:
    if value in {"linear", "hold", "bounce", "elastic", "ease", "ease-in", "ease-out", "ease-in-out"}:
        return value
    match = re.fullmatch(r"(cubic|elastic|bounce|loop)\(([^()]*)\)", value)
    if match:
        import math

        try:
            numbers = tuple(float(item) for item in match[2].split(",")) if match[2].strip() else ()
        except ValueError:
            numbers = (float("nan"),)
        kind = match[1]
        if all(math.isfinite(n) for n in numbers):
            if kind == "cubic" and len(numbers) == 4 and all(0 <= numbers[i] <= 1 for i in (0, 2)):
                return value
            if kind == "elastic" and len(numbers) == 2 and numbers[0] > 0 and numbers[1] > 0:
                return value
            if kind == "bounce" and not numbers:
                return value
            if kind == "loop" and len(numbers) <= 1 and (not numbers or numbers[0] >= 1):
                return value
    raise ValueError(f"unsupported or malformed easing: {value}")


def relative_source(value: str) -> str:
    path = PureWindowsPath(value)
    if not path.parts or path.anchor or ".." in path.parts or any(":" in part for part in path.parts):
        raise ValueError("expected a path within the project")
    return path.as_posix()


Color = Annotated[str, Field(pattern=r"^#[\da-fA-F]{6}([\da-fA-F]{2})?$")]
Source = Annotated[str, AfterValidator(relative_source)]
Ease = Annotated[str, AfterValidator(validate_ease)]
Time = Annotated[float, Field(ge=0)]
Positive = Annotated[float, Field(gt=0)]
Unit = Annotated[float, Field(ge=0, le=1)]
Size = Annotated[int, Field(gt=0, le=16384)]
Point = tuple[float, float]
Matrix = tuple[float, float, float, float, float, float]
T = TypeVar("T")


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, allow_inf_nan=False)


class Key(Model, Generic[T]):
    t: Time
    v: T
    ease: Ease = "linear"


class MotionReference(Model):
    target: str
    path: str
    samples: list[Key[float]] = Field(min_length=1, max_length=20002)
    loop: Literal["repeat", "pingpong"] | None = None


class MotionDynamics(Model):
    frequency: float = Field(default=3, ge=.01, le=120)
    damping: float = Field(default=.8, ge=0, le=10)
    initial: float | None = None
    velocity: float = 0


class MotionRecipe(Model):
    """Authoring metadata only. Playback always uses the compiled keys."""
    expression: str = Field(min_length=1, max_length=512)
    params: dict[str, float]
    start: Time
    end: Positive
    index: int = Field(ge=0)
    count: int = Field(gt=0)
    source: float | list[Key[float]]
    sourceLoop: Literal["repeat", "pingpong"] | None = None
    sourceOffset: float = 0
    reference: MotionReference | None = None
    dynamics: MotionDynamics | None = None
    signature: str


class Keys(Model, Generic[T]):
    k: list[Key[T]] = Field(min_length=1)
    loop: Literal["repeat", "pingpong"] | None = None
    recipe: MotionRecipe | None = None

    @model_validator(mode="after")
    def ordered(self):
        if self.recipe and not isinstance(self.k[0].v, (int, float)):
            raise ValueError("motion recipes require scalar keyframes")
        if any(b.t <= a.t for a, b in zip(self.k, self.k[1:])):
            raise ValueError("keyframe times must be strictly increasing")
        if isinstance(self.k[0].v, tuple) and any(len(key.v) != len(self.k[0].v) for key in self.k):
            raise ValueError("vector keys must have equal lengths")
        return self


def compatible_paths(track):
    from motionforge.core.paths import contours
    def signature(path):
        try:
            parts = contours(path)
        except (ValueError, IndexError, KeyError, AssertionError, TypeError) as exc:
            raise ValueError("invalid SVG path") from exc
        if not parts:
            raise ValueError("empty SVG path")
        return [(len(part.curves), part.closed) for part in parts]
    if isinstance(track, Keys):
        for a, b in zip(track.k, track.k[1:]):
            if signature(a.v) != signature(b.v) and a.ease != "hold":
                raise ValueError("path morph needs matching contours and segments or hold easing")
        signature(track.k[0].v)
    return track


PathTrack = Annotated[str | Keys[str], AfterValidator(compatible_paths)]
ColorTrack = Color | Keys[Color]
PositiveTrack = Positive | Keys[Positive]
Dash = Annotated[tuple[Positive, ...], Field(min_length=1)]
Scalar = float | Keys[float]
Vector = Point | Keys[Point]
Blend = Literal[
    "normal", "multiply", "screen", "overlay", "darken", "lighten", "color-dodge", "color-burn",
    "hard-light", "soft-light", "difference", "exclusion", "hue", "saturation", "color", "luminosity",
    "add", "linear-burn", "linear-dodge", "linear-light", "vivid-light", "pin-light", "hard-mix",
    "subtract", "divide", "darker-color", "lighter-color", "dissolve", "dancing-dissolve",
    "classic-color-dodge", "classic-color-burn", "classic-difference",
    "stencil-alpha", "stencil-luma", "silhouette-alpha", "silhouette-luma",
]


class Canvas(Model):
    width: Size
    height: Size


class Meta(Model):
    title: str = "MotionForge"
    designCanvas: Canvas
    renderCanvas: Canvas
    fps: Annotated[float, Field(gt=0, le=240)] = DEFAULT_FPS
    duration: Positive
    backgroundColor: Color = "#000000"
    transparent: bool = False
    colorSpace: Literal["sRGB"] = "sRGB"
    stillWindows: list[tuple[Time, Time]] = Field(default_factory=list)
    motionWindows: list[tuple[Time, Time]] = Field(default_factory=list)

    @model_validator(mode="after")
    def windows(self):
        for start, end in self.stillWindows + self.motionWindows:
            if not start < end <= self.duration:
                raise ValueError("verification windows must be increasing and lie inside meta.duration")
        return self


class FontSpec(Model):
    family: str
    file: Source | None = None
    subsetFile: Source | None = None
    faceIndex: Annotated[int, Field(ge=0)] = 0
    aePostScriptName: str | None = None
    fallbacks: list[str] = Field(default_factory=list)


class NeuralSettings(Model):
    passes: int = Field(default=2, ge=1, le=4)
    strength: float = Field(default=.7, gt=0, le=2)
    tone: Unit = .8
    structure: Unit = .7
    original: float = Field(default=.2, ge=0, lt=1)
    flow: Literal["High", "Medium", "Low"] = "High"
    profile: Literal["a", "b"] = "b"
    style: Literal[0, 1, 2] = 0


class NeuralReceipt(Model):
    sourceId: str
    settings: NeuralSettings


class Asset(Model):
    type: Literal["video", "image", "audio"]
    src: Source
    sourceKey: Annotated[str, Field(pattern=r"^[a-f0-9]{24}$")] | None = None
    inputLut: Source | None = None
    cameraSync: Source | None = None
    neural: NeuralReceipt | None = None
    fps: Positive | None = None
    duration: Positive | None = None

    @model_validator(mode="after")
    def camera_source(self):
        if (self.sourceKey or self.inputLut) and self.type != "video":
            raise ValueError("只有视频可登记原片或输入 LUT")
        if self.cameraSync and self.type != "video":
            raise ValueError("cameraSync requires a video asset")
        return self


class Transform(Model):
    x: Scalar = 0
    y: Scalar = 0
    anchor: Vector = (0, 0)
    scale: Vector = (100, 100)
    rotation: Scalar = 0
    skew: Scalar = 0
    opacity: Scalar = 100


class Mask(Model):
    path: PathTrack
    inverted: bool = False


class Effect(Model):
    type: Literal["blur", "drop_shadow", "shadow", "glow", "tint", "ramp", "hue_saturation"]
    color: ColorTrack = "#000000"
    color2: ColorTrack = "#FFFFFF"
    opacity: Unit | Keys[Unit] = 1
    angle: Scalar = 135
    distance: Scalar = 0
    blur: Time | Keys[Time] = 0
    radius: Time | Keys[Time] | None = None
    start: Vector = (0, 0)
    end: Vector = (0, 100)
    hue: Scalar = 0
    saturation: Scalar = 0

    @model_validator(mode="after")
    def valid_saturation(self):
        values = self.saturation
        if (min(k.v for k in values.k) if isinstance(values, Keys) else values) < -1:
            raise ValueError("saturation must be at least -1")
        return self

    @property
    def tracks(self):
        return {name: value for name, value in self if isinstance(value, Keys)}


class Stroke(Model):
    color: ColorTrack
    width: PositiveTrack = 1
    cap: Literal["butt", "round", "square"] = "butt"
    join: Literal["miter", "round", "bevel"] = "miter"
    dash: list[Positive] | Keys[Dash] = Field(default_factory=list)
    dashOffset: Scalar = 0


class Trim(Model):
    start: Scalar = 0
    end: Scalar = 100
    offset: Scalar = 0


class TextFrom(Model):
    x: float = 0
    y: float = 0
    scale: Point = (100, 100)
    rotation: float = 0
    opacity: Annotated[float, Field(ge=0, le=100)] = 100


class TextAnimator(Model):
    by: Literal["char", "word"] = "char"
    stagger: Time = 0
    duration: Positive = 0.3
    ease: Ease = "linear"
    start: Time = 0
    initial: TextFrom = Field(alias="from", default_factory=TextFrom)


class Shimmer(Model):
    enabled: bool = True
    angle: Scalar = 25
    width: PositiveTrack = 180
    color: ColorTrack = "#FFFFFF"
    opacity: Unit | Keys[Unit] = 0.85
    progress: Scalar = 0


class PositionedText(Model):
    text: str
    x: float
    baseline: float
    # Absolute positions in the layer's local coordinates, indexed by character.
    glyphX: list[float] | None = None
    glyphY: list[float] | None = None
    glyphIds: list[Annotated[int, Field(ge=0)]] | None = None

    @model_validator(mode="after")
    def positions_match_text(self):
        if self.glyphIds is not None and self.glyphX is None:
            raise ValueError("glyphIds requires glyphX")
        for name in ("glyphX", "glyphY", "glyphIds"):
            entries = getattr(self, name)
            if entries is not None and len(entries) != len(self.text):
                raise ValueError(f"{name} length must match the number of characters")
        return self


class SourceInk(Model):
    assetId: str
    x: float
    y: float
    width: Positive
    height: Positive


GRADE_TYPES = ("video", "image", "precomp")


class ClipGrade(Model):
    inputLut: Source | None = None
    inputAmount: Unit = 1
    enabled: bool = True
    exposure: float = Field(default=0, ge=-3, le=3)
    contrast: float = Field(default=0, ge=-100, le=100)
    saturation: float = Field(default=0, ge=-100, le=100)
    temperature: float = Field(default=0, ge=-100, le=100)
    tint: float = Field(default=0, ge=-100, le=100)
    highlights: float = Field(default=0, ge=-100, le=100)
    shadows: float = Field(default=0, ge=-100, le=100)
    curves: dict[Literal["rgb", "r", "g", "b"], list[tuple[Unit, Unit]]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_curves(self):
        for points in self.curves.values():
            if not 2 <= len(points) <= 16 or points[0][0] != 0 or points[-1][0] != 1:
                raise ValueError("曲线需要 2 至 16 个控制点，输入须覆盖 0 到 1")
            if any(b[0] <= a[0] for a, b in zip(points, points[1:])):
                raise ValueError("曲线输入必须严格递增")
        return self


class Adjustment(Model):
    id: str
    kind: Literal["lut", "neural"]
    start: Time
    end: Positive
    enabled: bool = True
    amount: Unit = 1
    lut: Source | None = None
    settings: NeuralSettings | None = None


class Shutter(Model):
    """Degrees relative to the existing nominal frame time, measured at exposure centre."""
    angle: float = Field(default=180, strict=True, ge=0, le=360)
    phase: float = Field(default=0, strict=True, ge=-180, le=180)
    samples: int = Field(default=4, strict=True, ge=1, le=16)

    @property
    def active(self):
        return self.angle > 0 and self.samples > 1


class TransitionOut(Model):
    to: str = Field(min_length=1)
    frames: int = Field(strict=True, ge=3)
    kind: Literal["dissolve", "wipe-left", "wipe-right", "wipe-up", "wipe-down"] = "dissolve"


class Layer(Model):
    grade: ClipGrade | None = None
    finishMix: Mix | None = None
    id: str = Field(min_length=1)
    name: str = ""
    group: str | None = None
    type: Literal["null", "solid", "image", "video", "shape", "text", "precomp"]
    start: Time = Field(alias="in", default=0)
    out: Positive | None = None
    enabled: bool = True
    excludeFromAlpha: bool = False
    parent: str | None = None
    blend: Blend = "normal"
    baseMatrix: Matrix | None = None
    transform: Transform = Field(default_factory=Transform)
    shutter: Shutter | None = Field(default=None, exclude_if=lambda value: value is None)
    transitionOut: TransitionOut | None = Field(default=None, exclude_if=lambda value: value is None)
    cueBinding: CueBinding | None = Field(default=None, exclude_if=lambda value: value is None)
    cueRef: CueRef | None = Field(default=None, exclude_if=lambda value: value is None)
    width: Positive | None = None
    height: Positive | None = None
    assetId: str | None = None
    fit: Literal["cover", "contain", "stretch", "native"] | None = None
    mediaStart: Time = 0
    playbackRate: float = 1
    reverseTrim: float = 0
    loop: bool = False
    timeRemap: Keys[Time] | None = None
    compId: str | None = None
    collapse: bool = False
    path: PathTrack | None = None
    fillRule: Literal["nonzero", "evenodd"] = "nonzero"
    fill: ColorTrack | None = None
    stroke: Stroke | None = None
    trim: Trim | None = None
    text: str | None = None
    fontId: str | None = None
    fontSize: PositiveTrack = 48
    fontWeight: Annotated[float, Field(ge=1, le=1000)] | None = None
    letterSpacing: Scalar = 0
    lineHeight: PositiveTrack = 1.2
    align: Literal["left", "center", "right", "justify"] = "left"
    maxWidth: Positive | None = None
    glyphScale: tuple[Positive, Positive] = (1, 1)
    positionedText: list[PositionedText] | None = None
    sourceInk: SourceInk | None = None
    preferFullFont: bool = False
    textAnimator: TextAnimator | None = None
    shimmer: Shimmer | None = None
    masks: list[Mask] = Field(default_factory=list)
    effects: list[Effect] = Field(default_factory=list)
    aeFallback: Literal["bake_png"] | None = None
    aeOnlyHints: list[str] = Field(default_factory=list)

    @property
    def source_positions(self):
        if self.positionedText and not self.preferFullFont:
            original = "\n".join(row.text for row in self.positionedText)
            if self.text == original:
                return self.positionedText
        return None

    @model_validator(mode="after")
    def required_fields(self):
        if self.grade is not None and self.type not in GRADE_TYPES:
            raise ValueError("仅视频、图片和预合成片段支持独立调色")
        if self.cueBinding and self.type != "video" or self.cueRef and self.type != "text":
            raise ValueError("视频层可绑定源字幕，只有文字层可记录字幕条目引用")
        if self.shutter and self.shutter.active:
            if self.type in {"null", "precomp"} or self.blend != "normal" or self.effects:
                raise ValueError(f"{self.id}: 快门需要普通混合且无图层特效的独立二维画面")
        if self.finishMix is not None and self.type != "video":
            raise ValueError("仅视频片段支持神经精修")
        if self.reverseTrim and (self.playbackRate >= 0 or self.type not in {"video", "precomp"}):
            raise ValueError("reverseTrim needs reverse playback")
        if self.positionedText and not self.preferFullFont and any(
                isinstance(v, Keys) for v in (self.fontSize, self.lineHeight, self.letterSpacing)):
            raise ValueError("animated typography needs free layout, set preferFullFont to true")
        if self.timeRemap is not None:
            if self.type not in {"video", "precomp"}:
                raise ValueError("timeRemap requires a video or precomp")
            if self.mediaStart or self.playbackRate != 1:
                raise ValueError("timeRemap uses absolute source seconds, omit mediaStart and playbackRate")
        required = {"shape": ("path",), "image": ("assetId",), "video": ("assetId",),
                    "text": ("text", "fontId"), "precomp": ("compId",)}
        for field in required.get(self.type, ()):
            if getattr(self, field) is None:
                raise ValueError(f"{self.id}: {field} is required for {self.type} layers")
        if self.out is not None and self.out <= self.start:
            raise ValueError(f"{self.id}: out must be greater than in")
        return self


class Composition(Canvas):
    duration: Positive
    layers: list[Layer]


class GainPoint(Model):
    """dB offset at a clip-local timeline time, independent of source trim."""
    t: Time
    db: float = Field(ge=-144, le=48)


class BandDuck(Model):
    lowHz: float = Field(ge=120, le=11700)
    highHz: float = Field(ge=420, le=12000)
    envelope: list[GainPoint] = Field(min_length=1, max_length=8192)

    @model_validator(mode="after")
    def band(self):
        if self.highHz-self.lowHz < 300:
            raise ValueError("频段让位至少需覆盖 300 Hz")
        if any(point.db > 0 for point in self.envelope):
            raise ValueError("频段让位只能降低该频带的增益")
        return self


class Track(Model):
    id: str
    group: Literal["BGM", "SFX"]
    assetId: str
    start: Time = 0
    dur: Positive
    mediaStart: Time = 0
    gainDb: float = 0
    gainEnvelope: list[GainPoint] = Field(default_factory=list, max_length=8192)
    duckEnvelope: list[GainPoint] = Field(default_factory=list, max_length=8192)
    bandDuck: BandDuck | None = Field(default=None, exclude_if=lambda value: value is None)
    syncLayerId: str | None = Field(default=None, min_length=1)
    cueBinding: CueBinding | None = Field(default=None, exclude_if=lambda value: value is None)
    fadeIn: Time = 0
    fadeOut: Time = 0
    enabled: bool = True
    comment: str = ""

    @model_validator(mode="after")
    def audio_controls(self):
        if self.cueBinding and self.group != "SFX":
            raise ValueError("对白字幕请绑定 SFX 音轨")
        for points in (self.gainEnvelope, self.duckEnvelope, self.bandDuck.envelope if self.bandDuck else ()):
            if points and (points[-1].t > self.dur + 1e-9 or
                           any(b.t <= a.t for a, b in zip(points, points[1:]))):
                raise ValueError("包络关键帧需按片段局部秒严格递增，且不能超过片段时长")
        if any(point.db > 0 for point in self.duckEnvelope):
            raise ValueError("让位包络只能降低背景增益")
        if self.syncLayerId and self.group != "SFX":
            raise ValueError("同期声需明确指定 SFX 音轨")
        return self


class Audio(Model):
    tracks: list[Track] = Field(default_factory=list)


def check_cycles(graph: dict[str, tuple[str, ...]], label: str):
    visiting, visited = set(), set()

    def visit(node):
        if node in visiting:
            raise ValueError(f"{label}: cycle at {node}")
        if node not in visited:
            visiting.add(node)
            for target in graph[node]:
                visit(target)
            visiting.remove(node)
            visited.add(node)

    for node in graph:
        visit(node)


class Project(Model):
    story: list[Shot] = Field(default_factory=list)
    drama: list[Episode] = Field(default_factory=list)
    storyFollowTimeline: bool = False
    schemaVersion: Literal["1.0"]
    meta: Meta
    scenes3d: dict[SceneID, Scene3D] = Field(default_factory=dict)
    fonts: dict[str, FontSpec] = Field(default_factory=dict)
    assets: dict[str, Asset] = Field(default_factory=dict)
    cueSources: dict[Annotated[str, Field(min_length=1, max_length=160, pattern=r"\S")], CueSource] = Field(
        default_factory=dict, exclude_if=lambda value: not value)
    compositions: dict[str, Composition]
    audio: Audio = Field(default_factory=Audio)
    adjustments: list[Adjustment] = Field(default_factory=list)
    aeOnlyHints: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def references(self, info: ValidationInfo):
        validate_story(self.story, self.assets)
        validate_drama(self.drama, self.assets)
        if len({a.id for a in self.adjustments}) != len(self.adjustments):
            raise ValueError("效果条 ID 重复")
        ends = {}
        for a in sorted(self.adjustments, key=lambda a: a.start):
            if not ends.get(a.kind, 0) <= a.start < a.end <= self.meta.duration:
                raise ValueError("同类效果条不能重叠或超出时间线")
            if (a.kind == "lut") != bool(a.lut) or (a.kind == "neural") != bool(a.settings):
                raise ValueError("效果条参数不完整")
            ends[a.kind] = a.end
        if "main" not in self.compositions:
            raise ValueError("compositions.main is required")
        for key, asset in self.assets.items():
            if asset.neural:
                source = self.assets.get(asset.neural.sourceId)
                if asset.type != "video" or not source or source.type != "video" or source.neural:
                    raise ValueError(f"assets.{key}: 请保留神经渲染所用的原始视频素材")
        comps = {}
        linked_cues = bool(self.cueSources)
        for cid, comp in self.compositions.items():
            ids = {layer.id for layer in comp.layers}
            if len(ids) != len(comp.layers):
                raise ValueError(f"compositions.{cid}.layers contains duplicate IDs")
            for layer in comp.layers:
                loc = f"compositions.{cid}.layers.{layer.id}"
                if layer.cueRef or layer.cueBinding:
                    if cid != "main":
                        raise ValueError(f"{loc}: 源字幕只支持主合成")
                    linked_cues = True
                if layer.parent is not None and layer.parent not in ids:
                    raise ValueError(f"{loc}.parent: unknown layer {layer.parent}")
                if layer.compId is not None and layer.compId not in self.compositions:
                    raise ValueError(f"{loc}.compId: unknown composition {layer.compId}")
                if layer.assetId is not None:
                    asset = self.assets.get(layer.assetId)
                    if not asset or layer.type in {"image", "video"} and asset.type != layer.type:
                        raise ValueError(f"{loc}.assetId: missing asset or incompatible type for {layer.assetId}")
                if layer.fontId is not None and layer.fontId not in self.fonts:
                    raise ValueError(f"{loc}.fontId: unknown font {layer.fontId}")
                if layer.sourceInk:
                    ink = self.assets.get(layer.sourceInk.assetId)
                    if layer.type != "text" or ink is None or ink.type != "image":
                        raise ValueError(f"{loc}.sourceInk.assetId: image asset required on a text layer")
            check_cycles({layer.id: (layer.parent,) if layer.parent is not None else () for layer in comp.layers},
                         f"compositions.{cid}.layers.parent")
            comps[cid] = tuple(layer.compId for layer in comp.layers if layer.compId is not None)
        check_cycles(comps, "compositions")
        from motionforge.schema.temporal import validate_temporal
        validate_temporal(self)
        ids = set()
        for track in self.audio.tracks:
            asset = self.assets.get(track.assetId)
            if not asset or asset.type != "audio":
                raise ValueError(f"audio.tracks.{track.id}.assetId: audio asset required")
            if track.id in ids:
                raise ValueError(f"audio.tracks.{track.id}: duplicate ID")
            if track.fadeIn > track.dur or track.fadeOut > track.dur:
                raise ValueError(f"audio.tracks.{track.id}: fades cannot exceed duration")
            if track.syncLayerId:
                from motionforge.core.audio_timing import sync_segments
                sync_segments(self, track)
            if track.cueBinding:
                linked_cues = True
            ids.add(track.id)
        if linked_cues and info.context is not DEFER_CUE_PROJECTION:
            validate_cue_links(self)
        return self


def load_project(path: Path) -> Project:
    return Project.model_validate(read_spec(path))


def resolve_asset(root: Path, source: str) -> Path:
    directory = root.resolve()
    path = (directory / source).resolve(strict=True)
    if not path.is_relative_to(directory) or not path.is_file():
        raise ValueError(f"{source}: expected a file within {directory}")
    return path
