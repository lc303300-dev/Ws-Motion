"""One optional D3D12 preview worker per Studio process. No export changes."""
import contextlib
import mmap
import struct
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import av
import cv2
import numpy as np
import skia
from PIL import Image

from motionforge.core import cut_color
from motionforge.core.animation import source_time
from motionforge.core.media_video import VideoClip
from motionforge.export import dlss5

_lock = threading.Lock()
_worker = None
_generation = 0
_edge = None


def select_size(edge):
    # A late packet from a disconnected tab must not keep reloading the previous size.
    global _generation, _edge
    with _lock:
        if edge != _edge:
            _edge = edge
            _generation += 1
        return _generation


class Worker:
    def __init__(self, w, h):
        runtime = dlss5._runtime()
        self.shape = h,w,4
        self.last = None
        self.flow = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_ULTRAFAST)
        with contextlib.ExitStack() as stack:
            cache = dlss5.ROOT / "tasks" / "_cache"
            cache.mkdir(exist_ok=True)
            folder = stack.enter_context(tempfile.TemporaryDirectory(dir=cache, ignore_cleanup_errors=True))
            name = "Local\\motionforge-" + uuid4().hex
            shared = stack.enter_context(mmap.mmap(-1, w*h*12, tagname=name))
            options = dlss5._worker_args(runtime, folder, w, h, 2**30)
            options["args"][0] = str(dlss5.INSTALL / "preview.exe")
            options["args"].extend(["--preview-v1",name])
            self.proc = subprocess.Popen(**options,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL)
            stack.callback(self.stop)
            self.color = np.ndarray(self.shape, np.uint8, buffer=shared)
            self.motion = np.ndarray((h,w,2), np.float32, buffer=shared, offset=h*w*4)
            self.resources = stack.pop_all()

    def stop(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()
        self.proc.stdin.close()
        self.proc.stdout.close()

    def apply(self, pixels, fx, sequence, index):
        s = fx.settings
        h,w,_ = pixels.shape
        reset = self.last != (sequence,index-1)
        self.last = None
        divisor = {"High":4,"Medium":6,"Low":8}[s.flow]
        size = max(24,w//divisor),max(24,h//divisor)
        gray = cv2.cvtColor(cv2.resize(pixels,size),cv2.COLOR_RGBA2GRAY)
        if reset:
            self.motion.fill(0)
        else:
            vectors = self.flow.calc(gray,self.gray,None)
            vectors *= np.array([w/size[0],h/size[1]],np.float32)
            cv2.resize(vectors,(w,h),dst=self.motion)
        self.gray = gray
        self.color[:] = pixels
        self.proc.stdin.write(struct.pack("<IIIfff",reset,int(s.profile=="b"),s.style,s.strength,s.tone,s.structure))
        self.proc.stdin.flush()
        if self.proc.stdout.read(1) != b"\x01":
            raise RuntimeError("DLSS 预览组件已退出")
        self.last = sequence,index
        weight = fx.amount * (1-s.original)
        image = self.color.copy() if weight == 1 else cv2.addWeighted(self.color,weight,pixels,1-weight,0)
        image[:,:,3] = 255
        return image


def close():
    global _worker
    with _lock:
        if _worker:
            _worker.resources.close()
            _worker = None


def available():
    return (dlss5.INSTALL/"preview.exe").is_file()


def render(pixels, fx, sequence, index, generation=None):
    global _worker
    with _lock:
        if generation is not None and generation != _generation:
            return None
        if _worker and (_worker.shape != pixels.shape or _worker.proc.poll() is not None):
            _worker.resources.close()
            _worker = None
        if _worker is None:
            _worker = Worker(pixels.shape[1],pixels.shape[0])
        timeout = threading.Timer(15, _worker.proc.kill)
        timeout.daemon = True
        timeout.start()
        try:
            return _worker.apply(pixels,fx,sequence,index)
        finally:
            timeout.cancel()


def source(project, root, layer, edge):
    asset = project.assets[layer.assetId]
    if asset.neural:
        raise ValueError("不能重复增强")
    clip = VideoClip(cut_color.original(root,asset),max_edge=edge,interactive=True)
    if not clip.opaque or clip.stream.codec_context.color_trc in (16,18):
        clip.close()
        raise ValueError("AI 预览仅支持不透明 SDR 视频")
    return clip


def prepare(clip, layer, t, cube):
    raw = clip.at(source_time(layer,t,clip.duration,clip.rate))
    pixels = raw.toarray(colorType=skia.kRGBA_8888_ColorType)
    if cube:
        pixels = np.asarray(Image.fromarray(pixels).filter(cube[1]))
    return raw,pixels


def plate(pixels):
    return av.VideoFrame.from_ndarray(pixels,format="rgba").reformat(format="yuv420p10le",dst_colorspace="ITU709")


def sequence_key(project, root, layer, fx, edge):
    # A contiguous run may span several HTTP batches. Reset history on a new
    # source, cut, recipe, resolution or non-adjacent frame, not on pagination.
    asset = project.assets[layer.assetId]
    return (root, project.meta.fps, edge, asset.model_dump_json(),
            layer.model_dump_json(), fx.model_dump_json())


def single(project, root, layer, frame, fx, edge, cube):
    select_size(edge)
    with contextlib.closing(source(project,root,layer,edge)) as clip:
        raw,pixels = prepare(clip, layer, frame/project.meta.fps, cube)
        out = render(pixels,fx,(sequence_key(project,root,layer,fx,edge),id(cube)),frame)
        return raw.toarray(colorType=skia.kRGBA_8888_ColorType)[:,:,:3],plate(pixels),plate(out)


def compose(renderer, layer, index, image, scale):
    """The sole framing path for comparison plates, stills and streaming playback."""
    bgra = cv2.cvtColor(image,cv2.COLOR_RGBA2BGRA if image.shape[2]==4 else cv2.COLOR_RGB2BGRA)
    alpha = skia.kUnpremul_AlphaType if layer.type == "image" else skia.kOpaque_AlphaType
    renderer.monitor_stills = {layer.id:skia.Image.fromarray(bgra,colorType=skia.kBGRA_8888_ColorType,
                                                          alphaType=alpha)}
    surface,_ = renderer.render(index/renderer.project.meta.fps,scale=scale)
    return surface.makeImageSnapshot().toarray(colorType=skia.kBGRA_8888_ColorType,
                                              alphaType=skia.kOpaque_AlphaType)


def packet(renderer, layer, index, image, scale):
    pixels = compose(renderer,layer,index,image,scale)
    ok,jpg = cv2.imencode(".jpg",pixels,[cv2.IMWRITE_JPEG_QUALITY,91])
    if not ok:
        raise ValueError("预览压缩失败")
    data = jpg.tobytes()
    return struct.pack("<II",index,len(data)) + data


def stream(project,root,first,count,edge,current):
    """One frame per stage, with bounded lookahead and no writes to the project."""
    from motionforge.renderer.skia_engine import Renderer
    from motionforge.export.cut_fx import ranges
    canvas = project.meta.renderCanvas
    scale = min(1,edge/max(canvas.width,canvas.height))
    spans = sorted(ranges(project,first,first+count),key=lambda s:s[2])
    if spans and spans[0][0].type == "image":
        from motionforge.export.cut_fx import prepared
        def check():
            if not current():
                raise InterruptedError("stale preview")
        try:
            with prepared(project, root, frame=first, count=count, preview_edge=edge, cancel=check) as plates:
                with Renderer(project,root,preview=True) as renderer:
                    renderer.enhanced = plates
                    for index in range(first,first+count):
                        if not current():
                            return
                        if not any(a <= index < b for _,_,a,b in spans):
                            continue
                        surface,_ = renderer.render(index/project.meta.fps,scale=scale)
                        data = bytes(surface.makeImageSnapshot().encodeToData(skia.kJPEG, 94))
                        yield struct.pack("<II", index, len(data)) + data
        except InterruptedError:
            return
        return
    if any(a[3]>b[2] for a,b in zip(spans,spans[1:])):
        return
    generation = select_size(edge)
    with Renderer(project,root,preview=True) as renderer, ThreadPoolExecutor(2) as pool:
        previous = None
        for layer,fx,start,end in spans:
            if not current():
                return
            if fx.settings.passes!=1 or layer.finishMix is not None:
                continue
            with contextlib.closing(source(project,root,layer,edge)) as clip:
                def read(i):
                    t = i/project.meta.fps
                    cube = cut_color.recipe(project,root,layer,t)
                    return prepare(clip,layer,t,cube)[1],id(cube)
                pending = pool.submit(read,start)
                sequence = sequence_key(project,root,layer,fx,edge)
                try:
                    for index in range(start,end):
                        pixels,cube = pending.result()
                        if not current():
                            return
                        if index+1<end:
                            pending = pool.submit(read,index+1)
                        image = render(pixels,fx,(sequence,cube),index,generation)
                        if image is None:
                            return
                        if previous is not None:
                            yield previous.result()
                        previous = pool.submit(packet,renderer,layer,index,image,scale)
                finally:
                    if not pending.cancel():
                        pending.result()
        if previous is not None and current():
            yield previous.result()

