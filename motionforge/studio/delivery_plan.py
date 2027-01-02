"""Offline route and source diagnostics. No app probes, work submission or test renders."""
from collections import Counter
from pathlib import Path

from motionforge.core.render_plan import active_layers, timeline_assets, timeline_look_files
from motionforge.core.timebase import frame_count
from motionforge.export.compatibility import EDITORS, unsupported
from motionforge.export.movie_range import export_canvas, hide_layers, mute, resolve_range
from motionforge.io import read_spec
from motionforge.schema import Project
from motionforge.schema.project import resolve_asset
from motionforge.schema.temporal import transition_windows
from .review import fingerprint

MOVIES = {"mp4":"BT.709 H.264 4:2:0", "mov":"BT.709 ProRes 4444 alpha", "webm":"BT.709 VP9 alpha"}
OPTIONS = {"route","media","firstFrame","lastFrame","resolution","fps","mute","hiddenLayers","hideText","resumeMiB",
           "colorTrial"}


def metadata(codec):
    """Read FFmpeg's enum values. Ten-bit storage alone is not an HDR indicator."""
    def label(value, names):
        return names.get(value, "unknown" if value in (None,0,2) else str(value))
    components = getattr(getattr(codec,"format",None),"components",())
    return dict(transfer=label(codec.color_trc,{1:"bt709",13:"sRGB",14:"bt2020-10",15:"bt2020-12",16:"PQ",18:"HLG"}),
                primaries=label(codec.color_primaries,{1:"bt709",9:"bt2020",12:"p3-d65"}),
                matrix=label(codec.colorspace,{0:"rgb",1:"bt709",5:"bt470bg",6:"smpte170m",9:"bt2020nc",10:"bt2020c"}),
                range=label(codec.color_range,{1:"limited",2:"full"}),
                bits=max((i.bits for i in components),default=None),pixelFormat=codec.pix_fmt)


def source_headers(path):
    import av
    with path.open("rb") as handle, av.open(handle,options={"protocol_whitelist":"file"}) as media:
        if not media.streams.video:
            raise ValueError("Missing video stream")
        return metadata(media.streams.video[0].codec_context)


def report(path,key,request):
    from motionforge.core.cut_color import original
    from motionforge.export.ffmpeg_pipe import resource_plan,alpha_snapshot
    from .cut_edits import compile_edits
    options = request.get("options",{})
    if (not isinstance(options,dict) or options.keys()-OPTIONS
            or any(type(options.get(k,False)) is not bool for k in ("media","mute","hideText","colorTrial"))):
        raise ValueError("请核对交付选项，media、mute、hideText 和 colorTrial 需布尔值")
    offset,limit = request.get("offset",0),request.get("limit",6)
    if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=24:
        raise ValueError("offset 非负整数，limit 1–24")
    route = options.get("route","mp4")
    if route not in (*MOVIES,*EDITORS,"preview"):
        raise ValueError("请选择 mp4、mov、webm、preview、ae、premiere 或 jianying")
    if route not in MOVIES and options.keys()-{"route","media"}:
        raise ValueError("预览或工程交接按原版检查，请勿传入成片选项")
    doc = read_spec(path)
    stamp = fingerprint(doc)
    if request.get("fingerprint",stamp)!=stamp:
        raise ValueError("请按最新版本检查交付")
    root = path.parent
    if "edits" in request:
        doc,_,_,_ = compile_edits(doc,request["edits"],root=root)
    p = Project.model_validate(doc)
    issues = []
    def note(level, code, **fields):
        issues.append(dict(level=level,code=code,**fields))

    window = None
    if route in MOVIES:
        resolution = options.get("resolution","native")
        rate = options.get("fps")
        if (resolution not in ("native","720","1080","1440","2160")
                or rate is not None and type(rate) not in (int,float)):
            raise ValueError("resolution 使用字符串 native、720、1080、1440 或 2160，fps 为数字")
        hidden = options.get("hiddenLayers")
        if hidden is not None and (not isinstance(hidden,dict) or not all(
                isinstance(ids,list) and all(isinstance(k,str) for k in ids) for ids in hidden.values())):
            raise ValueError("hiddenLayers 需要合成到图层 ID 数组的映射")
        orig = p.meta
        p = export_canvas(p,resolution,rate)
        p = hide_layers(p,hidden,text=options.get("hideText",False))
        if route in ("mov","webm"):
            p = alpha_snapshot(p)
        if options.get("mute"):
            p = mute(p)
        window = resolve_range(orig,options.get("firstFrame"),options.get("lastFrame"),fps=p.meta.fps)
    if route in EDITORS:
        from .local_apps import permission
        if not permission("pr" if route=="premiere" else route):
            note("review","hostDisabled",detail="本机宿主未开启，未探测安装或调用。文件交接与宿主验收分开。")
        for reason in unsupported(p,route):
            note("block","unsupported",detail=reason)
        if route in ("premiere","jianying") and any(t.gainEnvelope or t.duckEnvelope for t in p.audio.tracks):
            note("review","gainKeyframes",detail="按帧近似音量包络，需在目标宿主试听")
    canvas = p.meta.renderCanvas
    if route in ("mp4","webm") and (canvas.width%2 or canvas.height%2):
        note("block","oddCanvas")
    start,end = window or (0,frame_count(p.meta.duration,p.meta.fps))
    layers = list(active_layers(p,window))
    assets = timeline_assets(p,window)
    options_media = options.get("media",False)
    if not options_media and any(a.type=="video" for a in assets.values()):
        note("review","sourceColorUnchecked",detail="media:true 可核对原片色彩标记")
    for name,asset in assets.items():
        try:
            file = original(root,asset) if asset.type=="video" else resolve_asset(root,asset.src)
            if asset.type == "video" and options_media:
                color = source_headers(file)
                if color["transfer"] in ("PQ","HLG"):
                    combined=[]
                    if asset.inputLut or any(l.assetId==name and l.grade and l.grade.enabled for l in layers):
                        combined.append("inputGrade")
                    if any(f.enabled and f.amount for f in p.adjustments):
                        combined.append("adjustments")
                    if route in ("mov","webm") or (color.get("pixelFormat") or "").startswith(("yuva","gbrap")):
                        combined.append("alpha")
                    note("block","hdrToSdr",id=name,color=color,
                         **({"unverifiedCombinations":combined} if combined else {}),
                         detail="当前合成为 SDR，需核准的色调映射和独立 SDR 素材。不能只改标签。")
                elif (color["primaries"] not in ("bt709",) or color["transfer"] not in ("bt709","sRGB")
                      or color["range"]=="unknown" or color["matrix"]=="unknown"):
                    note("review","checkColor",id=name,color=color)
                else:
                    note("info","color",id=name,color=color)
        except (OSError, ValueError, RuntimeError):
            note("block","sourceUnavailable",id=name)
    for i,name in enumerate(timeline_look_files(p,assets,window)):
        try:
            resolve_asset(root,name)
        except (OSError,ValueError):
            note("block","missingFontOrLut",index=i)
    if options_media and transition_windows(p):
        from .visual_edits import validate_sources
        try:
            validate_sources(p,root)
        except (OSError,ValueError):
            note("block","transitionHandles")
    if any(f.kind=="neural" and f.enabled and f.amount for f in p.adjustments):
        note("review","neuralSetup",detail="增强效果需要本机可用的增强组件，检查 workspace neural")
    effects = Counter()
    for layer in layers:
        if layer.shutter and layer.shutter.active:
            effects["shutter"]+=1
        if layer.transitionOut:
            effects["transition"]+=1
        if layer.type=="precomp":
            effects["nested"]+=1
    for track in p.audio.tracks:
        if track.enabled and track.start*p.meta.fps < end and (track.start+track.dur)*p.meta.fps > start:
            if track.syncLayerId:
                effects["syncAudio"]+=1
            if track.bandDuck:
                effects["bandDuck"]+=1
            if track.gainEnvelope or track.duckEnvelope:
                effects["gainEnvelope"]+=1
    if route=="preview":
        from .server import needs_precision_preview
        route_name = "Skia" if any(map(needs_precision_preview,layers)) else "GPU eligible subject to client capabilities"
    elif route in MOVIES:
        route_name = "Skia · " + MOVIES[route]
    else:
        route_name = "editable · " + route
    levels = Counter(i["level"] for i in issues)
    issues.sort(key=lambda i:("block","review","info").index(i["level"]))
    report = dict(projectId=key,fingerprint=stamp,trial="edits" in request,route=route_name,
                  state="blocked" if levels["block"] else "review" if levels["review"] else "planned",
                  canvas=[canvas.width,canvas.height],fps=p.meta.fps,frames=[start,end],
                  effects=dict(effects),assets=len(assets),externalSubmissions=0,levels=dict(levels),
                  issues=issues[offset:offset+limit],total=len(issues),offset=offset)
    if route in MOVIES:
        report["resources"] = resource_plan(p,end-start,alpha=route!="mp4")
        if options.get("colorTrial"):
            from motionforge.export.color_trial import controls
            report["colorTrial"]=controls()
        if "resumeMiB" in options:
            from motionforge.export.checkpoints import plan
            report["resume"] = plan(p,(start,end),options["resumeMiB"])
        if route=="mp4":
            report["encoding"] = "NVENC if eligible and available, otherwise libx264" if (
                146<=canvas.width<=4096 and 50<=canvas.height<=4096) else "libx264"
    if offset+limit < len(issues):
        report["nextOffset"] = offset+limit
    return report
