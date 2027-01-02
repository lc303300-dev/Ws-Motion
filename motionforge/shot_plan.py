"""Offline review of shot requirements supplied by the directing agent."""

import json
from pathlib import Path


SCENE = {
    "performance": "表演、姿态和动作连续",
    "interaction": "主体接触、遮挡和反应同步",
    "material": "流体、布料或光影随运动变化",
    "space": "视差、遮挡和新露出的空间可信",
    "change": "形态演化和前后状态连贯",
}
NEEDS = set(SCENE) | {"edit", "graphics", "geometry"}
ROUTES = {"reuse", "motion", "three", "cinema", "dreamina", "blender"}


def review_shot(shot):
    if not isinstance(shot, dict) or any(
        not isinstance(shot.get(k), str) or not shot[k].strip()
        for k in ("id", "goal", "evidence", "check")
    ):
        raise ValueError("每镜须填写 id、goal、evidence、check")
    needs = shot.get("needs")
    if not isinstance(needs, list) or not needs or any(
        not isinstance(n, str) or n not in NEEDS for n in needs
    ):
        raise ValueError(f"{shot['id']} needs 请选择 {sorted(NEEDS)}")
    if type(shot.get("covered")) is not bool:
        raise ValueError(f"{shot['id']} covered 须明确已有素材是否包含所需运动")
    scene = [reason for key, reason in SCENE.items() if key in needs]
    post = []
    if shot["covered"]:
        route, reason = "reuse", "已有素材满足目标，按验收点核对选段"
    elif "geometry" in needs:
        route, reason = "three", "优先内置三维工作室、Three.js render-3d 或 Cinema，见 THREE-STUDIO"
        if scene:
            post.append("分离精确结构，仅在即梦已开启时评估用它生成可独立合成的环境或表演")
    elif scene:
        route, reason = "dreamina", "仅在已授权且可用时整镜优先，" + "、".join(scene)
    else:
        route, reason = "motion", "可由剪辑、图形或精确排版完成"
    compatible = {route}
    if route == "reuse" and not scene and "geometry" not in needs and (
        "graphics" in needs or "edit" in needs
    ):
        compatible.add("motion")
    if "graphics" in needs and route != "motion":
        post.append("字标、版式和精确图形留给 Motion")
    proposed = shot.get("proposed")
    if not isinstance(proposed, str) or proposed not in ROUTES:
        raise ValueError(f"{shot['id']} proposed 请选择 {sorted(ROUTES)}")
    if route in {"three", "motion"}:
        compatible.add("cinema")
    tools = shot.get("tools", [proposed])
    if (not isinstance(tools, list) or not tools or
            any(not isinstance(name, str) or not name.strip() for name in tools)):
        raise ValueError(f"{shot['id']} tools 须为非空工具名数组")
    result = dict(id=shot["id"], route=route, reason=reason, post=post, check=shot["check"],
                  proposed=proposed, tools=list(dict.fromkeys(name.strip() for name in tools)),
                  evidence=shot["evidence"])
    for field in ("rationale", "verification"):
        if field in shot:
            if not isinstance(shot[field], str) or not shot[field].strip():
                raise ValueError(f"{shot['id']} {field} 须记录具体依据")
            result[field] = shot[field]
    if proposed == "blender" or any(name.casefold() == "blender" for name in result["tools"]):
        from .studio.local_apps import permission
        if not permission("blender"):
            result["review"] = "Blender 未授权，不能探测或调用。三维优先使用内置 Three.js 或 Cinema。"
            return result
    if proposed not in compatible:
        why = shot.get("override")
        if not isinstance(why, str) or not why.strip():
            result["review"] = f"原方案 {proposed} 与建议 {route} 不同：确认效果更佳时用 override 说明判断（勿为省积分降级），否则改用建议方案"
        else:
            result.update(override=why)
    return result


def review_plan(path, *, summary=False, selected=(), since=None):
    shots = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(shots, list) or not shots:
        raise ValueError("镜头计划须为非空 JSON 数组")
    results = [review_shot(s) for s in shots]
    if len({s["id"].strip() for s in results}) != len(results):
        raise ValueError("镜头 id 重复")
    gates = {"needsReview": [s["id"] for s in results if "review" in s],
             "overridden": [s["id"] for s in results if "override" in s],
             "notice": "仅供选型。执行前核对用户授权、服务开关和整批报价。"}
    result = {"shots": results, **gates}
    if not (summary or selected or since is not None):
        return result
    from .agent_output import digest
    # Always run every check. Goal/evidence changes and permission-dependent
    # results must invalidate a receipt even when the suggested route is identical.
    cursor = digest([str(Path(path).resolve()), shots, results, list(selected), gates])
    if since == cursor:
        return dict(gates, unchanged=True, total=len(shots), cursor=cursor)
    return dict(summarize_plan(result, selected), cursor=cursor)


def summarize_plan(result, selected=()):
    """Group identical advice. Reviewing a subset never narrows the plan's warnings."""
    groups = {}
    details = []
    missing = set(selected)
    for shot in result["shots"]:
        if shot["id"] in selected:
            details.append(shot)
            missing.discard(shot["id"])
        advice = {k: shot[k] for k in ("proposed", "route", "reason", "post", "review") if shot.get(k)}
        key = (shot["proposed"], shot["route"], shot["reason"], tuple(shot["post"]), shot.get("review"))
        groups.setdefault(key, dict(advice, ids=[]))["ids"].append(shot["id"])
    if missing:
        raise ValueError(f"镜头计划中找不到 {sorted(missing)}")
    out = {k: v for k, v in result.items() if k != "shots"}
    out.update(total=len(result["shots"]), groups=list(groups.values()))
    if details:
        out["shots"] = details
    return out
