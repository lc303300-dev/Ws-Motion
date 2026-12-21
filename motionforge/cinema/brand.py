"""Reusable, time-addressable Cinema presets. No task-specific files or GPU imports at discovery."""
from itertools import chain
from pathlib import Path
from typing import Annotated, Literal

import av
import cv2
import numpy as np
from PIL import Image, ImageOps
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from motionforge.schema.project import Source, resolve_asset

from . import brand_glsl as shader


class Shot(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    bpm: float = Field(default=120, ge=20, le=320)
    beats: int = Field(default=8, ge=1, le=128)
    accent: str = Field(default="#FF3217", pattern=r"^#[0-9A-Fa-f]{6}$")
    intensity: float = Field(default=1, ge=0, le=1.5)

    @property
    def duration(self):
        return self.beats * 60 / self.bpm


class Metal(Shot):
    effect: Literal["metal"]
    logo: Source


class Pulse(Shot):
    effect: Literal["pulse"]
    music: Source
    audioStart: float = Field(default=0, ge=0, le=86400)
    background: Source | None = None


class Cards(Shot):
    cards: list[Source] = Field(min_length=1, max_length=128)
    cardAspect: float = Field(default=.5, ge=.25, le=2)


class Roll(Cards):
    effect: Literal["roll"]
    travel: int = Field(default=16, ge=1, le=128)
    land: int = Field(default=0, ge=0)


class Assemble(Cards):
    effect: Literal["assemble"]
    logo: Source
    seed: int = Field(default=442, ge=0, le=2**32-1)
    density: int = Field(default=120, ge=32, le=320)


PRESET = TypeAdapter(Annotated[Metal | Roll | Pulse | Assemble, Field(discriminator="effect")])


def logo_mask(path):
    """Alpha or a light-on-black luminance mask, tightly cropped in display orientation."""
    with Image.open(path) as src:
        im = ImageOps.exif_transpose(src).convert("RGBA")
        alpha = im.getchannel("A")
        mask = im.convert("L") if alpha.getextrema() == (255, 255) else alpha
    if mask.getextrema()[1] < 128 or mask.getextrema()[0] >= 128:
        raise ValueError("Logo needs transparency or a light silhouette on black")
    bounds = mask.point(lambda v: 255 if v >= 8 else 0).getbbox()
    return mask.crop(bounds)


def logo_distance(mask):
    """Square SDF in world units, with room around the bevel and the camera ray."""
    im = Image.new("L", (768, 768))
    mark = ImageOps.contain(mask, (640, 640), Image.Resampling.LANCZOS)
    im.paste(mark, ((768-mark.width)//2, (768-mark.height)//2))
    inside = (np.asarray(im) >= 128).astype("u1")
    if not inside.any():
        raise ValueError("Logo strokes too thin to extrude")

    def distance(binary):
        return cv2.distanceTransform(binary, cv2.DIST_L2, cv2.DIST_MASK_PRECISE)

    return cv2.GaussianBlur(distance(1-inside)-distance(inside), (5, 5), .95) / 640


def destinations(mask, card_aspect, seed, density=120):
    """One card per covered cell. Coordinates are fractions of the fitted logo size."""
    cols = min(density, max(8, round(density * mask.width / mask.height / card_aspect)))
    rows = min(density, max(4, round(cols * card_aspect * mask.height / mask.width)))
    y, x = np.nonzero(np.asarray(mask.resize((cols, rows), Image.Resampling.LANCZOS)) >= 85)
    if not len(x):
        raise ValueError("Logo needs thicker strokes for the card grid")
    seeds = np.random.default_rng(seed).random((len(x), 4))
    data = np.column_stack(((x+.5)/cols-.5, (y+.5)/rows-.5, seeds))
    return data.astype("f4"), (cols, rows)


def envelope(path, start, duration):
    """10 ms RMS at the selected audio offset. Silence stays silent; pad a short tail."""
    rate = 12000
    count = int(np.ceil(duration * 100))
    pcm = np.zeros(count * 120, dtype="f4")
    skip = round(start * rate)
    written = 0
    with av.open(str(path)) as src:
        if not src.streams.audio:
            raise ValueError("Expected an audio track")
        resample = av.AudioResampler(format="flt", layout="mono", rate=rate)
        for frame in chain(src.decode(audio=0), [None]):
            for block in resample.resample(frame):
                samples = block.to_ndarray().ravel()
                drop = min(skip, len(samples))
                skip -= drop
                take = min(len(samples)-drop, len(pcm)-written)
                pcm[written:written+take] = samples[drop:drop+take]
                written += take
            if written == len(pcm):
                break
    if not written:
        raise ValueError("audioStart is beyond the end of the audio")
    rms = np.sqrt(np.mean(pcm.reshape(-1, 120)**2, axis=1))
    return np.clip(rms / max(.001, float(np.percentile(rms[:(written+119)//120], 98))), 0, 1).astype("f4")


def _cards(ctx, paths, aspect):
    # Array slices keep the mipmaps of adjacent posters separate during fast movement.
    height = min(1024, int(np.sqrt(32_000_000 / len(paths) / aspect)))
    size = round(height * aspect), height
    tex = ctx.texture_array((*size, len(paths)), 3)
    for i, path in enumerate(paths):
        with Image.open(path) as src:
            image = ImageOps.fit(ImageOps.exif_transpose(src).convert("RGB"), size, Image.Resampling.LANCZOS)
        tex.write(image.tobytes(), viewport=(0, 0, i, *size, 1))
    tex.build_mipmaps()
    tex.repeat_x = tex.repeat_y = False
    return tex


def _setup(stage, shot, root):
    import moderngl as gl
    from .render import set_values

    def asset(name):
        return resolve_asset(root, name)

    ctx = stage.ctx
    textures = {}
    uniforms = dict(aspect=stage.aspect, strength=shot.intensity,
                    accent=tuple((n/255)**2.2 for n in bytes.fromhex(shot.accent[1:])))
    cloud = None
    if isinstance(shot, Roll):
        if shot.land >= len(shot.cards):
            raise ValueError("land is a zero-based index into cards")
        uniforms.update(travel=shot.travel, land=shot.land)
    if isinstance(shot, Cards):
        textures["cards"] = _cards(ctx, [asset(p) for p in shot.cards], shot.cardAspect)
        uniforms.update(cardAspect=shot.cardAspect, cardCount=len(shot.cards))
    if isinstance(shot, (Metal, Assemble)):
        mask = logo_mask(asset(shot.logo))
        if isinstance(shot, Metal):
            field = logo_distance(mask)
            textures["field"] = ctx.texture(field.shape[::-1], 1, field, dtype="f4")
        else:
            textures["logo"] = ctx.texture(mask.size, 1, mask.tobytes())
            textures["logo"].build_mipmaps()
            vertices, grid = destinations(mask, shot.cardAspect, shot.seed, shot.density)
            scale = .73 * min(stage.aspect / mask.width, 1 / mask.height)
            uniforms.update(logoSize=(mask.width*scale, mask.height*scale), grid=grid)
            program = ctx.program(vertex_shader=shader.CLOUD_VERTEX, fragment_shader=shader.CLOUD_FRAGMENT)
            cloud = ctx.vertex_array(program, [(ctx.buffer(vertices), "2f 4f /i", "dest", "seed")])
    if isinstance(shot, Pulse):
        values = envelope(asset(shot.music), shot.audioStart, shot.duration)
        textures["levels"] = ctx.texture((len(values), 1), 1, values, dtype="f4")
        if shot.background:
            with Image.open(asset(shot.background)) as src:
                bg = ImageOps.fit(ImageOps.exif_transpose(src).convert("RGB"), stage.size)
            textures["backdrop"] = ctx.texture(bg.size, 3, bg.tobytes())
            textures["backdrop"].build_mipmaps()
        else:
            textures["backdrop"] = ctx.texture((1, 1), 3, bytes(3))

    screen = stage.screen(shader.HEADER + shader.EFFECTS[shot.effect])
    for unit, (name, tex) in enumerate(textures.items(), 2):
        tex.repeat_x = tex.repeat_y = False
        uniforms[name] = unit
    stage.fx.update(aperture=0., bloom=.26, grain=.005, dispersion=.002)

    def draw(seconds):
        u = min(1., max(0., seconds / shot.duration))
        uniforms.update(u=u, beat=u*shot.beats, jitter=stage.jitter)
        for name, tex in textures.items():
            tex.use(uniforms[name])
        if cloud is not None:
            with stage.nested("brand.cards") as target:
                ctx.enable(gl.DEPTH_TEST)
                set_values(cloud.program, uniforms)
                cloud.render(gl.TRIANGLE_STRIP, vertices=4, instances=len(vertices))
                ctx.disable(gl.DEPTH_TEST)
            target.color.use(6)
            uniforms["cloud"] = 6
        set_values(screen.program, uniforms)
        screen.render(vertices=3)

    return draw


def load_preset(stage, source: Path):
    """A JSON recipe and its media share a directory. There is no Python evaluation."""
    shot = PRESET.validate_json(source.read_text(encoding="utf-8"))
    return _setup(stage, shot, source.parent)
