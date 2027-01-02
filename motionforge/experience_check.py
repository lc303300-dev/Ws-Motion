"""Explicit distribution audit. Normal reads never hash all examples or open optional artwork."""
from decimal import Decimal
from hashlib import sha256
import re

from .agent_output import compact
from .experience import BOOKS, FIELDS, PACK, ROUTE, catalog, load

_PRIVATE = re.compile(
    r"(?i)(?<![a-z])[a-z]:[\\/]|[a-z]+://|\\\\|(?:outputs|tasks|users|home)[\\/]|"
    r"(?:^|[\s\"'])(?:~/|\.\.?/|/(?:mnt|tmp|var|media|volumes|root|private|storage)/)|"
    r"\.(?:mp4|mov|mxf|mkv|webm|avi|wav|aac|mp3|m4a|jpg|jpeg|png|npz|npy|txt)\b|"
    r"\b[a-f0-9]{40,64}\b|(?:api[_-]?key|password|token|signature)\s*[=:]|data:[^,\s]*;base64,"
)


def public_text(value):
    if _PRIVATE.search(value):
        raise ValueError("公开经验中存在本机路径、凭据、指纹或媒体引用")
    return value


def require(ok, label):
    if not ok:
        raise ValueError("经验校验不通过 " + label)


def validate_pack(name, data):
    """Versioned extensions keep their own evidence namespace and never alter cohort statistics."""
    try:
        return _validate_pack(name,data)
    except (TypeError, KeyError, AttributeError, IndexError) as exc:
        raise ValueError("经验扩展结构错误 "+name) from exc


def _validate_pack(name,data):
    require(PACK.fullmatch(name) and isinstance(data,dict), name)
    meta, topics = data["meta"], data["index"]["topics"]
    require(meta == dict(entry=name+"/index", optional=True, version=1)
            and type(meta["version"]) is int and meta["optional"] is True
            and set(data["index"])=={"base","topics"} and data["index"]["base"] == name+"/"
            and isinstance(topics,dict) and topics, name)
    require(set(data)=={"meta","index",*topics}, name)
    public_text(compact(data))
    for key, words in topics.items():
        row = data[key]
        require(re.fullmatch(r"[a-z][a-z0-9-]{0,47}",key) and key not in ("meta","index")
                and isinstance(words,str) and 0 < len(words.strip()) <= 180, key)
        require(set(row)=={"when","try","avoid","check","obs"},key)
        require(isinstance(row["obs"],dict) and row["obs"]
                and all(re.fullmatch(r"R[0-9]{3,8}",k) and int(k[1:])>81 and k==f"R{int(k[1:]):03d}"
                        for k in row["obs"]),key)
        require(isinstance(row["try"],list) and row["try"],key)
        require(all(isinstance(s,str) and s.strip() for s in
                    (row["when"],*row["try"],row["avoid"],row["check"],*row["obs"].values())),key)
    require(all(len(compact(v).encode("utf-8")) <= 1600 for v in data.values()),name)
    return {k for key in topics for k in data[key]["obs"]}


def verify(root):
    guides = root/"knowledge/guides"
    routes = catalog(root)
    public_text(compact(routes))
    require(not any(PACK.fullmatch(k.split("/",1)[0]) for k in load(root/"knowledge/av/queries.json")),
            "queries must not shadow extensions")
    books = {n:load(guides/(n+".guide.json")) for n in BOOKS}
    cases = books["av-cases"]
    first = {f"R{i:03}" for i in range(1,82)}
    require({k for k in cases if k.startswith("R") and "/" not in k} == first, "av-cases")
    reserved = first.copy()
    for path in sorted(guides.glob("av-pack-*.guide.json")):
        name = path.name.removesuffix(".guide.json")
        books[name] = book = load(path)
        ids = validate_pack(name,book)
        require(not reserved.intersection(ids), name+" duplicate evidence")
        reserved.update(ids)
    decisions = set()
    count = 0
    for name,book in books.items():
        public_text(compact(book))
        require(book["meta"]["entry"] == name+"/index" and book["meta"]["optional"] is True, name)
        for key, row in book.items():
            path = name+"/"+key
            require(len(compact(row))<=1600,path)
            count += 1
            if not isinstance(row,dict):
                continue
            for link in row.get("see",[]):
                target,_,section = link.partition("/")
                require(section in books.get(target,{}), path+" → "+link)
            if "try" in row:
                require(ROUTE.fullmatch(path) and all(row.get(k) for k in FIELDS)
                        and isinstance(row["try"],list),path)
                if not key.startswith("use/"):
                    require(row.get("when") and row.get("obs")
                            and set(row["obs"]) <= (reserved if PACK.fullmatch(name) else first), path)
                decisions.add(path)
    require(decisions==set(routes),"queries")
    from .experience_tools import links
    require(set(links())=={k for k in routes if not k.startswith("av-pack-")},"tool links")
    index=books["av"]["index/map"]
    require({group+"/"+key for group,items in index.items() for key in items}==set(links())
            and all(isinstance(label,str) and label.strip() for items in index.values() for label in items.values()),
            "agent map")
    for rid in first:
        stats = cases[rid+"/stats"]
        start,end = (Decimal(str(v)) for v in stats["body_s"])
        stamp,seq = cases[rid+"/seq"].split("|")
        parts = seq.split()
        require(start*100 == int(stamp) and len(parts) == stats["shots"]
                and all(re.fullmatch(r"[SPFADG][1-9]\d*",x) for x in parts)
                and sum(int(x[1:]) for x in parts)==(end-start)*100, rid)
    for group in cases["find"].values():
        if isinstance(group,dict):
            for entries in group.values():
                require(set(entries.split()) <= first,"find")
    from .experience_camera import verify_camera
    camera = verify_camera(books["av-camera"],cases,first)
    extras = []
    for name in ("axis","crop"):
        rel = f"knowledge/av/{name}.svg"
        spec = books["av-visual"][name+"/diagram"]
        require(spec["required"] is False and spec["file"]==rel, name)
        file = root/rel
        if file.is_file() and file.resolve()==file:
            extras.append(name)
    version = sha256(compact([books,routes,links()]).encode("utf-8")).hexdigest()[:20]
    return dict(ok=True, version=version, records=count, decisions=len(decisions), camera=camera,
                examples=len(reserved), optionalArt=extras, extensions=len(books)-len(BOOKS))
