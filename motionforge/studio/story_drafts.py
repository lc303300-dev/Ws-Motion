"""Compare independent story drafts to existing native receipts. Never replay an edit."""
from collections import defaultdict
from graphlib import TopologicalSorter

from . import native_log, story_episode
from .review import fingerprint


def _records(doc):
    for shot in doc.get("story", ()):
        yield ("shot", "", shot["id"]), shot
    for ep in doc.get("drama", ()):
        name = ep["name"]
        for card in ep.get("materials", ()):
            yield ("card", name, card["id"]), card
        for stage, page in ep.get("pages", {}).items():
            yield ("stage", name, stage), page
        if ep.get("ad"):
            yield ("stage", name, "ad"), ep["ad"]


class _Index:
    """Only hash the affected rows and their inputs. No media reads or machine-specific timestamps."""

    def __init__(self, doc):
        self.doc = doc
        self.records = dict(_records(doc))
        self.episodes = {ep["name"]: ep for ep in doc.get("drama", ())}
        self.layers = {layer["id"]: layer for layer in doc["compositions"]["main"]["layers"]}
        self.units, self.assets = defaultdict(set), defaultdict(set)
        self.sources = {}
        for name, ep in self.episodes.items():
            for card in ep.get("materials", ()):
                for unit in card.get("tasks", ()):
                    self.units[name, unit].add(card["id"])
                if card.get("assetId"):
                    self.assets[name, card["assetId"]].add(card["id"])
                for old in card.get("candidates", ()):
                    self.assets[name, old["assetId"]].add(card["id"])

    def _asset(self, key):
        return self.doc.get("assets", {}).get(key)

    def _source(self, name, key):
        # A new unused candidate does not change downstream inputs.
        if (name, key) not in self.sources:
            card = self.records.get(("card", name, key), {})
            recipe = card.get("recipe") or {}
            ep = self.episodes.get(name, {})
            style = ep.get("sceneStyleId") if card.get("kind") in ("scene", "shot") else None
            self.sources[name, key] = None
            self.sources[name, key] = fingerprint([
                {k: v for k, v in card.items() if k not in ("candidates", "aliases", "tasks")},
                [self._asset(a) for a in (card.get("assetId"), recipe.get("imageId"), style)],
                ep.get("shotRatio") if card.get("kind") == "shot" else None,
                [self._source(name, ref) for ref in recipe.get("links", ())],
            ])
        return self.sources[name, key]

    def stamp(self, target):
        kind, name, key = target
        row = self.records.get(target)
        if row is None:
            return None
        if kind == "card":
            inputs = self._source(name, key)
        elif kind == "stage":
            ep = self.episodes[name]
            inputs = (story_episode.board_stamp(ep) if key == "ad"
                      else story_episode.source_stamp(ep, key))
        else:
            name = row.get("episode", "")
            layer = self.layers.get(row.get("layerId"))
            cards = set(self.units.get((name, row.get("unit")), ()))
            media = set()
            for take in row.get("takes", ()):
                if take.get("assetId"):
                    media.add(take["assetId"])
                for ref in take.get("refs", ()):
                    media.add(ref["assetId"])
                    cards.update(self.assets.get((name, ref["assetId"]), ()))
            inputs = [layer, [self._asset(a) for a in sorted(media)],
                      [self._source(name, card) for card in sorted(cards)]]
        return fingerprint([target, row, inputs])


def _label(target):
    kind, name, key = target
    return {kind: key, **({"episode": name} if name else {})}


def changed_drafts(before, after):
    """Extra evidence in the existing signed write-ahead event, never another progress file."""
    old, current = dict(_records(before)), _Index(after)
    result = []
    for key in sorted(old.keys() | current.records.keys()):
        if old.get(key) == current.records.get(key):
            continue
        if all(native_log.clean_text(v) and "://" not in v and not v.startswith("/") for v in key):
            result.append(dict(_label(key), stamp=current.stamp(key)))
    return result


def _ids(values):
    if (not isinstance(values, list) or len(values) > 4096
            or any(not isinstance(v, str) or not v.strip() for v in values)
            or len(set(values)) != len(values)):
        raise ValueError("请按组提供不重复的稳定 ID 数组")
    return values


def _plan(options):
    groups = options.get("groups")
    if "key" in options:
        if groups is not None:
            raise ValueError("单个 key 和 groups 请选择其一")
        groups = [{"requestId": options["key"]}]
    if not isinstance(groups, list) or not 1 <= len(groups) <= 512:
        raise ValueError("请提供 key 或 1–512 组草案回执")
    plan, deps = {}, {}
    for group in groups:
        if (not isinstance(group, dict) or type(group.get("planned", False)) is not bool
                or group.keys() - {"requestId", "shots", "episode", "cards", "stages", "dependsOn", "planned"}):
            raise ValueError("请核对草案组字段")
        request = group.get("requestId")
        native_log.identify(request)
        if request in plan:
            raise ValueError("不能重复使用 requestId")
        name = group.get("episode", "")
        if not isinstance(name, str) or ((group.get("cards") or group.get("stages")) and not name.strip()):
            raise ValueError("核对资料卡或稿件需指定 episode")
        targets = [(kind, "" if kind == "shot" else name, key) for kind in ("shot", "card", "stage")
                   for key in _ids(group.get(kind + "s", []))]
        plan[request] = (targets, group.get("planned", False))
        deps[request] = _ids(group.get("dependsOn", []))
    if any(set(links) - plan.keys() for links in deps.values()):
        raise ValueError("dependsOn 必须指向同组清单中的 requestId")
    return plan, deps, list(TopologicalSorter(deps).static_order())


def rows(spec, doc, options):
    """Consult each requested receipt exactly once. A missing response never means retry."""
    plan, deps, order = _plan(options)
    index = _Index(doc)
    states, result = {}, []
    digest = None
    for request in order:
        targets, planned = plan[request]
        try:
            event = native_log.lookup(spec, request)
        except (ValueError, OSError):
            event = {"state": "unreadable"}
        recorded = {}
        for item in (event or {}).get("storyDrafts", ()):
            kind = next(k for k in ("shot", "card", "stage") if k in item)
            recorded[kind, item.get("episode", ""), item[kind]] = item["stamp"]
        receipt = (event or {}).get("state", "missing")
        blocked = [dep for dep in deps[request] if states[dep] != "completed"]
        linked = bool(set((event or {}).get("sections", ())) - {"story", "storyFollowTimeline", "drama"})
        if event and (receipt == "pending" or linked) and digest is None:
            digest = fingerprint(doc)
        statuses = set()
        for target in targets or list(recorded) or [None]:
            row = dict(requestId=request, receipt=receipt, **(_label(target) if target else {}))
            if event is None:
                status, reason = ("remaining", "planned") if planned else ("unknown", "noReceipt")
            elif event.get("kind") != "edit":
                status, reason = "unknown", "invalidReceipt"
            elif receipt == "notApplied":
                status, reason = "remaining", "notApplied"
            elif receipt != "verified":
                status, reason = "unknown", "checkReceipt"
                if receipt == "pending" and digest == event.get("after"):
                    row["next"] = "recover"
            elif target not in recorded:
                status, reason = "unknown", "noTargetEvidence"
            elif linked and digest != event["after"]:
                status, reason = "conflict", "linkedTransaction"
            elif index.stamp(target) != recorded[target]:
                status, reason = "conflict", "changed"
            elif blocked:
                status, reason = "conflict", "checkDependencies"
            else:
                status, reason = "completed", "verified"
            if blocked:
                row["blockedBy"] = blocked if options.get("full") else blocked[:3]
            if linked:
                row["linkedTransaction"] = True
            if status != "completed":
                row["reason"] = reason
            statuses.add(status)
            result.append(dict(row, status=status))
        states[request] = "completed" if statuses == {"completed"} else "check"
    return result
