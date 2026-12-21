"""Portable Three.js scene sources. No script, filesystem path or remote URL fields."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


SceneID = Annotated[str, Field(pattern=r"^[a-z0-9-]{1,48}$")]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Color = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]
Unit = Annotated[float, Field(ge=0, le=1)]
Coordinate = Annotated[float, Field(ge=-10000, le=10000)]
Vec3 = tuple[Coordinate, Coordinate, Coordinate]
Scale = Annotated[float, Field(gt=0, le=100)]


class Pose(Record):
    position: Vec3
    rotation: Vec3
    scale: Scale


class Key3D(Pose):
    t: float = Field(ge=0)
    ease: Literal["linear", "smooth", "hold"] = "smooth"


class Object3D(Pose):
    anchorId: SceneID | None = None
    name: str = Field(min_length=1, max_length=100)
    kind: Literal["box", "sphere", "torus", "knot", "cylinder", "crystal", "particles", "glb"]
    model: Digest | None = None
    override: bool = False
    visible: bool = True
    color: Color
    metalness: Unit
    roughness: Unit
    spin: Vec3
    keys: list[Key3D] = Field(default_factory=list, max_length=1000)
    clip: int = Field(default=-1, ge=-1, le=10000)

    @model_validator(mode="after")
    def valid_track(self):
        if (self.kind == "glb") != bool(self.model):
            raise ValueError("GLB objects require an embedded model digest")
        if any(a.t >= b.t for a, b in zip(self.keys, self.keys[1:])):
            raise ValueError("3D key times must increase")
        return self


class CameraPose(Record):
    yaw: Coordinate
    pitch: float = Field(ge=-89, le=89)
    distance: float = Field(ge=.1, le=500)
    fov: float = Field(ge=5, le=120)
    target: Vec3


class CameraKey(CameraPose):
    t: float = Field(ge=0)
    ease: Literal["linear", "smooth", "hold"] = "smooth"


class Camera(CameraPose):
    orbit: Coordinate
    keys: list[CameraKey] = Field(default_factory=list, max_length=1000)

    @model_validator(mode="after")
    def ordered(self):
        if any(a.t >= b.t for a, b in zip(self.keys, self.keys[1:])):
            raise ValueError("camera key times must increase")
        return self


class Lighting(Record):
    direction: Coordinate
    strength: float = Field(ge=0, le=30)
    environment: float = Field(ge=0, le=10)
    color: Color
    exposure: float = Field(gt=0, le=10)


class Scene3D(Record):
    dlss5: bool = True
    name: str = Field(min_length=1, max_length=100)
    start: float = Field(ge=0)
    duration: float = Field(gt=0)
    camera: Camera
    lighting: Lighting
    objects: list[Object3D] = Field(max_length=100)

    @model_validator(mode="after")
    def unique_anchors(self):
        ids = [obj.anchorId for obj in self.objects if obj.anchorId]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate anchorId")
        return self
