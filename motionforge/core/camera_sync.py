"""Immutable Three.js capture shared by Studio, the CLI and AE."""
import hashlib
import math
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)


class Point(Record):
    id: str = Field(min_length=1, max_length=100, pattern=r"^[^\x00-\x1f]+$")
    world: list[float] = Field(min_length=3, max_length=3)
    screen: list[float] = Field(min_length=2, max_length=2)
    visible: bool


class Pose(Record):
    matrixWorld: list[float] = Field(min_length=16, max_length=16)
    projectionMatrix: list[float] = Field(min_length=16, max_length=16)
    points: list[Point] = Field(max_length=1000)


class Header(Record):
    version: Literal[1]
    frame: int
    data: Pose | None


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class Capture(Record):
    version: Literal[1] = 1
    layout: Literal["column-major"] = "column-major"
    pixelAspect: Literal[1] = 1
    units: Literal[100] = 100
    movieSHA256: str
    width: int
    height: int
    fps: float = Field(gt=0)
    samples: list[Header] = Field(min_length=1)

    @model_validator(mode="after")
    def check(self):
        for i, sample in enumerate(self.samples):
            if sample.frame != i or sample.data is None:
                raise ValueError("Missing camera frame")
            pose = sample.data
            names = [p.id for p in pose.points]
            if i == 0:
                expected = names
            if names != expected or len(names) != len(set(names)):
                raise ValueError("Inconsistent camera anchor IDs")
            p = pose.projectionMatrix
            if (any(abs(p[k]) > 1e-7 for k in (1,2,3,4,6,7,8,9,12,13,15))
                    or p[11] != -1 or p[5] <= 0 or p[14] >= 0
                    or not math.isclose(p[0]*self.width, p[5]*self.height, rel_tol=1e-6)):
                raise ValueError("Requires symmetric square-pixel perspective")
            m = pose.matrixWorld
            if abs(m[9]) > 1 - 1e-8:
                raise ValueError("Vertical view has ambiguous two-node camera roll")
            for j in (0,4,8):
                for k in (0,4,8):
                    if abs(sum(m[j+n]*m[k+n] for n in range(3)) - (j == k)) > 1e-6:
                        raise ValueError("Scaled or skewed camera")
            if (m[0]*(m[5]*m[10]-m[6]*m[9]) - m[4]*(m[1]*m[10]-m[2]*m[9])
                    + m[8]*(m[1]*m[6]-m[2]*m[5]) < 0 or m[3::4] != [0,0,0,1]):
                raise ValueError("Invalid camera basis")
        return self

    @classmethod
    def load(cls, path: Path, movie: Path, width, height, fps, frames):
        raw = path.read_bytes()
        obj = cls.model_validate_json(raw)
        if (path.name != hashlib.sha256(raw).hexdigest()+".camera.json" or obj.movieSHA256 != sha(movie)
                or (obj.width,obj.height,len(obj.samples)) != (width,height,frames)
                or abs(obj.fps-fps) > .0001):
            raise ValueError("Camera snapshot does not match movie")
        return obj


def publish(movie, plan, samples):
    capture = Capture(movieSHA256=sha(movie), width=plan["width"], height=plan["height"],
                      fps=plan["fps"], samples=samples)
    raw = capture.model_dump_json().encode("utf-8")
    path = movie.with_name(hashlib.sha256(raw).hexdigest()+".camera.json")
    temp = movie.with_suffix(".json.part")
    try:
        temp.write_bytes(raw)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    return path
