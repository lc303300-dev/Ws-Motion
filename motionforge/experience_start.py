"""One local, advisory read per creative decision. No sessions or project access."""
import re

from .agent_output import compact
from .experience import FIELDS, catalog, decision, normalize, rank


# This filter only saves a lookup. It cannot authorize, prohibit or classify work.
# Split mixed requests so "fix a typo, then rethink the camera" keeps the latter.
_OPT_OUT = re.compile(
    r"(?:不要|不用|别|无需|跳过|不必|不许|禁止|禁用|不参考|不查|不使用|不想|不需要).{0,8}(?:经验|知识库|参考案例)"
    r"|(?:跳过|不要|别|不必|无需|禁止|不用|不想|不需要)(?:再|自动|主动|本次)?(?:检索|查库|找参考)"
    r"|\b(?:skip|ignore|without|do not(?: use)?|don't(?: use)?|no) (?:the )?"
    r"(?:experience|knowledge base|references?|(?:automatic )?lookup|search(?:ing)?)\b")
_ROUTINE = re.compile(
    r"错别字|错字|拼写错误|修正拼写|改名|重命名|文件名|撤销|另存为"
    r"|^(?:请|麻烦|只需|只要|帮我|仅|只|直接|先|把|将|\s)*(?:启动|打开|关闭|重启|保存|导[出入](?!后|时|出来)|查询状态|查看版本|重做$)"
    r"|(?:导出|另存).{0,10}(?:mp4|视频|工程|文件)|(?:工程|成片|视频).{0,5}导出"
    r"|(?:音量|配乐|背景音乐|音乐|bgm).{0,6}(?:调小|调大|小声|大声)(?:点|一点)?$"
    r"|(?:关掉|关闭|禁用|开启|静音|隐藏|显示|删除|去掉)(?:这个|这条|该|所有|全部)?(?:bgm|配乐|背景音乐|音乐|音轨|声音|字幕|图层)"
    r"|(?:bgm|配乐|背景音乐|音乐|音轨|字幕|图层)\s*(?:给我|全部|调成|调为|设为|设置为)?(?:关掉|关闭|静音|隐藏|删除|禁用|打开)"
    r"|(?:音量|增益|字号|透明度|不透明度|颜色|色值|字体|文本|文字|标题|字幕|帧率|码率|时长|bgm|配乐|音乐)"
    r".{0,12}(?:设[置为成到]*|改[为成到]|调[为成到至高低]|降[到低]|压到|增加|减少|替换为|换成|=)\s*"
    r"(?:[-+−]?\d|#[0-9a-f]{3}|[“「\"'‘《])"
    r"|\b(?:typos?|misspellings?|rename|undo|redo$|export|save as|mute|unmute)\b"
    r"|\b(?:set|change|lower|raise|reduce)\b.{0,30}\b(?:to|by)\s+[-+−]?(?:\d|#|[\"'])")
_PARTS = re.compile(r"[,，。！？!?;；\n]|然后|同时|另外|并且|\b(?:then|also|and)\b"
                    r"|(?:并|再|还要)(?=(?:重新|帮我)?(?:设计|调整|优化|改进|改写|重做|写|策划|制作|导出))")
_TEXT_CHANGE = re.compile(r"(?:标题|片名|字幕|文字|文案|文本)(?:内容|文案)?(?:改为|改成|换成|替换为)"
                          r"|\b(?:change|set|replace) (?:the )?(?:title|caption|subtitle|text) (?:to|with) ")
_COPY_CHOICE = re.compile(r"更|一点|风格|好读|醒目|吸引|一句|一段|创意|悬念|设计|如何|怎么|高级|有.{0,4}感"
                          r"|\b(?:better|more|less|new|catchy|shorter|longer)\b")


def _routine(part):
    if _ROUTINE.search(part):
        return True
    change = _TEXT_CHANGE.search(part)
    return change is not None and not _COPY_CHOICE.search(part[change.end():])


def concern(query):
    """Use a bounded cue, not a whole script. Never use user text as a file path."""
    if not isinstance(query, str) or len(query) > 20000 or not query.strip():
        return ""
    text = normalize(query)
    if _OPT_OUT.search(text):
        return ""
    if len(text) > 600:
        text = text[:300] + "\n" + text[-299:]
    return " ".join(p for part in _PARTS.split(text) if (p := part.strip()) and not _routine(p))


def suggest(root, guide, query, *, default=""):
    """A miss is explicit so a language-capable caller can choose a better ID."""
    text = concern(query)
    if not text:
        return None
    routes = catalog(root)
    hits = rank(text, routes)
    # A stage provides a prior for vague notes, especially generated boilerplate
    # mentioning many other departments. A specific problem takes precedence.
    if default in routes and (not hits or (len(hits) > 1 and hits[0][0] in (
            "av/use/board", "av/use/script", "av/use/image", "av/use/type", "av/use/assets"))):
        hits = [(default, [])] + [hit for hit in hits if hit[0] != default]
    if hits and hits[0][0] in ("av/use/space", "av/use/motion", "av-camera/blend"):
        # "3D camera following a subject": several broad terms can otherwise
        # outweigh the actual move. Keep the broader route as an alternative.
        for i, (key, _) in enumerate(hits[1:], 1):
            if key.startswith("av-camera/") and key != "av-camera/blend":
                hits.insert(0, hits.pop(i))
                break
    if not hits:
        # Let the caller select a semantic match without a separate map read.
        groups = {}
        for path in routes:
            group, _, key = path.rpartition("/")
            if not group.startswith("av-pack-"):
                groups.setdefault(group, []).append(key)
        paths = {group: " ".join(keys) for group, keys in groups.items()}
        result = dict(optional=True, data=None, fallback="experience path=map")
        if len(compact(paths)) <= 850:
            result["paths"] = paths
        return result
    route = hits[0][0]
    _, data = decision(guide, route, ("when", *FIELDS, "tools"))
    if not (isinstance(data.get("try"), list) and data["try"] and
            all(isinstance(s, str) and s.strip() for s in (*data["try"], data.get("avoid"), data.get("check")))):
        raise ValueError("Incomplete decision")
    result = dict(optional=True, id=route, data=data)
    if len(hits) > 1:
        result["other"] = [key for key, _ in hits[1:3]]
    # Future extension packs may have longer records. Never cut a sentence
    # or separate an action from its contraindication to fit an inline answer.
    if len(compact(result)) > 1050:
        return dict(optional=True, id=route, data=None, fallback="experience path="+route)
    return result
