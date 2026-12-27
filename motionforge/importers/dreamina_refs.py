"""Translate local image mentions to Dreamina Canvas inline node references."""
import json
import re
from pathlib import Path


def image_parts(prompt, refs):
    """Resolve by exact label, not mention order. Return text/assetId pairs."""
    names = {}
    for ref in refs:
        asset = ref["assetId"]
        label = ref.get("label")
        if not label or not asset or ref.get("kind", "image") != "image":
            raise ValueError("请使用带名称和素材 ID 的图片引用")
        if label in names and names[label] != asset:
            raise ValueError(f"同名图片 @{label}，请改名后重新引用")
        names[label] = asset
    if not refs:
        return [(prompt, None)]
    if "{{" in prompt:
        raise ValueError("工程稿请用 @素材名，不能混入未核对的节点")
    pattern = r"[@＠](" + "|".join(map(re.escape, sorted(names, key=len, reverse=True))) + r")(?![a-zA-Z0-9_-])"
    parts, used, pos = [], set(), 0
    for match in re.finditer(pattern, prompt):
        asset = names[match[1]]
        parts.append((prompt[pos:match.start()], asset))
        used.add(asset)
        pos = match.end()
    parts.append((prompt[pos:], None))
    for text, _ in parts:
        if re.search(r"(?<![\w.+-])[@＠]|(?<![A-Za-z0-9])图(?:片)?\s*[一二三四五六七八九十1-9]", text):
            raise ValueError("存在未绑定的图片说明，请用 @ 选择实际素材，不能只写图一、图二")
    missing = [name for name, asset in names.items() if asset not in used]
    if missing:
        raise ValueError("请在提示词中用 @ 引用 " + "、".join(missing))
    return parts


def bind_images(job, nodes):
    if not isinstance(job, dict) or not isinstance(nodes, dict) or not isinstance(job.get("prompt"), str):
        raise ValueError("需要单个待生成任务和素材 ID 到图片节点 ID 的映射")
    refs = job.get("refs")
    if not isinstance(refs, list) or not refs or not all(
            isinstance(r, dict) and isinstance(r.get("assetId"), str) and isinstance(r.get("label"), str)
            for r in refs):
        raise ValueError("需要逐项带 assetId 和 label 的有序参考图")
    ids = [r["assetId"] for r in refs]
    if len(set(ids)) != len(ids) or set(ids) != set(nodes):
        raise ValueError("本组图片和节点映射不符，请逐项核对素材 ID")
    if any(not isinstance(n, str) or not re.fullmatch(r"node_[A-Za-z0-9_-]+", n) for n in nodes.values()):
        raise ValueError("请使用实际的图片节点 ID")
    if len(set(nodes.values())) != len(ids):
        raise ValueError("不同图片不能绑定到同一个节点")
    parts = image_parts(job["prompt"], refs)
    prompt = "".join(text + ("{{node:" + nodes[key] + "}}" if key else "") for text, key in parts)
    return ["--prompt", prompt, *(arg for key in ids for arg in ("--ref", "node:" + nodes[key]))]


def prepare_args(args):
    """Offline preflight and node creation use exactly the same arguments."""
    if args[:1] == ["bind-prompt"]:
        if len(args) != 3:
            raise ValueError("用法：dreamina bind-prompt job.json nodes.json")
        files = args[1:]
        rest = []
    elif args[:3] == ["node", "create", "video"] and "--story-job" in args:
        idx = args.index("--story-job")
        files = args[idx+1:idx+3]
        rest = args[:idx] + args[idx+3:]
        if len(files) != 2 or any(a.split("=")[0] in {"--ref", "--prompt", "--story-job"} for a in rest):
            raise ValueError("--story-job job.json nodes.json 自动生成 --prompt 和 --ref，请勿重复指定")
    else:
        return args
    return rest + bind_images(*(json.loads(Path(p).read_text(encoding="utf-8-sig")) for p in files))
