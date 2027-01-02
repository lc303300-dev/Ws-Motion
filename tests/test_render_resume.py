"""Small local BGRA runs exercise lossless recovery without any real project."""
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import av
from motionforge.schema import Project
from motionforge.export.checkpoints import session, plan
from motionforge.export.ffmpeg_pipe import render_project, _produce_frames, resource_plan
from motionforge.io import writer_lock


def scene():
    size = dict(width=64,height=36)
    keys = [{"t":0,"v":3},{"t":4,"v":56}]
    layer = dict(id="box",type="solid",width=8,height=14,fill="#DDF53D",transform=dict(x=dict(k=keys),y=6))
    return Project.model_validate(dict(schemaVersion="1.0",meta=dict(designCanvas=size,renderCanvas=size,duration=4,fps=10),
                                       compositions=dict(main=dict(**size,duration=4,layers=[layer]))))


def pixels(i):
    return bytes([i])*64*36*4


def decoded(path):
    with av.open(str(path)) as container:
        return [(frame.pts,sha256(frame.to_ndarray(format="rgb24").tobytes()).digest())
                for frame in container.decode(video=0)]


class Stop(Exception):
    pass


class Runs(TestCase):
    def setUp(self):
        base = Path(__file__).resolve().parents[1]/"outputs"
        base.mkdir(exist_ok=True)
        self.root=Path(self.enterContext(TemporaryDirectory(dir=base))).resolve()
        self.folder=self.root/".cache"/"render-resume"
        self.project=scene()
        self.calls=[]

    def start(self,limit=2,span=(2,35)):
        return session(self.project,self.root,10,span,("test",),limit)

    def produce(self,pipe,first,count,notify):
        self.calls.append((first,count))
        for j in range(count):
            i=first+j
            pipe.write(pixels(i))
            if notify:
                notify(j+1,count)

    def interrupted(self):
        def stop(n,total):
            if n==26:
                raise Stop
        with self.assertRaises(Stop), self.start() as (runs,stats):
            runs.run(BytesIO(),self.produce,stop)
        self.assertFalse(list(self.folder.glob("*.partial")))
        self.assertEqual(len(list(self.folder.glob("*.mfr"))),2)
        self.calls.clear()

    def test_holes_and_bounded_packet_length(self):
        self.interrupted()
        bad=next(self.folder.glob("*-2-12.mfr"))
        data=bytearray(bad.read_bytes())
        data[60:64]=b"\xff"*4
        bad.write_bytes(data)
        other=self.folder/"notes.txt"
        other.write_text("keep",encoding="utf8")
        progress=[]
        out=BytesIO()
        with self.start() as (runs,stats):
            runs.run(out,self.produce,lambda n,t:progress.append((n,t)))
        self.assertEqual(self.calls,[(2,10),(22,13)])
        self.assertEqual(stats,dict(reusedFrames=10,writtenFrames=23,invalidChunks=1))
        self.assertEqual(out.getvalue(),b"".join(pixels(i) for i in range(2,35)))
        self.assertEqual(progress,[(i,33) for i in range(1,34)])
        self.assertFalse(list(self.folder.glob("*.mfr")))
        self.assertTrue(other.is_file())

    def test_source_same_name_and_mtime_and_edit(self):
        asset=self.root/"still.png"
        asset.write_bytes(b"AB")
        doc=self.project.model_dump(by_alias=True)
        doc["assets"]=dict(still=dict(type="image",src="still.png"))
        doc["compositions"]["main"]["layers"]=[dict(id="still",type="image",assetId="still")]
        self.project=Project.model_validate(doc)
        self.interrupted()
        stat=asset.stat()
        asset.write_bytes(b"CD")
        os.utime(asset,ns=(stat.st_atime_ns,stat.st_mtime_ns))
        with self.start() as (runs,stats):
            runs.run(BytesIO(),self.produce)
        self.assertEqual(stats["reusedFrames"],0)
        self.assertEqual(self.calls,[(2,33)])
        with self.assertRaisesRegex(ValueError,"素材"), self.start() as (runs,stats):
            runs.run(BytesIO(),self.produce)
            asset.write_bytes(b"EFG")
        self.assertFalse(runs.path(2,12).exists())

    def test_disk_budget_disabled_single_block_and_busy(self):
        for value in [-1,False,1.5,65537]:
            with self.assertRaises(ValueError):
                plan(self.project,(0,3),value)
        with self.start(0) as (runs,stats):
            self.assertIsNone(runs)
        self.assertFalse(self.folder.exists())
        with self.start(span=(0,10)) as (runs,stats):
            self.assertEqual(stats["paused"],"singleBlock")
        with writer_lock(self.folder/"writer"),self.start() as (runs,stats):
            self.assertIsNone(runs)
            self.assertEqual(stats["paused"],"storageOrBusy")
        old=self.folder/("a"*32+"-0-1.mfr")
        old.write_bytes(bytes(1<<20))
        out=BytesIO()
        with self.start(1) as (runs,stats):
            runs.run(out,self.produce)
        self.assertEqual(stats["paused"],"budget")
        self.assertEqual(stats["writtenFrames"],0)
        self.assertEqual(len(out.getvalue()),33*len(pixels(0)))
        self.assertTrue(old.exists())

    def test_native_range_matches_uninterrupted(self):
        baseline=self.root/"base.mp4"
        resumed=self.root/"resume.mp4"
        opts=dict(threads=1,use_nvenc=False,worker_limit=1,frame_range=(4,39),bitrate_mbps=1)
        with patch("motionforge.export.checkpoints.signature",side_effect=AssertionError):
            result=render_project(self.project,self.root,baseline,**opts)
        self.assertNotIn("resume",result)
        self.assertFalse(self.folder.exists())
        def stop(i,total):
            if i>=13:
                raise Stop
        with self.assertRaises(Stop):
            render_project(self.project,self.root,resumed,**opts,progress=stop,resume_mib=1)
        self.assertFalse(resumed.exists())
        self.assertEqual(len(list(self.folder.glob("*.mfr"))),1)
        result=render_project(self.project,self.root,resumed,**opts,resume_mib=1)
        self.assertEqual(result["resume"]["reusedFrames"],10)
        self.assertFalse(list(self.folder.glob("*.mfr")))
        actual=decoded(resumed)
        self.assertEqual(actual,decoded(baseline))
        self.assertEqual(len(actual),35)
        self.assertGreater(len(set(i[1] for i in actual)),20)

    def test_measure_real_prefix_once_then_reduce_on_pressure(self):
        doc=self.project.model_dump(by_alias=True)
        doc["meta"]["duration"]=52
        doc["compositions"]["main"]["duration"]=52
        p=Project.model_validate(doc)
        from motionforge.export.resources import MIB
        expected=BytesIO()
        plain=resource_plan(p,480,False,1)
        with patch("motionforge.export.resources.resident_bytes",side_effect=AssertionError):
            _produce_frames(p,self.root,expected,5,480,plain,False,None,None,{})
        with patch("motionforge.export.ffmpeg_pipe.os.cpu_count",return_value=24), \
             patch("motionforge.export.ffmpeg_pipe.per_frame_filters",return_value=True), \
             patch("motionforge.export.resources.os.path.isdir",return_value=False), \
             patch("motionforge.export.resources.cpu_limit",return_value=24), \
             patch("motionforge.export.resources.available_bytes",return_value=2048*MIB), \
             patch("motionforge.export.resources.resident_bytes",side_effect=[10*MIB,600*MIB,700*MIB,680*MIB]):
            self.assertEqual(resource_plan(p,24,False)["measureFrames"],0)
            resources=resource_plan(p,480,False)
            self.assertGreater(resources["workers"],1)
            actual=BytesIO()
            seen=[]
            _produce_frames(p,self.root,actual,5,480,resources,False,None,lambda n,t:seen.append((n,t)),{})
        self.assertEqual(resources["measuredFrames"],3)
        self.assertEqual(resources["sampleRssGrowthBytes"],690*MIB)
        self.assertEqual(resources["peakWorkersUsed"],1)
        self.assertTrue(resources["reduced"])
        self.assertEqual(seen,[(n,480) for n in range(1,481)])
        self.assertEqual(actual.getvalue(),expected.getvalue())

    def test_cross_module_resume_through_transition_with_live_audio(self):
        import wave
        import numpy as np
        from motionforge.export.verify import verify
        from motionforge.studio.cut_edits import compile_edits
        from motionforge.studio.frame_comparison import report
        from motionforge.studio.review import fingerprint
        # Two shots from one timed color ramp plus independent non-musical signals.
        with av.open(str(self.root/"take.mkv"),"w") as media:
            stream=media.add_stream("ffv1",rate=10)
            stream.width,stream.height,stream.pix_fmt=160,90,"bgra"
            pixels=np.empty((90,160,4),np.uint8)
            for i in range(60):
                pixels[:]=(230-3*i,45,i*4,255)
                for packet in stream.encode(av.VideoFrame.from_ndarray(pixels,format="bgra")):
                    media.mux(packet)
            for packet in stream.encode():
                media.mux(packet)
        rate=48000
        t=np.arange(4*rate)/rate
        for name,samples in [("bed",np.sin(2*np.pi*520*t)*3000),
                             ("voice",np.sin(2*np.pi*940*t)*8500*((t>.55)&(t<1.55)))]:
            with wave.open(str(self.root/(name+".wav")),"wb") as wav:
                wav.setparams((1,2,rate,0,"NONE","none"))
                wav.writeframes(samples.astype("<i2").tobytes())
        canvas=dict(width=160,height=90)
        front=dict(id="A",type="video",assetId="v",out=2)
        back=dict(id="B",type="video",assetId="v",mediaStart=3,out=4,**{"in":2})
        overlay=scene().compositions["main"].layers[0].model_dump(by_alias=True,exclude_none=True)
        doc=dict(schemaVersion="1.0",meta=dict(designCanvas=canvas,renderCanvas=canvas,duration=4,fps=10),
                 fonts=dict(face=dict(family="Arial")),
                 assets=dict(v=dict(type="video",src="take.mkv",duration=6,fps=10),
                             voice=dict(type="audio",src="voice.wav",duration=4),
                             bed=dict(type="audio",src="bed.wav",duration=4)),
                 compositions=dict(main=dict(**canvas,duration=4,layers=[front,back,overlay])),
                 audio=dict(tracks=[dict(id="bed",group="BGM",assetId="bed",dur=4),
                                    dict(id="voice",group="SFX",assetId="voice",dur=2)]))
        edits=[dict(op="transition",target="layer:A",to="layer:B",frames=5),
               dict(op="shutter",target="layer:box",samples=4,angle=180),
               dict(op="syncAudio",target="audio:voice",layer="layer:A"),
               dict(op="cueSource",source="spoken",asset="v",version="test",checkMedia=True,
                    entries=[dict(id="say",text="Look",start=.5,end=1.65,status="checked")]),
               dict(op="cueBind",target="layer:A",source="spoken",style=dict(fontSize=12,x=80,y=66)),
               dict(op="duckAudio",target="audio:bed",voices=["audio:voice"],
                    depthDb=8,bandHz=[350,1800],attack=.08,release=.15,hold=.1)]
        trial,*_=compile_edits(doc,edits,root=self.root)
        p=Project.model_validate(trial)
        self.assertEqual(len(p.compositions["main"].layers),4)
        self.assertTrue(p.audio.tracks[0].bandDuck)
        observed=report(self.root/"spec.json","test",p,fingerprint(trial),dict(frames=[10,19,20,21]))
        for row in observed["comparison"]:
            self.assertEqual(row["previewVsEncoderInput"]["peak8"],0)
        options=dict(bitrate_mbps=1,threads=1,worker_limit=1,use_nvenc=False)
        baseline=self.root/"base.mp4"
        after=self.root/"after.mp4"
        render_project(p,self.root,baseline,**options)
        def stop(i,total):
            if i==23:
                raise Stop
        with self.assertRaises(Stop):
            render_project(p,self.root,after,resume_mib=4,progress=stop,**options)
        result=render_project(p,self.root,after,resume_mib=4,**options)
        self.assertEqual(result["resume"]["reusedFrames"],20)
        self.assertEqual(decoded(baseline),decoded(after))
        def sound(file):
            with av.open(str(file)) as media:
                return [(frame.pts,sha256(frame.to_ndarray().tobytes()).digest()) for frame in media.decode(audio=0)]
        original=sound(baseline)
        self.assertTrue(original)
        self.assertEqual(original,sound(after))
        check=verify(after,p)
        self.assertTrue(check["playable"],check["issues"])
        self.assertEqual(check["audio"]["delivery"]["status"],"measured")
