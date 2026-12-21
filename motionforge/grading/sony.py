"""Full-range Sony XAVC S-Log3 / S-Gamut3.Cine to display-referred SDR."""

from pathlib import Path
from typing import Annotated, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, field_validator

from .colourway import LUMA_W
from .match import balance_yellows

# D65, derived from the S-Gamut3.Cine and BT.709 xy primaries. No white-point shift.
CINE_TO_709 = np.array(
    [
        [1.62694741, -0.54013854, -0.08680887],
        [-0.17851553, 1.41794093, -0.23942540],
        [-0.04443612, -0.19591997, 1.24035608],
    ]
)
Gain = Annotated[FiniteFloat, Field(ge=0.5, le=2)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Zone(Strict):
    shadows: float = Field(0, ge=-0.06, le=0.12)
    mids: float = Field(0, ge=-0.08, le=0.08)
    highlights: float = Field(0, ge=-0.12, le=0.04)
    warmth: float = Field(0, ge=-0.04, le=0.04)
    saturation: float = Field(1, ge=0.6, le=1.4)

    def values(self):
        return (self.shadows, self.mids, self.highlights, self.warmth, self.saturation)


class Look(Strict):
    exposure: float = Field(1, ge=0.25, le=4)
    balance: tuple[Gain, Gain, Gain] = (1, 1, 1)
    saturation: float = Field(1, ge=0.6, le=1.5)
    yellowBalance: float = Field(0, ge=0, le=1)
    grain: float = Field(0, ge=0, le=2)
    skin: Zone = Zone()
    clothes: Zone = Zone()
    environment: Zone = Zone()
    references: list[FiniteFloat] = Field(min_length=1)


class Take(Strict):
    path: Path
    first: int = Field(ge=0)
    stride: Literal[1, 2]
    look: str
    plate: str | None = None
    peopleBounds: tuple[float, float, float, float] | None = None

    @field_validator("peopleBounds")
    @classmethod
    def validate_bounds(cls, value):
        if value is not None:
            l, t, r, b = value
            if not (0 <= l < r <= 1 and 0 <= t < b <= 1):
                raise ValueError("Expected normalized left, top, right, bottom")
        return value


class Finish(Strict):
    version: Literal[1]
    camera: Literal["slog3-sgamut3cine-422-full"]
    reference: Path
    model: Path
    faceModel: Path
    looks: dict[str, Look] = Field(min_length=1)
    assets: dict[str, Take] = Field(min_length=1)


def linearize(code):
    """Sony technical summary, 10-bit code values, 95 = black and 420 = 18%."""
    code = np.asarray(code, dtype=np.float64)
    return np.where(
        code >= 171.2102946929,
        0.19 * 10 ** ((code - 420) / 261.5) - 0.01,
        (code - 95) * 0.01125 / 76.2102946929,
    )


def display(code, look):
    from scipy.interpolate import PchipInterpolator

    rgb = (linearize(code) * look.exposure * look.balance) @ CINE_TO_709.T
    # Compress out-of-gamut chroma around luminance ahead of the shoulder.
    y = (rgb @ LUMA_W)[..., None]
    rgb = y + (rgb - y) * look.saturation
    tone = PchipInterpolator(
        [0, 0.002, 0.006, 0.012, 0.024, 0.055, 0.1, 0.18, 0.35, 0.6, 1, 2, 5, 16, 100],
        [
            0.022,
            0.039,
            0.068,
            0.103,
            0.155,
            0.249,
            0.354,
            0.485,
            0.645,
            0.754,
            0.828,
            0.89,
            0.936,
            0.968,
            0.985,
        ],
    )
    rgb = tone(np.maximum(rgb, 0))
    lum = (rgb @ LUMA_W)[..., None]
    rgb = lum + (rgb - lum) * (1.09 + 0.09 * np.exp(-(((lum - 0.64) / 0.24) ** 2)))
    # Split tone, diminishing toward black, white and near-neutral highlights.
    rgb += (
        np.exp(-(((lum - 0.162) / 0.177) ** 2))
        * np.minimum(1, lum / 0.085)
        * [-0.011, 0.005, 0.013]
    )
    rgb += np.exp(-(((lum - 0.57) / 0.23) ** 2)) * [0.007, 0.002, -0.007]
    rgb = np.clip(rgb, 0, 1).astype("float32")
    return balance_yellows(rgb, look.yellowBalance) if look.yellowBalance else rgb


def cube(look, n=65):
    b, g, r = np.mgrid[0 : 1 : complex(n), 0 : 1 : complex(n), 0 : 1 : complex(n)]
    return np.ascontiguousarray(display(np.stack((r, g, b), axis=-1) * 1023, look))
