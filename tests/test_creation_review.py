"""Isolated, browser-free integration checks of production decisions and native output clocks."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from motionforge.io import atomic_json
from motionforge.schema import Project
from motionforge.studio import agent_context, delivery_plan, event_review, mcp_server
from motionforge.studio.cut_agent import execute
from motionforge.studio.cut_edits import compile_edits
from motionforge.export import ffmpeg_pipe, resources
from motionforge.export.interchange import gain_envelope
from motionforge.export.compatibility import require_editable
from motionforge.export.movie_range import export_canvas, hide_layers
from motionforge.studio.audio_edits import crop_envelopes
from motionforge.schema.project import Track


def animated():
    size = dict(width=160,height=90)
    points = [(0,40),(10,40),(11,-8),(12,40),(59,40)]
    layer = dict(id="bar",type="solid",width=16,height=20,fill="#FFFFFF",
                 transform=dict(x=dict(k=[dict(t=f/30,v=x) for f,x in points]),y=20))
    return dict(schemaVersion="1.0",meta=dict(designCanvas=size,renderCanvas=size,duration=2,fps=30),
                compositions=dict(main=dict(**size,duration=2,layers=[layer])))


class Review(TestCase):
    def setUp(self):
        base = Path(__file__).resolve().parents[1]/"outputs"
        base.mkdir(exist_ok=True)
        self.root = Path(self.enterContext(TemporaryDirectory(dir=base))).resolve()
        self.path = self.root/"sample/project/spec.json"
        self.doc = animated()
        atomic_json(self.path,self.doc)
        self.enterContext(patch("motionforge.__main__.resolve_studio_target",return_value=(self.path,"sample",self.root)))
        self.enterContext(patch("motionforge.studio.cut_agent.Studio",side_effect=AssertionError("offline")))
        self.enterContext(patch.object(agent_context,"tasks_root",return_value=self.root))

    def ask(self, action, **kw):
        return execute("sample",dict(action=action,**kw))

    def test_risk_frames(self):
        with patch("motionforge.studio.motion_check.analyze",side_effect=AssertionError):
            plan = self.ask("riskFrames",target="layer:bar",limit=1)
        self.assertEqual(plan["nextOffset"],1)
        self.assertEqual(plan["scannedFrames"],0)
        page = self.ask("riskFrames",options=dict(scan=True,budget=6))
        self.assertLessEqual(page["scannedFrames"],6)
        self.assertEqual(page["windows"][0]["flags"]["clippedBounds"],[[11,12]])
        self.assertGreater(page["unscannedOnPage"],0)
        self.assertEqual(self.ask("riskFrames",options={"cards":[]})["total"],0)
        with self.assertRaises(ValueError):
            self.ask("riskFrames",fingerprint="stale")
        with self.assertRaises(ValueError):
            self.ask("riskFrames",options={"scan":True,"budget":100000})

    def test_compare_native_and_bound_delivery(self):
        from motionforge.studio import story_trace
        from motionforge.studio.review import fingerprint
        from motionforge.versions import delivery_for
        opts=dict(frames=[12,11,11],scale=.5,proxies=True)
        plan=self.ask("riskFrames",options=dict(compare=opts))
        self.assertEqual(plan["availableProxies"],0)
        self.assertEqual([r["frame"] for r in plan["comparison"]],[11,12])
        self.assertEqual(plan["comparison"][0]["previewVsEncoderInput"]["peak8"],0)
        self.assertIn("scaleVsArea",plan["comparison"][0])
        p=Project.model_validate(self.doc)
        output=delivery_for(self.path)/"test.mp4"
        ffmpeg_pipe.render_project(p,self.path.parent,output,use_nvenc=False,threads=1,worker_limit=1,
                                   bitrate_mbps=1,frame_range=(9,18))
        check=dict(timeline=dict(firstFrame=9,lastFrame=17,start=.3,end=.6,fps=30))
        origin=story_trace.capture(p,"sample",0,fingerprint(self.doc),output,check)
        check["storyOrigin"]=origin
        check["pass"]=True
        atomic_json(output.with_suffix(".verify.json"),check)
        opts.update(delivery="test.mp4")
        rows=self.ask("riskFrames",options=dict(compare=opts))["comparison"]
        self.assertLess(rows[0]["deliveryVsCurrent"]["mae8"],2)
        self.assertIn("bt709RoundTrip",rows[0])
        with self.assertRaises(ValueError):
            self.ask("riskFrames",options=dict(compare=dict(opts,frames=[3])))
        origin["pictureSpec"]="hidden-text"
        atomic_json(output.with_suffix(".verify.json"),check)
        with self.assertRaisesRegex(ValueError,"画面快照"):
            self.ask("riskFrames",options=dict(compare=opts))
        output.write_bytes(bytes(output.stat().st_size))
        with self.assertRaisesRegex(ValueError,"内容核验"):
            self.ask("riskFrames",options=dict(compare=opts))

    def test_compare_limits_and_preflight(self):
        with patch("motionforge.renderer.skia_engine.Renderer",side_effect=AssertionError):
            for opt in [None,{},dict(frames=[True]),dict(frames=[-1]),dict(frames=[1]*5),
                        dict(frames=[0],scale=2),dict(frames=[1],proxies=1)]:
                with self.assertRaises(ValueError):
                    self.ask("riskFrames",options=dict(compare=opt))
        review=self.ask("preflight",options=dict(resolution="720",resumeMiB=200))
        self.assertEqual(review["canvas"],[1280,720])
        self.assertEqual(review["resume"]["limitMiB"],200)
        for opt in [dict(resolution=720),dict(resumeMiB=True),dict(route="preview",resumeMiB=2)]:
            with self.assertRaises(ValueError):
                self.ask("preflight",options=opt)

    def test_dense_animation_windows_do_not_count_the_same_frame_twice(self):
        item=self.doc["compositions"]["main"]["layers"][0]
        item["transform"]["x"]["k"]=[dict(t=f/30,v=f) for f in range(40)]
        atomic_json(self.path,self.doc)
        review=self.ask("riskFrames",target="layer:bar",limit=24)
        frames=[]
        for row in review["windows"]:
            a,b=row["frames"]
            self.assertLessEqual(b-a,12)
            frames.extend(range(a,b))
        self.assertEqual(len(frames),len(set(frames)))
        self.assertTrue(set(range(41))<=set(frames))

    def test_unused_look_in_other_interval_does_not_block_range(self):
        self.doc["assets"]={"end":dict(type="video",src="end.mp4",inputLut="end.cube",duration=.5)}
        self.doc["compositions"]["main"]["layers"].append(dict(
            type="video",assetId="end",id="tail",**{"in":1.5,"out":2}))
        atomic_json(self.path,self.doc)
        self.assertEqual(self.ask("preflight",options=dict(firstFrame=0,lastFrame=29))["state"],"planned")
        self.assertEqual(self.ask("preflight")["state"],"blocked")

    def test_trial_paging_and_removal(self):
        saved = self.path.read_bytes()
        edit = dict(op="move",target="layer:bar",start=.4)
        with self.assertRaises(ValueError):
            self.ask("riskFrames",edits=[edit])
        plan = self.ask("riskFrames",edits=[dict(op="trim",target="layer:bar",start=.4)])
        self.assertTrue(plan["trial"])
        self.assertIn("oldCut",plan["windows"][0]["reasons"])
        self.assertEqual(self.path.read_bytes(),saved)
        since = agent_context.save(self.path,agent_context.snapshot(self.path,self.doc))
        self.assertEqual(self.ask("riskFrames",since=since)["total"],0)
        self.doc["compositions"]["main"]["layers"]=[]
        atomic_json(self.path,self.doc)
        changed=self.ask("riskFrames",since=since)
        self.assertTrue(all(r["target"]=="composite" for r in changed["windows"]))
        self.assertEqual(changed["total"],2)

    def test_plan_short_without_extra_decode(self):
        with patch("motionforge.export.resources.available_bytes",side_effect=AssertionError), \
             patch("motionforge.export.ffmpeg_pipe._nvenc_available",side_effect=AssertionError):
            info=mcp_server._call_tool("wsmotion_cut",dict(project="sample",request=dict(action="preflight")))
        self.assertEqual(info["state"],"planned")
        self.assertEqual(info["resources"]["workers"],1)
        self.assertEqual(info["frames"],[0,60])
        self.assertEqual(self.ask("preflight",options=dict(firstFrame=0,lastFrame=10))["frames"],[0,11])
        self.assertEqual(self.ask("preflight",options=dict(route="preview"),
                                  edits=[dict(op="shutter",target="layer:bar")])["route"],"Skia")
        with patch("motionforge.studio.local_apps.permission",return_value=""):
            response = self.ask("preflight",options=dict(route="premiere"),
                                edits=[dict(op="shutter",target="layer:bar",samples=2)])
        self.assertEqual(response["state"],"blocked")
        self.assertEqual(response["issues"][0]["code"],"unsupported")
        self.assertIn("hostDisabled",[i["code"] for i in response["issues"]])

    def test_hard_constraints_precede_onsets(self):
        self.doc["meta"]["duration"]=4
        main=self.doc["compositions"]["main"]
        main.update(duration=4,layers=[{"type":"video","id":name,"assetId":name,"in":a/30,"out":b/30}
                for name,a,b in (("operator",0,48),("plate",48,96),("outro",96,120))])
        self.doc["assets"]={k:dict(type="video",src=k+".mp4",duration=3) for k in ("operator","plate","outro")}
        self.doc["assets"]["voice"]=dict(type="audio",src="speech.wav")
        self.doc["audio"]=dict(tracks=[dict(id="voice",group="SFX",assetId="voice",dur=3.2)])
        protect=["audio:voice","layer:outro","duration"]
        for min_right,source,expected in [(42,60,52),(45,60,50),(47,60,None),(42,51,50),(42,48,None)]:
            self.doc["assets"]["operator"]["duration"]=source/30
            atomic_json(self.path,self.doc)
            saved=self.path.read_bytes()
            request=dict(target="layer:operator",protect=protect,
                         options=dict(minLeft=50,minRight=min_right,events=[48,52,56]))
            plan=self.ask("cutPlan",**request)
            self.assertEqual(plan.get("selected"),expected)
            self.assertEqual(plan,self.ask("cutPlan",**request))
            if expected:
                self.assertEqual(plan["state"],"trial")
                self.assertEqual(plan["total"],2)
                self.assertAlmostEqual(plan["rightSourceIn"],(expected-48)/30)
                self.assertEqual(plan["onEvent"],expected==52)
            else:
                self.assertEqual(plan["state"],"conflict")
                self.assertNotIn("edits",plan)
            self.assertEqual(self.path.read_bytes(),saved)
        with self.assertRaises(ValueError):
            self.ask("cutPlan",target="layer:operator",options={"events":[True]})

    def test_linked_trial(self):
        layers=self.doc["compositions"]["main"]["layers"]
        layers[0]["out"]=1.
        self.doc["assets"]=dict(voice=dict(type="audio",src="voice.wav"))
        self.doc["audio"]=dict(tracks=[dict(id="voice",assetId="voice",group="SFX",dur=1.)])
        atomic_json(self.path,self.doc)
        request=dict(target=["layer:bar","audio:voice"],options=dict(shiftFrames=10))
        plan=self.ask("cutPlan",**request)
        self.assertEqual([row["after"] for row in plan["items"]],[[10,40],[10,40]])
        blocked=self.ask("cutPlan",protect=["audio:voice"],**request)
        self.assertEqual(blocked["state"],"conflict")
        self.assertNotIn("edits",blocked)

    def test_color_and_missing_input(self):
        src = self.path.parent/"camera.mp4"
        self.doc["assets"]={"v":dict(src=src.name,type="video"),"unrelated":dict(type="video",src="unused.mp4")}
        self.doc["compositions"]["main"]["layers"]=[dict(type="video",id="main",assetId="v")]
        atomic_json(self.path,self.doc)
        missing=self.ask("preflight")
        self.assertEqual(missing["assets"],1)
        self.assertEqual(missing["state"],"blocked")
        src.write_bytes(b"fixture")
        with patch.object(delivery_plan,"source_headers",side_effect=AssertionError):
            self.assertEqual(self.ask("preflight")["state"],"review")
        for trc,state in [(16,"blocked"),(18,"blocked"),(2,"review"),(1,"planned")]:
            codec=SimpleNamespace(color_trc=trc,color_primaries=1,colorspace=1,color_range=1,
                                  format=SimpleNamespace(components=[SimpleNamespace(bits=10)]),pix_fmt="yuv420p10le")
            color=delivery_plan.metadata(codec)
            with patch.object(delivery_plan,"source_headers",return_value=color):
                response=self.ask("preflight",options=dict(media=True))
            self.assertEqual(response["state"],state)
            self.assertEqual(response["issues"][0]["color"]["bits"],10)

    def test_resource_pressure(self):
        with patch("motionforge.export.resources.os.path.isdir",return_value=False):
            small=resources.constrain(3840,2160,6,512*resources.MIB,500*resources.MIB,temporal=True)
            big=resources.constrain(3840,2160,6,512*resources.MIB,32*1024*resources.MIB,temporal=True)
            self.assertEqual(small,(1,0))
            self.assertEqual(big,(6,512*resources.MIB))
        with patch("motionforge.export.resources.available_bytes",return_value=0), \
             patch("motionforge.export.ffmpeg_pipe.os.cpu_count",return_value=24):
            plan=ffmpeg_pipe.resource_plan(Project.model_validate(self.doc),1000)
            self.assertEqual(plan["workers"],1)
            self.assertTrue(plan["reduced"])

    def test_neutral_transfer_controls(self):
        with patch("motionforge.export.color_trial._samples",side_effect=AssertionError):
            self.assertNotIn("colorTrial",self.ask("preflight"))
        trial=self.ask("preflight",options=dict(colorTrial=True))["colorTrial"]
        self.assertFalse(trial["applied"])
        if trial["state"]=="unavailable":
            self.skipTest("The local FFmpeg build lacks zscale or tonemap")
        self.assertEqual(trial["state"],"verified")
        for curve in trial["charts"].values():
            self.assertAlmostEqual(curve["inputWhiteNits"],203,delta=.5)
            self.assertGreater(curve["sdrWhiteSignal"],.8)
            self.assertLess(curve["sdrWhiteSignal"],.99)

    def test_control_failure_is_explicit(self):
        with patch("motionforge.export.color_trial._samples",side_effect=FileNotFoundError):
            self.assertEqual(self.ask("preflight",options=dict(colorTrial=True))["colorTrial"]["state"],"unavailable")
        with patch("motionforge.export.color_trial._samples",return_value=(0.,)*7):
            self.assertEqual(self.ask("preflight",options=dict(colorTrial=True))["colorTrial"]["state"],"review")

    def test_transition_must_remain_intact(self):
        self.doc["assets"]={name:dict(type="image",src=name+".png") for name in ("a","b")}
        self.doc["compositions"]["main"]["layers"]=[
            {"id":"a","type":"image","assetId":"a","out":1},
            {"id":"b","type":"image","assetId":"b","in":1}]
        changed,*_=compile_edits(self.doc,[dict(op="transition",target="layer:a",to="layer:b",frames=7)])
        p=Project.model_validate(changed)
        with self.assertRaises(ValueError):
            export_canvas(p,"native",24)
        with self.assertRaises(ValueError):
            hide_layers(p,{"main":["b"]})
        with self.assertRaises(ValueError):
            require_editable(p,"premiere")
        atomic_json(self.path,changed)
        window=self.ask("riskFrames",options=dict(scan=True))
        self.assertIn("transition",window["windows"][0]["reasons"])
        self.assertEqual(window["windows"][0]["review"],"composite")

    def test_envelope_interchange(self):
        t=Track(id="voice",group="SFX",dur=2,assetId="test",gainEnvelope=[dict(t=0,db=0),dict(t=2,db=-12)])
        points=dict(gain_envelope(t,2,30))
        self.assertAlmostEqual(points[1.],10**(-6/20))
        d=t.model_dump()
        crop_envelopes(d,.25,.5)
        self.assertEqual(d["gainEnvelope"],[dict(t=0,db=-1.5),dict(t=.5,db=-4.5)])
