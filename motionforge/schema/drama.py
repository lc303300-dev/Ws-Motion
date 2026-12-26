"""The writing desk and its references are part of the same project version as the edit."""
import re
from typing import Annotated, Literal
from pydantic import Field, StringConstraints, model_validator

from .story import Key, Record

EpisodeName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120,
                                               pattern=r"^[^\x00-\x1f/\\]+$")]
Stage = Literal["brief", "novel", "execution", "prompts", "outline", "diagnosis", "dialogue", "director", "style", "delivery"]
Category = Literal["character", "scene", "shot", "prop", "voice", "reference"]


class ScriptPage(Record):
    text: str = Field(min_length=1, max_length=1500000)
    approved: bool = False
    basedOn: str = Field(default="", max_length=64)


ImageKind = Literal["character", "scene", "shot", "prop"]
Aspect = Literal["21:9", "16:9", "3:2", "4:3", "1:1", "3:4", "2:3", "9:16"]
AdCode = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32,
                                         pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$")]


class AdFrame(Record):
    """The code survives a reorder. Time is cumulative, with an exclusive out frame."""
    code: AdCode
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=180)]
    frames: int = Field(ge=1, le=864000)
    mode: Literal["video", "bridge", "black", "edit"] = "video"
    action: str = Field(default="", max_length=4000)
    camera: str = Field(default="", max_length=2000)
    transition: str = Field(default="", max_length=2000)
    caption: str = Field(default="", max_length=2000)
    rationale: str = Field(default="", max_length=1000)
    refs: list[Key] = Field(default_factory=list, max_length=32)


class AdPlan(Record):
    fps: float = Field(gt=0, le=240)
    rows: list[AdFrame] = Field(default_factory=list, max_length=512)
    notes: str = Field(default="", max_length=50000)
    prompts: dict[AdCode, Annotated[str, StringConstraints(max_length=50000)]] = Field(default_factory=dict, max_length=512)
    bases: dict[AdCode, str] = Field(default_factory=dict, max_length=512)

    @model_validator(mode="after")
    def check_rows(self):
        codes = set()
        length = 0
        for row in self.rows:
            if row.code.casefold() in codes:
                raise ValueError(f"镜号 {row.code} 重复，插镜可用 13A 这样的编号")
            codes.add(row.code.casefold())
            if len(row.refs) != len(set(row.refs)):
                raise ValueError(f"镜 {row.code} 重复使用了同一张卡")
            if row.mode == "bridge":
                if not length or length >= 5:
                    raise ValueError(f"镜 {row.code} 应接在视频镜头之后，每组最多五镜")
                length += 1
            else:
                length = int(row.mode == "video")
        leads = {row.code for row in self.rows if row.mode == "video"}
        if self.prompts.keys() - leads or self.bases.keys() - self.prompts.keys():
            raise ValueError("即梦提示词只对应独立视频镜号，衔接动作请写在上一组")
        return self


class CardRecipe(Record):
    """A guide is never the finished card. Links follow the user's selected versions."""
    imageId: Key | None = None
    links: list[Key] = Field(default_factory=list, max_length=32)
    template: Literal["three", "seven"] | None = None


class CardMedia(Record):
    taskId: Key
    assetId: Key
    source: str = Field(default="", max_length=64)


class Material(Record):
    id: Key
    kind: Category
    medium: Literal["video"] | None = None
    name: Key
    aliases: list[Key] = Field(default_factory=list, max_length=32)
    description: str = Field(default="", max_length=8000)
    assetId: Key | None = None
    recipe: CardRecipe | None = None
    disabled: bool = False
    tasks: list[Key] = Field(default_factory=list, max_length=256)
    candidates: list[CardMedia] = Field(default_factory=list, max_length=256)

    @model_validator(mode="after")
    def check_links(self):
        if self.medium and self.kind != "reference":
            raise ValueError("参考片只能放在广告片的项目资料中")
        if self.recipe:
            links = self.recipe.links
            if self.recipe.template and self.kind != "character":
                raise ValueError("只有角色卡可以选择角色模板")
            if self.kind in ("voice", "reference") or (self.kind not in ("shot", "scene", "prop") and links):
                raise ValueError("请核对制作表的参考类型")
            if len(set(links)) != len(links) or self.id in links:
                raise ValueError("镜头卡不能重复引用同一张卡或引用自身")
        if self.kind == "voice" and any(not c.taskId.startswith("ref-") for c in self.candidates):
            raise ValueError("音色卡只能保留替换前的音频")
        if len({c.taskId for c in self.candidates})!=len(self.candidates):
            raise ValueError("资料卡版本重复")
        if len(set(self.tasks)) != len(self.tasks) or any(not re.fullmatch(r"T\d+[A-Za-z]?", v) for v in self.tasks):
            raise ValueError("镜头组请填写 T01、T02 这样的编号，每组只写一次")
        return self


class Episode(Record):
    name: EpisodeName
    ad: AdPlan | None = None
    pages: dict[Stage, ScriptPage] = Field(default_factory=dict)
    materials: list[Material] = Field(default_factory=list, max_length=512)
    sceneStyleId: Key | None = None
    shotRatio: Aspect | None = None
    published: str = Field(default="", max_length=64)
    batch: str = Field(default="", max_length=120)
    ends: list[int] = Field(default_factory=list, max_length=4096)

    @model_validator(mode="after")
    def validate_pages(self):
        if len({item.id for item in self.materials}) != len(self.materials):
            raise ValueError("同一集的资料编号重复")
        if any(not page.text.strip() or "\x00" in page.text for page in self.pages.values()):
            raise ValueError("请填写正文")
        if self.ad:
            if self.pages.keys() - {"brief"} or self.ends:
                raise ValueError("广告片的执行稿和提示词请按镜号保存")
            cards = {c.id for c in self.materials if not c.medium}
            for row in self.ad.rows:
                if set(row.refs) - cards:
                    raise ValueError(f"镜 {row.code} 引用的卡不存在，请先在分镜中更换或移除")
        elif "brief" in self.pages:
            raise ValueError("请先用 storyAd 建立广告片")
        for card in self.materials:
            if (self.ad and card.kind == "voice") or (not self.ad and card.kind == "reference"):
                raise ValueError("这类资料不属于当前创作模式")
            if not self.ad and card.kind != "shot" and card.recipe and card.recipe.links:
                raise ValueError("短剧只有镜头卡可以组合引用其他卡")
        return self


def validate_drama(episodes, assets):
    if len({episode.name for episode in episodes}) != len(episodes):
        raise ValueError("剧集名称重复")
    for episode in episodes:
        by_id = {c.id: c for c in episode.materials}
        style = episode.sceneStyleId
        if style and (style not in assets or assets[style].type != "image"):
            raise ValueError("本集的场景风格参考必须是工程图片")
        for card in episode.materials:
            if card.recipe:
                image = card.recipe.imageId
                if image and (image not in assets or assets[image].type != "image"):
                    raise ValueError(f"「{card.name}」的参考图不存在")
                for key in card.recipe.links:
                    allowed = ({"character", "scene", "prop"} if card.kind == "shot" else set()) if not episode.ad else {
                        "scene": {"reference"}, "prop": {"reference"},
                        "shot": {"reference", "scene", "prop", "character"}
                    }.get(card.kind, set())
                    if key not in by_id or by_id[key].kind not in allowed or by_id[key].medium:
                        raise ValueError(f"「{card.name}」引用了缺失或类型不符的卡，请先在镜头卡中更换或取消引用")
            expected = card.medium or ("audio" if card.kind == "voice" else "image")
            if any(c.assetId not in assets or assets[c.assetId].type != expected for c in card.candidates):
                raise ValueError("资料卡候选素材缺失或类型有误")
            if not card.assetId:
                continue
            source = assets.get(card.assetId)
            if not source or source.type != expected:
                raise ValueError(f"{episode.name} · {card.name} 需要对应的工程{'音频' if expected=='audio' else '图片'}")
