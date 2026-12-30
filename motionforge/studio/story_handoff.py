"""Check which references the user selected for a single episode."""
from motionforge.dreamina_credits import receipt_limit
from motionforge.schema.project import resolve_asset
from . import story_episode, story_materials


def generation(store, name, assets, units=None):
    """Authorization is scoped to this script and the explicitly checked reference files."""
    doc = store.document
    ep = story_episode.detail(doc,name)
    if ep.get("ad"):
        from .story_ad import generation as ad_generation
        plan = story_episode.find_episode(doc, name)
        if plan.get("published") != story_episode.board_stamp(plan):
            raise ValueError("请先将当前版本同步到分镜画布")
        result = ad_generation(story_episode.detail(doc, name, include_disabled=True), units, assets)
        published = {s["id"]: s for s in doc.get("story", []) if s.get("episode") == name}
        for job in result["shots"]:
            shot = published.get(job["shot"], {})
            take = next((t for t in shot.get("takes", []) if t["id"] == plan["batch"]), None)
            if (not take or take.get("status") != "pending" or take.get("assetId") or take.get("submitId")
                    or take.get("provider") != "即梦" or take.get("taskId") != f"{job['shot']}/{plan['batch']}"):
                raise ValueError(f"镜 {job['code']} 的任务已变化或已经提交，请先核对回执或另建批次")
            if (take.get("prompt") != ep["ad"]["prompts"][job["code"]]
                    or [r["assetId"] for r in take.get("refs", [])] != job["refs"]):
                raise ValueError(f"镜 {job['code']} 的画布用图或提示词已变化，请先核对再提交")
            job["taskId"] = take["taskId"]
        for key in assets:
            media = doc["assets"][key]
            if media["type"] != "image" or not resolve_asset(store.path.parent, media["src"]).stat().st_size:
                raise ValueError("请核对广告分镜的参考图")
        result.update(fps=ep["ad"]["fps"], ratio=ep.get("shotRatio"), batch=plan["batch"])
        return result
    if units is not None:
        raise ValueError("仅广告片可以按广告镜号选择")
    script = story_episode.content(ep,"prompts")
    if not script.strip():
        raise ValueError("请先写好本集即梦 AI 脚本")
    all_cards = story_episode.detail(doc, name, include_disabled=True)
    disabled = {c["id"] for c in all_cards["materials"] if c.get("disabled")}
    if disabled.intersection(story_materials.mentions(all_cards, script, strict=True)):
        raise ValueError("即梦 AI 脚本还在引用已停用的素材，请更换或移除 @ 引用")
    refs = [c for c in ep["materials"] if c.get("assetId") in assets]
    if set(assets)!={c["assetId"] for c in refs} or len(set(assets))!=len(assets):
        raise ValueError("参考素材已变化，请重新核对本集所选的图片和音色")
    for asset in assets:
        file = resolve_asset(store.path.parent,doc["assets"][asset]["src"])
        if not file.stat().st_size:
            raise ValueError("参考文件为空，请检查所选素材")
    return dict(script=story_episode.digest(script),assets=assets, cards=[c["id"] for c in refs],
                voices=[a for a in assets if doc["assets"][a]["type"]=="audio"],
                provider="即梦",maxCredits=receipt_limit({}),requireQuote=True,autoPick=False)
