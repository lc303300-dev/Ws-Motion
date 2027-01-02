"""Rehearse editorial relationships with the real compiler. Never apply a plan."""
from math import ceil, floor

from motionforge.core.timebase import frame_count
from motionforge.io import read_spec
from . import continuity, native_log
from .cut_edits import compile_edits, rows, select, video_rows
from .review import fingerprint


def _integer(value, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError("请用符合范围的整数帧")
    return value


def _roll(doc, target, options, protected, root):
    if options.keys()-{"minLeft","minRight","window","events","audio","preferred"}:
        raise ValueError("剪点需要 minLeft/minRight 展示帧数、window 帧区间、events 事件帧或 audio 音轨")
    if not isinstance(target,str) or not target.startswith("layer:"):
        raise ValueError("请指定前一个视频镜头 layer:ID")
    left, = select(doc,target)
    following = [r for r in video_rows(doc) if r["start"]==left["end"]]
    if left["track"]!="video" or not left["item"].get("enabled",True) or len(following)!=1:
        raise ValueError("需要两个相邻的已启用主视频镜头")
    right = following[0]
    if any(r["item"].get("timeRemap") or r["item"].get("loop") or r["item"].get("playbackRate",1)<=0
           for r in (left,right)):
        raise ValueError("自动选点仅限正向恒速相邻镜头，其他情况用 edits 试算")
    fps=doc["meta"]["fps"]
    current=round(left["end"]*fps)
    if abs(current-left["end"]*fps)>1e-5:
        raise ValueError("请先确认未对齐整帧的剪点")
    first,last=frame_count(left["start"],fps),frame_count(right["end"],fps)
    lo=first+_integer(options.get("minLeft",1),1)
    hi=last-_integer(options.get("minRight",1),1)
    constraints = [("display",lo,hi)]
    if "window" in options:
        window=options["window"]
        if not isinstance(window,list) or len(window)!=2 or _integer(window[0])>=_integer(window[1]):
            raise ValueError("window 为非空的半开工程帧区间")
        constraints.append(("window",window[0],window[1]-1))
    prev, nxt=left["item"],right["item"]
    limit=doc["assets"][prev["assetId"]].get("duration")
    head=nxt.get("mediaStart",0)/nxt.get("playbackRate",1)
    high=left["start"]+(limit-prev.get("mediaStart",0))/prev.get("playbackRate",1) if limit else left["end"]
    constraints.append(("handles" if limit else "unknownLeftTail",
                        ceil((right["start"]-head)*fps-1e-6),floor(high*fps+1e-6)))
    if any(r["key"] in protected for r in (left,right)):
        constraints.append(("protected",current,current))
    lo=max(a for _,a,_ in constraints)
    hi=min(b for _,_,b in constraints)
    events=options.get("events",[])
    if not isinstance(events,list) or len(events)>512:
        raise ValueError("events 需要不超过 512 个非负整数事件帧")
    events={_integer(f) for f in events}
    preferred=_integer(options.get("preferred",current))
    detail=dict(cut=current,adjacent=right["key"],window=[lo,hi+1] if lo<=hi else None,
                constraints={label:[a,b+1] if a<=b else None for label,a,b in constraints})
    if lo>hi:
        return [], dict(detail,conflict="noFeasibleCut")
    if "audio" in options:
        from .rhythm import analyze
        name=options["audio"]
        if not isinstance(name,str) or not name.startswith("audio:"):
            raise ValueError("audio 需要一条已启用的音轨 audio:ID")
        track,=select(doc,name)
        start=max((lo-.5)/fps,track["start"])
        end=min((hi+.5)/fps,track["end"])
        if start<end:
            response=analyze(doc,root,dict(target=name,start=start,end=end,details=True))
            events.update(row["frame"] for row in response["onsets"])
            detail["audioWindow"]=[start,end]
        else:
            detail["audioWindow"]=None
    usable=[f for f in events if lo<=f<=hi]
    frame=min(usable,key=lambda f:(abs(f-preferred),abs(f-current),f)) if usable else min(hi,max(lo,preferred))
    detail.update(selected=frame,onEvent=bool(usable),ignoredEvents=len(events)-len(usable),
                  rightSourceIn=round(nxt.get("mediaStart",0)+(frame-current)/fps*nxt.get("playbackRate",1),9),
                  reviewFrames=[max(first,min(current,frame)-1),min(last,max(current,frame)+2)])
    edits=[] if current==frame else [dict(op="roll",target=target,at=frame/fps)]
    return edits,detail


def _diff(source,updated,changed,removed,offset,limit):
    before,after=({r["key"]:r for r in rows(d)} for d in (source,updated))
    def span(table,k,doc):
        fps=doc["meta"]["fps"]
        return [frame_count(table[k][s],fps) for s in ("start","end")] if k in table else None
    names=list(dict.fromkeys(changed+removed))
    # Parent changes can affect the screen even when the child row didn't change.
    influences=set(names)
    for d in (before,after):
        children={}
        for k,r in d.items():
            if parent:=r["item"].get("parent"):
                children.setdefault("layer:"+parent,[]).append(k)
        pending=list(influences)
        while pending:
            for child in children.get(pending.pop(),()):
                if child not in influences:
                    influences.add(child)
                    names.append(child)
                    pending.append(child)
    direct=set(changed+removed)
    entries=[]
    for name in names[offset:offset+limit]:
        item=dict(target=name,track=(before.get(name) or after[name])["track"],
                  before=span(before,name,source),after=span(after,name,updated))
        if name not in direct:
            item["inherited"]=True
        entries.append(item)
    return len(names),entries,influences


def report(path,key,request):
    opts=request.get("options",{})
    if not isinstance(opts,dict):
        raise ValueError("options 需要对象")
    offset=_integer(request.get("offset",0))
    limit=_integer(request.get("limit",8),1)
    if limit>32:
        raise ValueError("limit 不能超过 32")
    doc=read_spec(path)
    stamp=fingerprint(doc)
    if request.get("fingerprint",stamp)!=stamp:
        raise ValueError("工程已变化，请重新试算")
    fps=doc["meta"]["fps"]
    out=dict(projectId=key,fingerprint=stamp,fps=fps,dryRun=True,externalSubmissions=0)
    protected=continuity._keys(request.get("protect",[]),native_log.by_key(doc))
    for e in continuity._active(native_log.events(path)):
        if e["kind"]=="decision":
            protected=protected+e["keep"]
    protected=list(dict.fromkeys(protected))
    out["protected"]=protected[:12]
    out["protectedCount"]=len(protected)
    if "edits" in request:
        if opts or "target" in request:
            raise ValueError("请分开试算指定 edits 和建议剪点")
        edits=request["edits"]
        if not isinstance(edits,list) or not edits:
            raise ValueError("edits 需要非空数组")
    elif "shiftFrames" in opts:
        if opts.keys()!={"shiftFrames"} or type(opts["shiftFrames"]) is not int or not opts["shiftFrames"]:
            raise ValueError("请给出整体位移的非零整数帧")
        targets=request.get("target")
        if not isinstance(targets,list) or not targets or not all(isinstance(k,str) for k in targets):
            raise ValueError("请显式列出联动对象的稳定 ID")
        select(doc,targets)
        edits=[dict(op="shift",target=targets,delta=opts["shiftFrames"]/fps)]
        out["edits"]=edits
    else:
        edits,summary=_roll(doc,request.get("target"),opts,protected,path.parent)
        out.update(summary)
        if "conflict" in out:
            return dict(out,state="conflict")
        out["edits"]=edits
    try:
        if edits:
            result,patches,changed,removed=compile_edits(doc,edits,root=path.parent)
        else:
            result,patches,changed,removed=doc,[],[],[]
        continuity.edit_guard(path,key,doc,result,dict(edits=edits,protect=protected),changed,removed)
    except (ValueError,KeyError) as exc:
        out.pop("edits",None)
        return dict(out,state="conflict",conflict=str(exc)[:200])
    total,entries,affected=_diff(doc,result,changed,removed,offset,limit)
    impacted=affected.intersection(protected)
    if impacted:
        out.pop("edits",None)
        return dict(out,state="conflict",conflict="protectedParent",targets=sorted(impacted)[:8])
    out.update(state="trial" if patches else "unchanged",total=total,items=entries,offset=offset,
               seconds=[doc["meta"]["duration"],result["meta"]["duration"]],afterFps=result["meta"]["fps"],
               sections=[op["path"] for op in patches])
    if offset+limit<total:
        out["nextOffset"]=offset+limit
    return out
