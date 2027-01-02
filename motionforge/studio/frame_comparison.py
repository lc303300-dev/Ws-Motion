"""Bounded same-frame diagnostics. No proxy creation, contact sheets or movie encodes."""
from contextlib import ExitStack
from hashlib import sha256

from motionforge.core.timebase import frame_count
from motionforge.io import file_version
from motionforge.versions import delivery_for


def picture_stamp(project):
    """The effective export snapshot can hide layers even at the same edit revision."""
    audio_only={key for key,a in project.assets.items() if a.type=="audio"}
    body=project.model_dump_json(by_alias=True,exclude={"audio":True,"assets":audio_only})
    return sha256(body.encode("utf8")).hexdigest()[:24]


def _delivery(spec,key,project,stamp,name,frames):
    from .story_trace import version_entries
    if not isinstance(name,str) or not name:
        raise ValueError("请提供本版已复核交付的文件名或 key")
    matches=list(version_entries(spec,key,name))
    if len(matches)!=1 or matches[0][0]["state"]!="verified":
        raise ValueError("只能对照本版本中带原始记录且内容核验一致的交付")
    row,origin=matches[0]
    if (origin.get("fingerprint")!=stamp or origin.get("pictureSpec")!=picture_stamp(project)
            or origin.get("type")!=".mp4"):
        raise ValueError("交付画面快照不一致或未知，仅支持相同画面版本的 MP4")
    span=origin.get("timeline") or {}
    start=span.get("firstFrame",0)
    last=span.get("lastFrame",frame_count(project.meta.duration,project.meta.fps)-1)
    if not start<=frames[0]<=frames[-1]<=last:
        raise ValueError("所选帧超出交付区间")
    return delivery_for(spec)/row["name"],start


def _metric(a,b):
    import cv2
    if a.shape!=b.shape:
        raise ValueError("同帧对照需要一致的画幅")
    delta=cv2.absdiff(a,b)
    return {"mae8":round(float(delta.mean()),4),"peak8":int(delta.max()),
            "changedPct":round(100*float(delta.any(axis=2).mean()),4)}


def _preview(project,root,t,scale=1.,paths=None):
    import cv2
    import numpy as np
    from motionforge.renderer.skia_engine import Renderer
    with Renderer(project,root,preview=True,proxy_paths=paths) as preview:
        w,h=preview.size(scale)
        rgba=preview.rgba(t,scale=scale)
        return cv2.cvtColor(np.frombuffer(rgba,np.uint8).reshape(h,w,4),cv2.COLOR_RGBA2BGR)


def _proxies(root,project,frames):
    from motionforge.core.media_video import proxy_target
    from motionforge.core.render_plan import timeline_assets
    from motionforge.schema.project import resolve_asset
    paths={}
    for frame in frames:
        for key,asset in timeline_assets(project,(frame,frame+1),include_audio=False).items():
            if asset.type!="video" or key in paths:
                continue
            src=resolve_asset(root,asset.src)
            path=src if asset.sourceKey else proxy_target(src,root/".cache/proxy")
            if path.resolve()==path and path.is_file() and path.stat().st_size:
                paths[key]=path
    return paths


def report(spec,key,project,stamp,options):
    """Measure differences at each stage. They do not prove a creative or encoding error."""
    if not isinstance(options,dict) or options.keys()-{"frames","scale","proxies","delivery"}:
        raise ValueError("compare 需要 frames，可选 scale、proxies、delivery")
    frames=options.get("frames")
    fps=project.meta.fps
    canvas=project.meta.renderCanvas
    w,h=canvas.width,canvas.height
    total=frame_count(project.meta.duration,fps)
    if (not isinstance(frames,list) or not 1<=len(frames)<=4
            or any(type(f) is not int or f<0 or f>=total for f in frames)
            or type(options.get("proxies",False)) is not bool):
        raise ValueError("请指定项目内 1–4 个整数帧，proxies 需布尔值")
    frames=sorted(set(frames))
    scale=options.get("scale",1.)
    if type(scale) not in (int,float) or not .05<=scale<=1:
        raise ValueError("对照缩放比需要 0.05–1")
    if any(f.kind=="neural" and f.enabled and f.amount for f in project.adjustments):
        raise ValueError("外部增强不能在只读对照中重建")
    if w*h*len(frames)>33554432:
        raise ValueError("请减少对照帧数，原画幅总像素预算为 32 Mi")
    import av
    import cv2
    import numpy as np
    from motionforge.core.media_video import VideoClip
    from motionforge.renderer.skia_engine import Renderer
    from motionforge.export.resources import available_bytes
    room=available_bytes()
    if room is not None and room<w*h*48:
        raise ValueError("本机可用内存不足以在原画幅对照")
    root=spec.parent
    paths=_proxies(root,project,frames) if options.get("proxies") else {}
    rows=[]
    with ExitStack() as stack:
        movie=None
        if "delivery" in options:
            source,start=_delivery(spec,key,project,stamp,options["delivery"],frames)
            version=file_version(source.stat())
            movie=VideoClip(source)
            stack.callback(movie.close)
            codec=movie.stream.codec_context
            if (codec.width,codec.height)!=(w,h) or codec.colorspace!=1 or codec.pix_fmt!="yuv420p":
                raise ValueError("交付需要同画幅 BT.709 4:2:0")
        renderer=stack.enter_context(Renderer(project,root,streaming=True))
        pixels=bytearray(w*h*4)
        for frame in frames:
            t=frame/fps
            renderer.write_bgra(t,pixels)
            master=cv2.cvtColor(np.frombuffer(pixels,np.uint8).reshape(h,w,4),cv2.COLOR_BGRA2BGR)
            native=_preview(project,root,t)
            row=dict(frame=frame,previewVsEncoderInput=_metric(native,master))
            if scale<1:
                reduced=_preview(project,root,t,scale)
                reference=cv2.resize(native,reduced.shape[1::-1],interpolation=cv2.INTER_AREA)
                row["scaleVsArea"]=_metric(reduced,reference)
            if paths:
                row["proxyVsOriginal"]=_metric(_preview(project,root,t,paths=paths),native)
            if movie:
                at=(frame-start)/fps
                decoded=movie.picture(at)
                if decoded.pts is None or abs(movie.time(decoded)-at)>.25/fps:
                    raise ValueError("交付时间采样与工程不一致")
                output=decoded.to_ndarray(format="bgr24",src_colorspace="ITU709")
                # An independent 4:2:0 round trip isolates an approximation of sampling
                # and matrix losses. It cannot isolate codec loss from a changed input.
                yuv=av.VideoFrame.from_ndarray(master,format="bgr24").reformat(
                    format="yuv420p",dst_colorspace="ITU709")
                ref=yuv.to_ndarray(format="bgr24",src_colorspace="ITU709")
                row["bt709RoundTrip"]=_metric(ref,master)
                row["deliveryVsRoundTrip"]=_metric(output,ref)
                row["deliveryVsCurrent"]=_metric(output,master)
            rows.append(row)
        if movie and version!=file_version(source.stat()):
            raise ValueError("对照中交付已变化")
    result=dict(projectId=key,fingerprint=stamp,advisory=True,fps=fps,canvas=[w,h],
                comparison=rows,renderer="Skia",scale=scale,externalSubmissions=0)
    if options.get("proxies"):
        result["availableProxies"]=len(paths)
    if "delivery" in options:
        result["limits"]="Verified output and picture settings. Source bytes may have changed. Round trip is an estimate."
    return result
