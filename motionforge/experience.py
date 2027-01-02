"""Optional, local decision lookup. No project, model, persistent session or study media."""
import json
from pathlib import Path
import re
import unicodedata

from .agent_output import compact, digest

PACK = re.compile(r"av-pack-[a-z0-9][a-z0-9-]{0,31}")
ROUTE = re.compile(r"(?:av(?:-edit|-visual|-sound|-camera)?|av-pack-[a-z0-9][a-z0-9-]{0,31})/(?:use/)?[a-z][a-z0-9-]{0,47}")
FIELDS = ("try", "avoid", "check")
BOOKS = ("av", "av-edit", "av-visual", "av-sound", "av-cases", "av-camera")


def load(path: Path):
    """Only read a regular entry in the distribution, with duplicate keys rejected."""
    if path.resolve() != path or not path.is_file():
        raise ValueError(f"缺少本地经验文件或路径为链接 {path.name}")
    def unique(pairs):
        value = dict(pairs)
        if len(value) != len(pairs):
            raise ValueError(f"经验文件中存在重复键 {path.name}")
        return value
    def invalid(_):
        raise ValueError("经验文件含非有限数字")
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique, parse_constant=invalid)


def catalog(root):
    keys = load(root / "knowledge/av/queries.json")
    if not isinstance(keys, dict):
        raise ValueError("经验入口需要索引对象")
    for book in sorted((root / "knowledge/guides").glob("av-pack-*.guide.json")):
        name = book.name.removesuffix(".guide.json")
        if not PACK.fullmatch(name):
            raise ValueError("经验分册名称不合法")
        from .experience_check import validate_pack
        data = load(book)
        validate_pack(name, data)
        extra = data["index"]["topics"]
        keys.update({name+"/"+key:text for key,text in extra.items()})
    if any(not ROUTE.fullmatch(k) or not isinstance(v, str) or not 0 < len(v.strip()) <= 180 for k,v in keys.items()):
        raise ValueError("经验入口无效")
    return keys


def normalize(text):
    return unicodedata.normalize("NFKC", text).casefold().replace("–","-").replace("—","-")


def cues(text):
    """Map common units and combinations to the same concepts as the public index."""
    if re.search(r"即梦\s*ai\s*脚本",text):
        text+=" 即梦脚本"
    if re.search(r"镜头|摄像机|摄影机|相机|机位|\b(?:camera|shot)\b", text):
        if re.search(r"跟着|跟上|跟住|跟紧|跟随|追着|追上|\b(?:follows?|following|track|tracks|tracking)\b", text):
            text += " 主体跟随"
        if re.search(r"围着|绕.{1,8}一圈|绕过.{1,5}侧面|\b(?:circle[sd]?|circling|arc around)\b", text):
            text += " 环绕镜头"
        if re.search(r"向前推|往前推|靠近|推过去|往里推|\b(?:move|moves|moving) closer\b", text):
            text += " 推近"
        if re.search(r"太抖|别.{0,3}晃|晃得|晃动|抖得|\b(?:shaky|wobble|jitter)\b", text):
            text += " 持镜稳定"
    if re.search(r"\bkeep .{1,30} in (?:the )?frame\b|一直留在画面里|始终留在画面中", text):
        text += " 主体锁定"
    if re.search(r"行字|段字|字幕|标题|文字|小字", text) and re.search(r"时间看|看不完|来不及|太快|没读完", text):
        text += " 来不及读"
    if re.search(r"动画|动效|出现时|入场|出场|弹出|滑入", text) and re.search(r"慢慢停|慢下来|太突然|生硬|回弹", text):
        text += " 缓动"
    # Avoid treating arbitrary numbers (including timecodes) as aspect ratios.
    if re.search(r"(?<![\d:])(?:16\s*[:x×/∶]\s*9|9\s*[:x×/∶]\s*16|4\s*[:x×/∶]\s*3|3\s*[:x×/∶]\s*4"
                 r"|1\s*[:x×/∶]\s*1|2\.39\s*[:x×/∶]\s*1)(?![\d:])",text):
        text+=" 画幅"
    if (re.search(r"对白|台词|讲解|人声|说话|旁白|口播|解说|\b(?:dialogue|voice|syllables?|speech|narrat\w+)\b",text)
            and re.search(r"配乐|音乐|伴奏|音效|背景声|噪声|太响|听不[清见到]|淹|压住|抢|\b(?:score|music|noise|buried|loud|sfx)\b",text)):
        text+=" 对白让位"
    if re.search(r"声音|声画|口型|嘴型|口形|唇形|鼓点|节拍|音画|画面",text) and re.search(
            r"对不上|差.{0,3}帧|早了|晚了|滞后|错位",text):
        text+=" 音画同步"
    if re.search(r"(?:秒|分钟|分半).{0,6}(?:缩|压|剪辑?|砍|减|改)(?:短|成|到|至|为)",text):
        text+=" 缩短"
    if re.search(r"剪(?:一[条支部个段]|个|出|成|条|支|片|视频)|(?:素材|片子|视频).{0,5}怎么剪"
                 r"|\b(?:cut|assemble) (?:a |the |this |these )?(?:film|video|clips|footage)\b",text):
        text+=" 剪辑"
    if re.search(r"(?:镜头|段落|这里|这段|剪得|整体).{0,4}(?:太[快慢]|[快慢]一点|[快慢]一些|太拖|拖沓|太赶)"
                 r"|\b(?:too (?:slow|fast)|change the pace|speed up the cut)\b",text):
        text+=" 节奏变化"
    if re.search(r"(?:做|制作|策划|拍)(?:一[条支部个段]|个|条|支)?.{0,8}(?:片子|短片|宣传片|品牌片|视频)"
                 r"|\b(?:make|plan|create) (?:a |the |this )?(?:short )?(?:film|video)\b",text):
        text+=" 简报"
    if re.search(r"图片|照片|静帧|插画|海报|这张图|首图",text) and re.search(
            r"生成.{0,6}视频|做成.{0,6}视频|变成.{0,6}视频|动起来|动怎么拆",text):
        text+=" 图生视频"
    if re.search(r"声|音响|尖响|鸣|音效|听到|汽笛",text) and re.search(
            r"接成|接到|过渡成|变成|跨场|过渡到|接上|代替",text):
        text+=" 声源转换"
    if (re.search(r"声|说话|耳机|耳边|听着|\b(?:sound|voice|volume)\b",text)
            and re.search(r"变近|变远|远景|耳边|贴耳|太远|太近|\b(?:distant|closer|farther)\b",text)):
        text+=" 听觉距离"
    return text


def rank(query, routes, scope=""):
    """Match explicit cues only. A lexical match is not a claim about a project's style."""
    text = normalize(query).strip()
    if text in routes and (not scope or text==scope or text.startswith(scope+"/")):
        return [(text,[text])]
    text=cues(text)
    latin = " " + " ".join(re.findall("[a-z0-9]+", text)) + " "
    choices = []
    for route, terms in routes.items():
        if scope and not (route == scope or route.startswith(scope + "/")):
            continue
        matches = []
        for term in normalize(terms).split():
            if term.isascii():
                if " " + term.replace("-", " ") + " " not in latin:
                    continue
                strength = 4 + 3 * term.count("-")
            else:
                if term not in text:
                    continue
                strength = 1 if term == "运镜" else 2 * len(term)
            matches.append((strength, term))
        if not matches:
            continue
        # Nested terms in one phrase must not vote twice.
        hits = []
        for strength, word in sorted(matches, key=lambda x:-x[0]):
            if not any(word in found for _,found in hits):
                hits.append((strength, word))
        weight = sum(v for v,_ in hits)
        choices.append((-weight, -hits[0][0], route, [term for _,term in hits[:4]]))
    return [(route, terms) for _,_,route,terms in sorted(choices)]


def decision(guide, route, fields):
    """Expose authored fields and capability names, never invoke a capability."""
    row = guide(route)
    data = {field:row[field] for field in fields or FIELDS if field in row}
    if fields and "tools" in fields:
        from .experience_tools import navigation
        data["tools"] = navigation(route)
    if not data:
        raise ValueError("此条目没有所选字段，请用 guides 按 ID 查看")
    return row, data


def lookup(root, guide, *, query="", path="", fields=None, offset=0, limit=8, since=None):
    """One complete record, followed only by alternate IDs. Never sample a decision."""
    if not isinstance(query, str) or len(query) > 600 or not isinstance(path,str):
        raise ValueError("请使用 600 字以内的简短创作问题")
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("offset >= 0, limit 1–50")
    if fields is not None and (not isinstance(fields,list) or not all(isinstance(f,str) for f in fields)):
        raise ValueError("fields 需要字段名列表")
    if path == "verify" and not query:
        from .experience_check import verify
        try:
            return verify(root)
        except (IndexError,KeyError,TypeError,ArithmeticError,AttributeError) as exc:
            raise ValueError("经验分发文件结构异常") from exc
    if not query.strip() and path in ("","map"):
        # A language-capable caller can route a long brief directly without asking
        # another model, enumerating examples, or depending on literal keyword hits.
        index=guide("av/index/map")
        if fields:
            if not all(k in index for k in fields):
                raise ValueError("map fields 请用 av/use、av、av-edit、av-visual、av-sound 或 av-camera")
            index={k:index[k] for k in fields}
        packs=sorted(name for p in (root/"knowledge/guides").glob("av-pack-*.guide.json")
                     if PACK.fullmatch(name:=p.name.removesuffix(".guide.json")) and p.resolve()==p and p.is_file())
        result=dict(optional=True,choose="Pick a problem or skip. path=group/key, e.g. av/use/space. "
                    "Optional fields=try,check,tools. query matches short CN/EN cues.",data=index)
        if packs:
            result["packs"]=packs[offset:offset+min(6,limit)]
            if offset+len(result["packs"])<len(packs):
                result["nextOffset"]=offset+len(result["packs"])
        cursor=digest([path,fields,offset,limit,result])
        return {"unchanged":True} if cursor==since else dict(cursor=cursor,**result)
    if not query.strip() and re.fullmatch(r"av-camera/R[0-9]{3}(?:/[1-9][0-9]*|/flow/[1-9][0-9]*)?", path):
        row = guide(path)
        if fields and any(k not in row for k in fields):
            raise ValueError("当前运镜记录没有所选字段")
        data = {k:row[k] for k in fields} if fields else row
        result = dict(optional=True,id=path,data=data)
        if len(compact(result)) > 2200:
            raise ValueError("运镜记录过长，请缩小 fields")
        cursor = digest([path, fields, result])
        return {"unchanged":True} if cursor==since else dict(cursor=cursor, **result)
    routes = catalog(root)
    if path and not any(k == path or k.startswith(path+"/") for k in routes):
        raise ValueError("请指定可选的分册或决策路径，如 av-sound、av/use 或 av-visual/crop")
    if not query.strip() and path not in routes:
        raise ValueError("请提供检索问题或完整决策 ID")
    ranked = rank(query or path, routes, path)
    if offset >= len(ranked):
        result = dict(optional=True, total=len(ranked), data=None, index="av/index", fallback="experience path=map")
    else:
        route, hits = ranked[offset]
        row, data = decision(guide, route, fields)
        result = dict(optional=True, id=route, matched=hits, total=len(ranked), data=data)
        if not fields and "when" in row:
            result["when"] = row["when"]
        if len(ranked) > offset+1:
            if limit>1:
                result["other"] = [item[0] for item in ranked[offset+1:offset+min(limit,5)]]
            result["nextOffset"] = offset+1
    if len(compact(result)) > 2200:
        raise ValueError("经验记录过长，请缩小 fields")
    cursor = digest([path,query,fields,offset,limit,result])
    return {"unchanged":True} if since == cursor else dict(cursor=cursor, **result)
