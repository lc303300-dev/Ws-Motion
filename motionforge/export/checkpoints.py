"""Opt-in, local lossless frame runs. Always encode the movie on one clock.

Each closed file contains an input identity, frame extents, one independent
compressed record per BGRA frame and a digest. No video codec or audio history
is persisted. A cancelled partial run can never be an input to the next render.
"""
from contextlib import contextmanager, ExitStack, suppress
from dataclasses import dataclass
from hashlib import sha256
from importlib.metadata import version, PackageNotFoundError
import os
from pathlib import Path
import platform
import re
import shutil
from struct import Struct
import sys
import time
from uuid import uuid4
import zlib

from motionforge.io import file_version, regular_file, writer_lock

_MIB = 1 << 20
_RE = re.compile(r"[0-9a-f]{32}-\d+-\d+\.mfr|[0-9a-f]{32}\.partial")
_HEADER = Struct("<4s32sQQQ")
_SIZE = Struct("<I")


def engine_stamp():
    """Cover the render implementation and binary stack, not the installation paths."""
    h = sha256()
    package = Path(__file__).resolve().parents[1]
    for name in ("core","renderer","schema","grading"):
        for path in sorted((package/name).rglob("*.py")):
            h.update(path.relative_to(package).as_posix().encode("utf8"))
            h.update(sha256(path.read_bytes()).digest())
    for name in ("ffmpeg_pipe.py","checkpoints.py","cut_fx.py"):
        h.update(sha256(Path(__file__).with_name(name).read_bytes()).digest())
    h.update(repr((platform.system(),platform.machine(),sys.version)).encode("utf8"))
    for name in ("skia-python","av","numpy","pillow","fonttools","uharfbuzz","opencv-python-headless"):
        try:
            h.update((name+"@"+version(name)).encode("utf8"))
        except PackageNotFoundError:
            h.update((name+"@unknown").encode("utf8"))
    return h.digest()


def signature(project,root,bitrate,span,config,cancel):
    from motionforge.studio.movie_cache import movie_key
    key = movie_key(project,root,bitrate,cancel,span)
    if not key:
        return None
    picture = key.picture
    def ordered(data):
        return sorted(data.items(), key=lambda kv: repr(kv[0]))
    data = (engine_stamp(),picture.spec,bitrate,span,config,ordered(picture.faces),
            ordered(picture.media),ordered(picture.looks),ordered(picture.files),
            key.audio[0],ordered(key.audio[1]))
    files = {**picture.files,**key.audio[1]}
    return sha256(repr(data).encode("utf8")).digest(), {f:file_version(f.stat()) for f in files}


@dataclass
class _Writer:
    session: object
    pipe: object
    frame: int
    file: object = None
    pending: object = None

    def discard(self):
        if self.file:
            with suppress(OSError):
                self.file.close()
            self.file = None
        if self.pending:
            with suppress(OSError):
                self.pending.unlink(missing_ok=True)
            self.pending = None

    def write(self, pixels):
        s = self.session
        if len(pixels) != s.stride:
            raise ValueError("Unexpected checkpoint frame size")
        n = self.pipe.write(pixels)
        if s.paused:
            return n
        try:
            if self.file is None:
                if s.space <= _HEADER.size + 36:
                    s.paused = "budget"
                    return n
                self.first = self.frame
                self.stop = min(s.end,self.first+s.block)
                self.pending = s.folder/(uuid4().hex+".partial")
                self.file = self.pending.open("xb")
                self.hash = sha256()
                self._append(s.header(self.first,self.stop))
            data = zlib.compress(pixels,1)
            if self.file.tell()+len(data)+36 > s.space:
                self.discard()
                s.paused = "budget"
                return n
            self._append(_SIZE.pack(len(data)))
            self._append(data)
            self.frame += 1
            if self.frame == self.stop:
                self.file.write(self.hash.digest())
                self.file.flush()
                size=self.file.tell()
                self.file.close()
                self.file=None
                s.check_files()
                self.pending.replace(s.path(self.first,self.stop))
                self.pending=None
                s.space -= size
                s.saved += self.stop-self.first
        except OSError:
            s.paused = "storage"
            self.discard()
        return n

    def _append(self, data):
        self.hash.update(data)
        self.file.write(data)


class FrameRuns:
    def __init__(self, folder, identity, span, stride, block, space, cancel):
        self.folder = folder
        self.digest,self.inputs = identity
        self.first,self.end = span
        self.stride,self.block = stride,block
        self.space,self.cancel = space,cancel
        self.prefix = self.digest.hex()[:32]
        self.replayed = self.saved = self.invalid = 0
        self.paused = None

    def header(self,a,b):
        return _HEADER.pack(b"MFR1",self.digest,a,b,self.stride)

    def path(self,a,b):
        return self.folder/f"{self.prefix}-{a}-{b}.mfr"

    def check_files(self):
        if any(file_version(p.stat()) != before for p,before in self.inputs.items()):
            raise ValueError("素材在渲染中变化，无法继续使用已保存画面")

    def valid(self, a,b):
        path = self.path(a,b)
        try:
            stat = path.lstat()
            if not regular_file(stat) or path.resolve()!=path:
                return False
            with path.open("rb") as f:
                header = f.read(_HEADER.size)
                if header != self.header(a,b):
                    return False
                h = sha256(header)
                for _ in range(a,b):
                    self.cancel()
                    size=f.read(_SIZE.size)
                    if len(size)!=_SIZE.size or not 0 < (n:=_SIZE.unpack(size)[0]) <= self.stride*2+64:
                        return False
                    h.update(size)
                    packet=f.read(n)
                    if len(packet)!=n:
                        return False
                    h.update(packet)
                return f.read(33)==h.digest()
        except OSError:
            return False

    def _play(self, pipe, a,b,progress):
        with self.path(a,b).open("rb") as f:
            header=f.read(_HEADER.size)
            if header != self.header(a,b):
                raise ValueError("续渲片段已变化")
            h=sha256(header)
            for i in range(a,b):
                self.cancel()
                size = f.read(_SIZE.size)
                if len(size)!=_SIZE.size or not 0 < (n:=_SIZE.unpack(size)[0])<=self.stride*2+64:
                    raise ValueError("无效的续渲帧长度")
                packet = f.read(n)
                h.update(size)
                h.update(packet)
                stream = zlib.decompressobj()
                frame = stream.decompress(packet,self.stride+1)
                if not stream.eof or stream.unused_data or len(frame)!=self.stride:
                    raise ValueError("续渲帧不完整")
                pipe.write(frame)
                self.replayed+=1
                if progress:
                    progress(i+1-self.first,self.end-self.first)
            if f.read(33)!=h.digest():
                raise ValueError("续渲片段在读取中变化")

    def run(self, pipe, produce, progress=None):
        """One producer invocation per contiguous hole. No process restart per checkpoint."""
        self.check_files()
        missing = None
        def fresh(a,b):
            writer = _Writer(self,pipe,a)
            def update(i,n):
                progress(a-self.first+i,self.end-self.first)
            try:
                produce(writer,a,b-a,update if progress else None)
            finally:
                writer.discard()
        for a in range(self.first,self.end,self.block):
            b = min(self.end,a+self.block)
            file = self.path(a,b)
            if not self.valid(a,b):
                if file.exists():
                    if file.resolve()!=file or not regular_file(file.lstat()):
                        raise ValueError("续渲文件不是本机普通文件")
                    self.invalid+=1
                    self.space+=file.stat().st_size
                    file.unlink()
                if missing is None:
                    missing=a
                continue
            if missing is not None:
                fresh(missing,a)
                missing=None
            self._play(pipe,a,b,progress)
        if missing is not None:
            fresh(missing,self.end)
        self.check_files()

    def clear(self):
        for a in range(self.first,self.end,self.block):
            path = self.path(a,min(self.end,a+self.block))
            try:
                if path.resolve()==path and regular_file(path.lstat()):
                    path.unlink()
            except OSError:
                pass

    def stats(self):
        return dict(reusedFrames=self.replayed,writtenFrames=self.saved,invalidChunks=self.invalid,
                    **({"paused":self.paused} if self.paused else {}))


def plan(project,span,mib):
    """A worst-case raw size, never a promise about future disk availability."""
    if type(mib) is not int or not 0<=mib<=65536:
        raise ValueError("resumeMiB 需要 0–65536 的整数")
    canvas = project.meta.renderCanvas
    stride = canvas.width*canvas.height*4
    block = max(1,min(round(project.meta.fps),128*_MIB//stride))
    result = dict(limitMiB=mib, blockFrames=block, rawMiB=round(stride*(span[1]-span[0])/_MIB,2))
    if not mib:
        result["paused"]="off"
    elif any(f.enabled and f.kind=="neural" and f.amount for f in project.adjustments):
        result["paused"]="externalEffect"
    elif span[1]-span[0]<=block:
        result["paused"]="singleBlock"
    return result


@contextmanager
def session(project,root,bitrate,span,config,mib,cancel=None):
    """An opt-in failure can disable caching but never lower quality or replay an edit."""
    settings=plan(project,span,mib)
    status = {}
    if "paused" in settings:
        yield None,{"paused":settings["paused"]} if mib else {}
        return
    cancel=cancel or (lambda:None)
    canvas = project.meta.renderCanvas
    stride = canvas.width*canvas.height*4
    block = settings["blockFrames"]
    folder = root.resolve()/".cache"/"render-resume"
    if folder.resolve()!=folder or (folder/"writer.lock").resolve()!=folder/"writer.lock":
        raise ValueError("续渲缓存路径不能为链接")
    with ExitStack() as stack:
        try:
            stack.enter_context(writer_lock(folder/"writer",wait=False))
            capacity=mib*_MIB
            for file in folder.iterdir():
                if not _RE.fullmatch(file.name) or not regular_file(info:=file.lstat()):
                    continue
                if file.suffix==".partial" or info.st_mtime<time.time()-7*86400:
                    file.unlink()
                else:
                    capacity-=info.st_size
            room=shutil.disk_usage(folder).free-512*_MIB
            identity=signature(project,root,bitrate,span,config,cancel)
        except OSError:
            yield None,{"paused":"storageOrBusy"}
            return
        if not identity:
            yield None,{"paused":"unknownInputs"}
            return
        runs=FrameRuns(folder,identity,span,stride,block,min(capacity,room),cancel)
        try:
            yield runs,status
            if signature(project,root,bitrate,span,config,cancel)!=identity:
                runs.clear()
                raise ValueError("素材或渲染环境已变，续渲未交付")
        except BaseException:
            try:
                runs.check_files()
            except (ValueError,OSError):
                runs.clear()
            raise
        else:
            status.update(runs.stats())
            runs.clear()
