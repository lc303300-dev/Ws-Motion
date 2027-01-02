"""Small, offline review windows on the half-open project frame clock."""
from collections import defaultdict

from motionforge.core.animation import curves
from motionforge.core.timebase import frame_count
from motionforge.schema import Project
from motionforge.schema.temporal import transition_windows
from .cut_edits import compile_edits, rows, select
from .review import fingerprint


def _windows(doc, project, targets, old_rows, global_change):
    fps = project.meta.fps
    stop = frame_count(project.meta.duration, fps)
    by_id = {layer.id:layer for layer in project.compositions["main"].layers}
    entries = {r["key"]:r for r in rows(doc)}
    events = defaultdict(list)

    def mark(k, first, end, reason, order):
        a, b = max(0,first), min(stop,end)
        if a < b:
            events[k].append((a,b,reason,order))

    if global_change:
        for i in range(8):
            f = round((stop-1)*i/7)
            mark("composite",f,f+1,"global",2)
    for k, before in old_rows.items():
        a,b = (frame_count(t,fps) for t in before[1:3])
        current = entries.get(k)
        if current is None or not current["item"].get("enabled",True) or (
                current["start"],current["end"]) != tuple(before[1:3]):
            for edge in (a,b):
                mark("composite" if not k.startswith("audio:") else k,edge-1,edge+1,"oldCut",1)

    def selected(k):
        return targets is None or k in targets

    for win in transition_windows(project):
        if selected("layer:"+win.left) or selected("layer:"+win.right):
            for f in (win.start, win.cut, win.end-1):
                mark("composite", f-1, f+2, "transition",0)
    for key, row in entries.items():
        item = row["item"]
        if not selected(key) or not item.get("enabled",True) or item.get("type")=="null":
            continue
        a,b = frame_count(row["start"],fps), min(stop,frame_count(row["end"],fps))
        if b <= a:
            continue
        kind = key.partition(":")[0]
        if kind != "layer":
            group = key if kind == "audio" else "composite"
            for edge in (a,b):
                mark(group,edge-1,edge+1,"audioEdge" if kind=="audio" else "effectEdge",2)
            if kind == "audio":
                envelopes=[(item.get(name) or ()) for name in ("gainEnvelope","duckEnvelope")]
                envelopes.append((item.get("bandDuck") or {}).get("envelope") or ())
                for envelope in envelopes:
                    for point in envelope:
                        f = frame_count(row["start"]+point["t"],fps)
                        mark(group,max(a,f-1),min(b,f+2),"gain",3)
            continue
        layer = by_id[item["id"]]
        mark(key,a,min(a+2,b),"in",2)
        mark(key,max(a,b-2),b,"out",2)
        if a or b<stop:
            for f in (a,b):
                if 0 < f < stop:
                    mark("composite",f-1,f+1,"cut",2)
        mid = (a+b-1)//2
        mark(key,mid,mid+1,"read" if layer.type=="text" else "hold",1 if layer.type=="text" else 4)
        # Inherited motion affects on-screen position even if the child itself
        # has no keyframes. A group may have a long chain of disabled parents.
        seen = set()
        node = layer
        while node and node.id not in seen:
            seen.add(node.id)
            for curve in curves(node):
                for p in curve.k:
                    f = frame_count(p.t,fps)
                    if a <= f < b:
                        mark(key,max(a,f-1),min(b,f+2),"key" if node is layer else "parentKey",
                             0 if a < f < b-1 else 2)
            node = by_id.get(node.parent)

    result = []
    for key, events_for_key in events.items():
        group = None
        for start,end,reason,priority in sorted(events_for_key):
            if group is not None and start<=group[1] and start<group[0]+12:
                group[1] = min(group[0]+12,max(group[1],end))
                group[3].add(reason)
                group[4] = min(group[4],priority)
                start=group[1]
            if start<end:
                group = [start,end,key,{reason},priority]
                result.append(group)
    return sorted(result,key=lambda r:(r[4], r[0], r[2]))


def _probe(doc,root,row,fps,budget,windows):
    key = row["target"]
    a,b = row["frames"]
    if not key.startswith("layer:"):
        row["review"] = "listen" if key.startswith("audio:") else "composite"
        return 0
    if any(key[6:] in (w.left,w.right) and a<w.end and b>w.start for w in windows):
        row["review"] = "composite"
        return 0
    if b-a>budget:
        row["review"] = "overBudget"
        return 0
    from .motion_check import analyze
    try:
        item = next(r["item"] for r in rows(doc) if r["key"]==key)
        stop = min(doc["meta"]["duration"],item.get("out") or doc["meta"]["duration"])
        result = analyze(doc,root,dict(target=key,start=max(a/fps,item.get("in",0)),end=min(b/fps,stop)))
    except (ValueError, OSError, RuntimeError, ArithmeticError) as exc:
        row["review"] = "unavailable"
        row["error"] = type(exc).__name__
        return b-a
    row["checked"] = result["checked"]
    row["flags"] = {k:v for k,v in result["spans"].items() if k!="unchanged"}
    if not result["occlusionMeasured"]:
        row["review"] = "nonNormalBlend"
    return b-a


def report(path, key, request):
    """Evidence is descriptive. A clipped frame can be a deliberate exit."""
    from motionforge.io import read_spec
    opts = request.get("options",{})
    if isinstance(opts,dict) and "compare" in opts:
        if set(opts)!={"compare"} or request.keys() & {"target","edits","since","limit","offset"}:
            raise ValueError("同帧对照单独传 options.compare，不合并试算、分页或窗口扫描")
        from .frame_comparison import report as compare
        doc=read_spec(path)
        stamp=fingerprint(doc)
        if request.get("fingerprint",stamp)!=stamp:
            raise ValueError("版本有变化，请重新核对")
        return compare(path,key,Project.model_validate(doc),stamp,opts["compare"])
    if (not isinstance(opts,dict) or opts.keys()-{"cards","episode","scan","budget"}
            or type(opts.get("scan",False)) is not bool):
        raise ValueError("riskFrames options 支持 cards、episode、scan、budget")
    budget,offset,limit = opts.get("budget",24),request.get("offset",0),request.get("limit",6)
    if (type(budget) is not int or not 1<=budget<=120 or type(offset) is not int or offset<0
            or type(limit) is not int or not 1<=limit<=24):
        raise ValueError("budget 1–120 帧，limit 1–24，offset 非负整数")
    source = read_spec(path)
    stamp = fingerprint(source)
    if request.get("fingerprint",stamp) != stamp:
        raise ValueError("版本有变化，请重新规划验帧")
    doc = source
    old = {}
    global_change = False
    focused = None
    if "since" in request:
        from .agent_context import previous,snapshot,differences
        before = previous(path,request["since"])
        diff = differences(before,snapshot(path,doc))
        focused = set(diff["rows"])
        global_change = bool(diff["sections"])
        old.update({k:before["rows"][k] for k in focused if k in before["rows"]})
    if "edits" in request:
        doc,patches,changed,deleted = compile_edits(source, request["edits"],root=path.parent)
        focused = (focused or set()) | set(changed) | set(deleted)
        for row in rows(source):
            if row["key"] in focused:
                old.setdefault(row["key"],[None,row["start"],row["end"]])
        global_change |= any(p["path"] not in ("/compositions","/audio","/adjustments") for p in patches)
    project = Project.model_validate(doc)
    if "target" in request or "cards" in opts or "episode" in opts:
        # Explicit review scopes also work when no edits have been made.
        focused = set()
        if "target" in request:
            focused.update(r["key"] for r in select(doc,request["target"]))
        if "cards" in opts or "episode" in opts:
            from .story_impact import review_ranges
            focused.update(r["target"] for r in review_ranges(doc,episode=opts.get("episode"),cards=opts.get("cards")))
        old = {k:v for k,v in old.items() if k in focused}
    if focused is not None:
        # Revisit children even for a changed null parent.
        children = defaultdict(list)
        for layer in project.compositions["main"].layers:
            if layer.parent:
                children["layer:"+layer.parent].append("layer:"+layer.id)
        pending = list(focused)
        while pending:
            for child in children[pending.pop()]:
                if child not in focused:
                    focused.add(child)
                    pending.append(child)
    fps = project.meta.fps
    candidates = _windows(doc,project,focused,old,global_change)
    transitions = transition_windows(project)
    page = []
    for a,b,target,reasons,_ in candidates[offset:offset+limit]:
        item = dict(target=target,frames=[a,b],reasons=sorted(reasons))
        if opts.get("scan"):
            budget -= _probe(doc,path.parent,item,fps,budget,transitions)
        page.append(item)
    result = dict(projectId=key,fingerprint=stamp,fps=fps,total=len(candidates),offset=offset,
                  trial=doc is not source,advisory=True,windows=page,
                  scannedFrames=sum(r.get("checked",0) for r in page))
    if opts.get("scan"):
        result["unscannedOnPage"] = sum("checked" not in r for r in page)
    if offset+len(page) < len(candidates):
        result["nextOffset"] = offset+len(page)
    return result
