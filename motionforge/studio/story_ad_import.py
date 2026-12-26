"""Read a user-selected film package as data only. No linked path is ever opened here."""
import csv
from fractions import Fraction
from io import StringIO
import json
from pathlib import PurePosixPath
import re
from urllib.parse import unquote

from motionforge.schema.drama import AdPlan, Aspect
from pydantic import TypeAdapter
from .story_ad import MODES
from .story_episode import digest

FORMATS = {label: key for key, label in MODES.items()}
TIME = r"(?:\d+:)?\d+(?:\.\d+)?"
RANGE = rf"({TIME})\s*[–—~-]\s*({TIME})"
HEADING = re.compile(rf"^##{{1,2}}\s+(?:顺\d+\s*·\s*镜\s*|S)?([A-Za-z0-9_-]+)\s+(.+?)\s+[\x60]?{RANGE}", re.M)
INDEX = re.compile(rf"^\|\s*\d+\s*\|\s*镜\s*([A-Za-z0-9_-]+)\s*\|\s*{RANGE}\s*\|[^|\n]*\|([^|\n]+)\|([^|\n]+)\|", re.M)


def _seconds(value):
    minute, _, second = value.rpartition(":")
    return 60*int(minute or 0) + float(second)


def _markdown(text, fps):
    def lines():
        headings = list(HEADING.finditer(text))
        if headings:
            for i, match in enumerate(headings):
                code, title, start, end = match.groups()
                block = text[match.end():headings[i+1].start() if i+1 < len(headings) else len(text)]
                entries = {key: value.strip() for key, value in re.findall(r"\*\*([^*\n]+)\*\*[：: \t　]*([^\n]*)", block)}
                note = entries.get("剪辑", "")
                kind = next((k for k in FORMATS if k in block.split("\n", 1)[0]), "")
                if not kind and "后期黑场" in block:
                    kind = "后期黑场"
                refs = re.findall(r"!\[[^\]\n]*\]\(([^)\n]+)\)", block) if match[0].startswith("## S") else []
                video = entries.get("生视频", "")
                if match[0].startswith("## S") and not video:
                    lines = block.split("](04_分镜提示词/", 1)
                    if len(lines) == 2:
                        video = lines[1].partition("\n")[2].split("**剪辑**")[0].strip()
                camera = " · ".join(filter(None, (entries.get("幕次 / 规格"), entries.get("运镜与表演调度"))))
                yield dict(n=code, t=title.strip(), start=round(_seconds(start)*fps), end=round(_seconds(end)*fps),
                           refs=refs, kind=kind, prompt=video, action=entries.get("画面构图与质感锚点", entries.get("生图","")),
                           camera=camera, caption=entries.get("上屏文案",""),
                           cut=entries.get("前后衔接逻辑", entries.get("衔接",note)))
        else:
            for match in INDEX.finditer(text):
                code, start, end, label, cut = match.groups()
                link = re.search(r"\[([^\]]+)\]\(([^)]+)\)",label)
                yield dict(n=code, t=link[1] if link else label.strip(), start=round(_seconds(start)*fps),
                           end=round(_seconds(end)*fps), cut=cut.strip(), refs=[link[2]] if link else [])
    return dict(fps=fps, rows=list(lines()))


def parse(text, fps):
    """Support the producer's JSON timeline, cut CSV and timed director Markdown."""
    text = text.lstrip("\ufeff \r\n\t")
    if not text or len(text) > 4_000_000 or "\0" in text:
        raise ValueError("请提供 400 万字以内的视频脚本或剪辑点表")
    if text.startswith("{"):
        data = json.loads(text)
    elif "出帧" in text.splitlines()[0] and "镜号" in text.splitlines()[0]:
        data = dict(fps=fps, rows=[dict(n=line["镜号"], t=line["名称"], kind=line["类型"],
                    start=int(line["入帧"]), end=int(line["出帧（不含）"]), frames=int(line["帧数"]),
                    refs=[line[k] for k in ("素材一","素材二") if line.get(k)],
                    actor=line.get("角色"), cut=line.get("衔接","")) for line in csv.DictReader(StringIO(text))])
    else:
        data = _markdown(text, fps)
    if not data.get("rows") or not isinstance(data["rows"],list) or len(data["rows"]) > 512:
        raise ValueError("没找到逐镜时间，请选择视频脚本.json、剪辑点.csv 或带镜号与起止时间的导演稿")
    notes = data.get("notes", [])
    if not isinstance(notes,list) or any(not isinstance(s,str) for s in notes):
        raise ValueError("请核对制作备注")
    plan = dict(fps=data.get("fps",fps), notes="\n".join(notes), rows=[], prompts={})
    if data.get("width") and data.get("height"):
        ratio = Fraction(data["width"],data["height"])
        plan["shotRatio"] = TypeAdapter(Aspect).validate_python(f"{ratio.numerator}:{ratio.denominator}")
    sources = {}

    def image(raw, kind):
        if not isinstance(raw,str):
            raise ValueError("参考图路径应为制作包内相对路径")
        path = PurePosixPath(unquote(raw).replace("\\","/"))
        if (path.is_absolute() or ".." in path.parts or ":" in raw or ":" in str(path)
                or any(p.startswith(".") for p in path.parts)
                or path.suffix.lower() not in {".png",".jpg",".jpeg",".webp",".bmp",".gif"}):
            raise ValueError("只支持制作包目录里的相对图片路径")
        key = "ad-"+digest([str(path),kind])[:24]
        sources[key] = dict(id=key, name=path.stem, kind=kind, path=str(path))
        return key

    frame, lead = 0, None
    for row in data["rows"]:
        if not isinstance(row,dict):
            raise ValueError("请检查镜头行")
        code = str(row["n"]).strip()
        start, end = row["start"], row["end"]
        if (type(start) is not int or type(end) is not int or start != frame or end <= start
                or row.get("frames",end-start) != end-start):
            raise ValueError(f"镜 {code} 的帧数或剪辑点不连续，请检查入帧与出帧")
        kind = row.get("kind") or "图生视频"
        if kind not in FORMATS:
            raise ValueError(f"请核对镜 {code} 的制作方式")
        mode = FORMATS[kind]
        refs = [image(path,"shot") for path in row.get("refs",[]) if mode!="black"]
        if row.get("actor") and mode!="black":
            refs.append(image(row["actor"],"character"))
        prompt = row.get("prompt","").strip()
        if mode != "bridge":
            lead = code if mode == "video" else None
        if mode == "bridge" and not lead:
            raise ValueError(f"镜 {code} 的衔接动作找不到前一段视频")
        if lead and prompt:
            plan["prompts"][lead] = "\n".join(filter(None,[plan["prompts"].get(lead),prompt]))
        plan["rows"].append(dict(code=code, title=row["t"], frames=end-start, mode=mode,
                                action=row.get("action") or (prompt if not lead else ""),
                                camera=row.get("camera",""), caption=row.get("caption",""),
                                transition=row.get("cut",""), refs=list(dict.fromkeys(refs))))
        frame = end
    if data.get("frames",frame) != frame or len(sources) > 512:
        raise ValueError("片长与末镜出点不符，或素材超过 512 份")
    AdPlan.model_validate({k:v for k,v in plan.items() if k!="shotRatio"})
    return dict(plan=plan, files=list(sources.values()), frames=frame)


def attach(draft, name, package, files):
    from .story_episode import apply, find_episode
    apply(draft, dict(op="storyAd",episode=name))
    ep = find_episode(draft, name)
    if ep["ad"]["rows"]:
        raise ValueError("已有图文分镜。请新建广告片后导入，以免覆盖当前版本")
    slots = {source["id"]:source for source in package["files"]}
    if set(files) - slots.keys():
        raise ValueError("文件与本次视频脚本不符")
    existing = {card["id"] for card in ep["materials"]}
    for key, source in slots.items():
        if key in existing:
            raise ValueError(f"{source['name']} 已经导入，请新建广告片后再试")
        card = {k: source[k] for k in ("id","name","kind")}
        if key in files:
            card["assetId"] = files[key]
        ep["materials"].append(card)
    apply(draft, dict(op="storyAd", episode=name, **package["plan"]))
