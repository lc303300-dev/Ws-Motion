"""Story decisions travel with the project, including versions and undo."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Key = Annotated[str, StringConstraints(min_length=1, max_length=512, pattern=r"\S")]
Label = Annotated[str, StringConstraints(max_length=256)]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Reference(Record):
    assetId: Key
    label: Label = ""
    nodeId: Label = ""


class Span(Record):
    start: float = Field(ge=0)
    end: float = Field(gt=0)

    @model_validator(mode="after")
    def positive(self):
        if self.end <= self.start:
            raise ValueError("出点必须晚于入点")
        return self


class Segment(Span):
    id: Key
    title: Key


class Direction(Record):
    """One checked shot-plan row, plus what to borrow or protect on this film."""
    id: Key
    goal: Key
    evidence: str = Field(min_length=1,max_length=4000)
    covered: bool
    needs: list[Key] = Field(min_length=1,max_length=12)
    proposed: Key
    check: str = Field(min_length=1,max_length=4000)
    override: str = Field(default="",max_length=1000)
    borrow: str = Field(default="",max_length=1000)
    exclude: str = Field(default="",max_length=1000)
    protect: str = Field(default="",max_length=1000)

    @model_validator(mode="after")
    def route(self):
        from motionforge.shot_plan import review_shot
        review_shot(self.model_dump())
        return self


class Take(Record):
    id: Key
    label: Label = ""
    taskId: Label = ""
    originProject: Label = ""
    submitId: Label = ""
    status: Literal["pending", "generating", "ready", "failed"] = "ready"
    assetId: Key | None = None
    prompt: str = Field(default="", max_length=50000)
    refs: list[Reference] = Field(default_factory=list, max_length=64)
    progress: int | None = Field(default=None, ge=0, le=100)
    error: str = Field(default="", max_length=1000)
    model: Label = ""
    provider: Label = ""
    ratio: Label = ""
    batch: Label = ""
    purpose: Literal["picture", "reference", "audio"] = "picture"
    segments: list[Segment] = Field(default_factory=list, max_length=160)
    trim: Span | None = None
    backup: bool = False

    @model_validator(mode="after")
    def check_media(self):
        if (self.status == "ready") != bool(self.assetId):
            raise ValueError("已完成候选需要素材，未完成候选请勿绑定成片")
        if self.backup and (self.purpose!="picture" or not self.assetId):
            raise ValueError("只能将已完成的画面设为备选")
        if self.submitId and not self.taskId:
            raise ValueError("登记平台回执还需提供稳定的 taskId")
        if len({s.id for s in self.segments}) != len(self.segments) or any(
                a.end > b.start for a,b in zip(self.segments,self.segments[1:])):
            raise ValueError("组内镜号不可重复，时间须顺序且不重叠")
        return self


class Beat(Record):
    number: int = Field(ge=1)
    seconds: float | None = Field(default=None, gt=0)
    action: str = Field(default="", max_length=4000)
    sound: str = Field(default="", max_length=4000)
    camera: str = Field(default="", max_length=2000)
    purpose: str = Field(default="", max_length=2000)


class AdTiming(Record):
    fps: float = Field(gt=0, le=240)
    frames: int = Field(gt=0)
    mode: Literal["video", "black", "edit"]
    codes: list[Key] = Field(min_length=1, max_length=5)


class Shot(Record):
    id: Key
    title: Key
    summary: str = Field(default="", max_length=4000)
    episode: Label = ""
    scene: Label = ""
    unit: Label = ""
    ad: AdTiming | None = None
    beats: list[Beat] = Field(default_factory=list, max_length=5)
    characters: list[Key] = Field(default_factory=list, max_length=64)
    direction: Direction | None = None
    layerId: Key | None = None
    selected: Key | None = None
    takes: list[Take] = Field(default_factory=list, max_length=512)

    @model_validator(mode="after")
    def check_selection(self):
        if len({v.id for v in self.takes}) != len(self.takes):
            raise ValueError("同一镜头的候选 ID 不可重复")
        if self.selected and not any(v.id == self.selected and v.assetId and v.purpose=="picture" for v in self.takes):
            raise ValueError("请选择已完成的候选")
        return self


def validate_story(shots, assets):
    for ids in ([s.id for s in shots], [s.layerId for s in shots if s.layerId],
                [key for s in shots for v in s.takes for key in {v.taskId, v.submitId} if key]):
        if len(ids) != len(set(ids)):
            raise ValueError("剧情镜头、关联图层或生成任务重复")
    for shot in shots:
        for take in shot.takes:
            if take.assetId:
                asset = assets.get(take.assetId)
                if not asset or (asset.type=="audio") != (take.purpose=="audio"):
                    raise ValueError(f"{shot.id} 缺少对应类型素材 {take.assetId}")
                if take.segments or take.trim:
                    end = max(take.trim.end if take.trim else 0, take.segments[-1].end if take.segments else 0)
                    if asset.type != "video" or (asset.duration and end > asset.duration + 1/(asset.fps or 25)):
                        raise ValueError(f"{shot.id} 分镜或取用范围超出视频")
            for key in [r.assetId for r in take.refs]:
                if key not in assets or assets[key].type not in ("image", "video", "audio"):
                    raise ValueError(f"{shot.id} 缺少参考素材 {key}")
