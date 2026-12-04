"""Typed project documents and reference validation."""

import json
import re
from pathlib import Path, PureWindowsPath
from typing import Annotated, Generic, Literal, TypeVar

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator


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
T = TypeVar("T", float, Point)


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, allow_inf_nan=False)


class Key(Model, Generic[T]):
    t: Time
    v: T
    ease: Ease = "linear"


class Keys(Model, Generic[T]):
    k: list[Key[T]] = Field(min_length=1)
    loop: Literal["repeat", "pingpong"] | None = None

    @model_validator(mode="after")
    def ordered(self):
        if any(b.t <= a.t for a, b in zip(self.k, self.k[1:])):
            raise ValueError("keyframe times must be strictly increasing")
        return self


Scalar = float | Keys[float]
Vector = Point | Keys[Point]


class Canvas(Model):
    width: Size
    height: Size


class Meta(Model):
    title: str = "MotionForge"
    designCanvas: Canvas
    renderCanvas: Canvas
    fps: Annotated[float, Field(gt=0, le=240)] = 30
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


class Asset(Model):
    type: Literal["video", "image", "audio"]
    src: Source
    fps: Positive | None = None
    duration: Positive | None = None


class Transform(Model):
    x: Scalar = 0
    y: Scalar = 0
    anchor: Point = (0, 0)
    scale: Vector = (100, 100)
    rotation: Scalar = 0
    skew: Scalar = 0
    opacity: Scalar = 100


class Mask(Model):
    path: str
    inverted: bool = False


class Effect(Model):
    type: Literal["blur", "drop_shadow", "shadow", "glow", "tint", "ramp", "hue_saturation"]
    color: Color = "#000000"
    color2: Color = "#FFFFFF"
    opacity: Unit = 1
    angle: float = 135
    distance: float = 0
    blur: Time = 0
    radius: Time | None = None
    start: Point = (0, 0)
    end: Point = (0, 100)
    hue: float = 0
    saturation: Annotated[float, Field(ge=-1)] = 0


class Stroke(Model):
    color: Color
    width: Positive = 1
    cap: Literal["butt", "round", "square"] = "butt"
    join: Literal["miter", "round", "bevel"] = "miter"
    dash: list[Positive] = Field(default_factory=list)
    dashOffset: float = 0


class Trim(Model):
    start: Scalar = 0
    end: Scalar = 100
    offset: Scalar = 0


class TextFrom(Model):
    x: float = 0
    y: float = 0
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
    angle: float = 25
    width: Positive = 180
    color: Color = "#FFFFFF"
    opacity: Unit = 0.85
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


class Layer(Model):
    id: str = Field(min_length=1)
    name: str = ""
    group: str | None = None
    type: Literal["null", "solid", "image", "video", "shape", "text", "precomp"]
    start: Time = Field(alias="in", default=0)
    out: Positive | None = None
    enabled: bool = True
    parent: str | None = None
    baseMatrix: Matrix | None = None
    transform: Transform = Field(default_factory=Transform)
    width: Positive | None = None
    height: Positive | None = None
    assetId: str | None = None
    fit: Literal["cover", "contain", "stretch", "native"] | None = None
    mediaStart: Time = 0
    playbackRate: float = 1
    loop: bool = False
    compId: str | None = None
    collapse: bool = False
    path: str | None = None
    fillRule: Literal["nonzero", "evenodd"] = "nonzero"
    fill: Color | None = None
    stroke: Stroke | None = None
    trim: Trim | None = None
    text: str | None = None
    fontId: str | None = None
    fontSize: Positive = 48
    fontWeight: Annotated[float, Field(ge=1, le=1000)] | None = None
    letterSpacing: float = 0
    lineHeight: Positive = 1.2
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


class Track(Model):
    id: str
    group: Literal["BGM", "SFX"]
    assetId: str
    start: Time = 0
    dur: Positive
    mediaStart: Time = 0
    gainDb: float = 0
    fadeIn: Time = 0
    fadeOut: Time = 0
    enabled: bool = True
    comment: str = ""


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
    schemaVersion: Literal["1.0"]
    meta: Meta
    fonts: dict[str, FontSpec] = Field(default_factory=dict)
    assets: dict[str, Asset] = Field(default_factory=dict)
    compositions: dict[str, Composition]
    audio: Audio = Field(default_factory=Audio)
    aeOnlyHints: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def references(self):
        if "main" not in self.compositions:
            raise ValueError("compositions.main is required")
        comps = {}
        for cid, comp in self.compositions.items():
            ids = {layer.id for layer in comp.layers}
            if len(ids) != len(comp.layers):
                raise ValueError(f"compositions.{cid}.layers contains duplicate IDs")
            for layer in comp.layers:
                loc = f"compositions.{cid}.layers.{layer.id}"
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
        ids = set()
        for track in self.audio.tracks:
            asset = self.assets.get(track.assetId)
            if not asset or asset.type != "audio":
                raise ValueError(f"audio.tracks.{track.id}.assetId: audio asset required")
            if track.id in ids:
                raise ValueError(f"audio.tracks.{track.id}: duplicate ID")
            if track.fadeIn > track.dur or track.fadeOut > track.dur:
                raise ValueError(f"audio.tracks.{track.id}: fades cannot exceed duration")
            ids.add(track.id)
        return self


def read_spec(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def load_project(path: Path) -> Project:
    return Project.model_validate(read_spec(path))


def resolve_asset(root: Path, source: str) -> Path:
    directory = root.resolve()
    path = (directory / source).resolve(strict=True)
    if not path.is_relative_to(directory) or not path.is_file():
        raise ValueError(f"{source}: expected a file within {directory}")
    return path
