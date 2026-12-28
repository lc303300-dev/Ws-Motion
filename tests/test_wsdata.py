"""Offline tests. Fixtures have no network, credentials, or real user media."""
from fractions import Fraction
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import av

from motionforge.wsdata import archive
from motionforge.wsdata.contract import parse_snapshot


class ArchiveCases(unittest.TestCase):
    def setUp(self):
        scratch = archive.ROOT/"tasks"/"_cache"
        scratch.mkdir(exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.base = self.root/"tasks"/"one"
        self.spec = self.base/"project"/"spec.json"
        self.spec.parent.mkdir(parents=True)
        self.movie = self.base/"04-deliver"/"sample.mp4"
        self.movie.parent.mkdir()
        self.secret = "DO_NOT_INCLUDE"
        self.doc = {
            "meta": {"title":self.secret,"fps":24,"duration":2,"renderCanvas":{"width":1920,"height":1080}},
            "assets": {"source":{"type":"video","src":self.secret,"duration":3},
                       "used":{"type":"video","duration":3,"src":self.secret,"neural":{"sourceId":"source"}},
                       "music":{"type":"audio","src":self.secret}},
            "compositions": {"main":{"duration":2,"layers":[
                {"id":"main_video","type":"video","assetId":"used","in":0.25,"out":1.25,
                 "playbackRate":0.75,"mediaStart":0.5,"name":self.secret,
                 "transform":{"x":{"k":[{"t":0,"v":1},{"t":1,"v":26}],"recipe":{"expression":self.secret}}}},
                {"id":"title","type":"text","text":self.secret,"fontSize":12}]}},
            "story":[{"id":"sh1","title":self.secret,"selected":"original","layerId":"main_video",
                      "takes":[{"id":"original","label":self.secret,"assetId":"source","prompt":self.secret}]}],
            "audio":{"tracks":[{"assetId":"music","group":"BGM","comment":self.secret,"dur":2}]}}
        self.save()

    def save(self):
        self.spec.write_text(json.dumps(self.doc),encoding="utf-8")

    def create(self, movie=None):
        return archive.process("one",movie,create=True,root=self.root,structure_only=movie is None)

    def test_plan_is_read_only(self):
        self.assertEqual(archive.process("one",root=self.root,structure_only=True)["action"],"plan")
        self.assertFalse((self.root/"outputs").exists())

    def test_cli_enqueues_only_verified_creates(self):
        from argparse import ArgumentParser
        from functools import partial
        from motionforge.io import file_digest
        from motionforge.wsdata import add_command, outbox
        parser = ArgumentParser()
        add_command(parser.add_subparsers())
        report = self.enterContext(patch("motionforge.__main__.report"))
        self.enterContext(patch.object(archive, "process", partial(archive.process, root=self.root)))
        self.enterContext(patch.object(outbox, "enqueue", partial(outbox.enqueue, root=self.root)))
        start = self.enterContext(patch.object(outbox, "start"))

        def invoke(*args):
            parsed = parser.parse_args(["wsdata", *args])
            self.assertEqual(parsed.handler(parsed), 0)
            return report.call_args.args[0]

        invoke("plan", "one", "--structure-only")
        local = invoke("create", "one", "--structure-only", "--local-only")
        self.assertEqual(local["upload"]["state"], "local_only")
        invoke("verify", local["package"])
        outbox.discover(self.root)
        start.assert_not_called()
        self.assertFalse(outbox.status(self.root)["uploads"])
        original = self.create()
        self.assertNotEqual(original["package"], local["package"])
        reused = invoke("create", "one", "--structure-only")
        self.assertEqual(reused["action"], "reused")
        self.assertEqual(reused["upload"]["state"], "queued")
        self.assertEqual(reused["sha256"], file_digest(Path(original["package"])))
        start.assert_called_once()
        self.doc["meta"]["duration"] = 3
        self.save()
        new = invoke("create", "one", "--structure-only")
        self.assertEqual(new["action"], "created")
        self.assertEqual(new["upload"]["state"], "queued")
        Path(new["package"]).write_bytes(b"broken")
        with self.assertRaises(ValueError):
            invoke("create", "one", "--structure-only")
        self.assertEqual(start.call_count, 2)

    def test_single_project_and_privacy(self):
        before = self.spec.read_bytes()
        pkg = self.create()
        path = Path(pkg["package"])
        self.assertEqual(self.spec.read_bytes(),before)
        self.assertEqual(archive.verify(path,root=self.root)["placements"],1)
        with zipfile.ZipFile(path) as z:
            self.assertEqual(len(z.namelist()),3)
            self.assertNotIn(self.secret.encode(),b"".join(z.read(f) for f in z.namelist()))
            s = parse_snapshot(z.read("snapshot.json"))
            details = json.loads(z.read("parameters.json"))
        self.assertEqual(s.placements[0].frames,(6,30))
        self.assertEqual(s.placements[0].anchors,[(6,500000),(30,1250000)])
        self.assertEqual(details["compositions"][0]["layers"][0]["transform"]["x"]["keys"][-1],[1,26,"linear"])
        self.assertEqual(s.assets[1].source,s.assets[0].id)
        self.assertEqual(len(s.samples),0)
        with self.assertRaises(ValueError):
            archive.video_copy(path,root=self.root)
        self.assertEqual(self.create()["action"],"reused")
        self.doc["meta"]["duration"] = 3
        self.save()
        self.assertNotEqual(self.create()["package"],str(path))
        self.assertTrue(path.exists())

    def test_broken_or_replaced(self):
        path = Path(self.create()["package"])
        with zipfile.ZipFile(path,"a") as z:
            z.writestr("../unexpected","bad")
        with self.assertRaises(ValueError):
            self.create()
        path.write_bytes(b"broken")
        with self.assertRaises(ValueError):
            archive.verify(path,root=self.root)

    def test_changed_parameter_without_new_manifest(self):
        path = Path(self.create()["package"])
        with zipfile.ZipFile(path) as z:
            data = {n:z.read(n) for n in z.namelist()}
        data["parameters.json"] += b" "
        with zipfile.ZipFile(path, "w") as z:
            for n, content in data.items():
                z.writestr(n, content)
        with self.assertRaises(ValueError):
            archive.verify(path,root=self.root)

    def test_reuse_different_package_refused(self):
        path = Path(self.create()["package"])
        with zipfile.ZipFile(path) as z:
            data = {n:z.read(n) for n in z.namelist()}
        manifest = json.loads(data["manifest.json"])
        manifest["package_id"] = "pkg_other"
        data["manifest.json"] = json.dumps(manifest).encode("utf-8")
        with zipfile.ZipFile(path, "w") as z:
            for n, content in data.items():
                z.writestr(n, content)
        with self.assertRaises(ValueError):
            self.create()

    def test_scene_and_effect_projection(self):
        self.doc["scenes3d"] = {"one":{"name":self.secret, "start":0,"duration":1,
            "camera":{"yaw":0,"pitch":0,"distance":3,"fov":45,"target":[0,0,0],"orbit":10},
            "lighting":{"color":"#112233","strength":1,"exposure":1,"direction":10,"environment":1},
            "objects":[]}}
        self.doc["compositions"]["main"]["layers"][0]["effects"] = [{"type":"blur","blur":3}]
        self.save()
        with zipfile.ZipFile(self.create()["package"]) as z:
            payload=z.read("parameters.json")
        self.assertNotIn(self.secret.encode(),payload)
        detail=json.loads(payload)
        self.assertEqual(detail["three"][0]["camera"]["fov"],45)
        self.assertEqual(detail["compositions"][0]["layers"][0]["effects"][0]["blur"],3)

    def test_changes_during_build(self):
        write = archive.write
        def changed(*args):
            write(*args)
            self.doc["meta"]["duration"] = 1.5
            self.save()
        with patch.object(archive,"write",changed), self.assertRaises(ValueError):
            self.create()
        self.assertEqual(list((self.root/"outputs"/"wsdata").iterdir()),[])

    def test_bounds(self):
        for k in ("", "missing", "one/versions/", "one/versions/missing"):
            with self.assertRaises(ValueError):
                archive.process(k,root=self.root)
        for m in ("../movie.mp4",r"..\movie.mp4","test.mp4:video.mp4","x.mov"):
            with self.assertRaises(ValueError):
                self.create(m)

    def test_named_and_trashed(self):
        self.spec.with_name("spec.v-cut.json").write_bytes(self.spec.read_bytes())
        key = "one/versions/cut"
        self.assertNotEqual(archive.process(key,root=self.root,structure_only=True)["snapshot"],self.create()["snapshot"])
        self.spec.with_name(".deleted-versions.json").write_text('["cut"]',encoding="utf-8")
        with self.assertRaises(ValueError):
            archive.process(key,root=self.root)

    def test_curve_no_false_linear_mapping(self):
        layer = self.doc["compositions"]["main"]["layers"][0]
        layer["timeRemap"] = {"k":[{"t":0,"v":0.3},{"t":1,"v":0.8}]}
        layer.pop("mediaStart")
        layer.pop("playbackRate")
        self.save()
        self.assertIn("source_alignment",self.create()["gaps"])

    def test_bad_media(self):
        self.movie.write_bytes(b"not mp4")
        with self.assertRaises((ValueError,OSError)):
            self.create(self.movie.name)
        self.assertEqual(list((self.root/"outputs"/"wsdata").iterdir()),[])

    def test_outcome_requires_evidence_reference(self):
        with self.assertRaises(ValueError):
            archive.process("one",root=self.root,create=True,outcome="approved")

    def test_duplicate_candidates_are_not_votes(self):
        from motionforge.wsdata.evidence import links
        from motionforge.wsdata.professional import collect
        from motionforge.io import file_digest
        self.doc["story"][0]["takes"].append(dict(self.doc["story"][0]["takes"][0],id="alt"))
        self.save()
        with zipfile.ZipFile(self.create()["package"]) as z:
            snap = parse_snapshot(z.read("snapshot.json"))
        pro=collect(self.spec,"one",self.root/"tasks","one",file_digest(self.spec))
        link=links(snap,pro,{})[0]
        self.assertEqual(link["method"],"ambiguous")
        self.assertEqual(len(link["takes"]),2)
        pro.prompts.pop()
        self.assertEqual(links(snap,pro,{})[0]["method"],"declared_source")

    def test_audio_rms_and_sfx_offsets(self):
        from motionforge.wsdata.evidence import audio_data
        import wave
        wav = self.base/"tone.wav"
        with wave.open(str(wav),"wb") as f:
            f.setparams((1,2,8000,0,"NONE",""))
            f.writeframes(bytes(800)+bytes([0,64])*400)
        with zipfile.ZipFile(self.create()["package"]) as z:
            snap = parse_snapshot(z.read("snapshot.json"))
        tr = dict(asset="test",group="SFX",enabled=True,start=0.125,dur=.1)
        audio=audio_data(snap,{"audio":[tr]},{"test":wav},[dict(placement="p",frames=[6,12])])
        self.assertEqual(audio["events"][0]["rms_dbfs"],[-90,-6])
        self.assertEqual(audio["offsets"][0]["nearest_sfx_frames"],-3)

    def test_remux_links_and_version_compare(self):
        from motionforge.wsdata.compare import compare
        from motionforge.wsdata.evidence import video_signature
        src = self.spec.parent/"initial.mp4"
        dst = self.spec.parent/"retimed.mp4"
        with av.open(str(src),"w") as mux:
            st=mux.add_stream("libx264",rate=24)
            st.width,st.height,st.pix_fmt=128,72,"yuv420p"
            for i in range(12):
                f=av.VideoFrame(128,72,"yuv420p")
                for plane in f.planes:
                    plane.update(bytes([60+i*10])*plane.buffer_size)
                for packet in st.encode(f):
                    mux.mux(packet)
            for packet in st.encode():
                mux.mux(packet)
        with av.open(str(src)) as c, av.open(str(dst),"w") as mux:
            inp=c.streams.video[0]
            out=mux.add_stream_from_template(inp)
            for p in c.demux(inp):
                if p.dts is not None:
                    p.pts*=2
                    p.dts*=2
                    p.duration*=2
                    p.stream=out
                    mux.mux(p)
        self.assertNotEqual(src.read_bytes(),dst.read_bytes())
        self.assertEqual(video_signature(src),video_signature(dst))
        canvas=dict(width=128,height=72)
        layer=dict(id="main_video",name="video",type="video",assetId="used",out=0.5)
        self.doc.update(schemaVersion="1.0",meta=dict(title="test",renderCanvas=canvas,
            designCanvas=canvas,fps=24,duration=0.5),assets={
            "source":dict(type="video",src=src.name),"used":dict(type="video",src=dst.name)},
            compositions={"main":dict(canvas,duration=.5,layers=[layer])},audio={"tracks":[]})
        self.save()
        old=archive.process("one",root=self.root,create=True)
        self.assertEqual(old["evidence"]["traced"],1)
        self.assertEqual(old["evidence"]["grids"],1)
        with zipfile.ZipFile(old["package"]) as z:
            e=json.loads(z.read("evidence.json"))
            self.assertEqual(e["links"][0]["method"],"video_packets")
            self.assertEqual(e["outcome"]["state"],"unknown")
        layer["in"]=0.125
        self.save()
        new=archive.process("one",root=self.root,create=True,outcome="internal_pass",evidence_id="r_42")
        self.assertEqual(new["evidence"]["outcome"],"internal_pass")
        result=compare(old["package"],new["package"],root=self.root)
        self.assertEqual(result["compared"],1)
        self.assertEqual(result["placements"][0]["after"],[3,12])
        self.assertGreater(max(result["placements"][0]["rgbMAE"]),0)

    def test_vfr_proxy(self):
        with av.open(str(self.movie),"w") as out:
            st = out.add_stream("libx264",rate=24)
            st.width,st.height = 144,192
            st.pix_fmt="yuv420p"
            st.codec_context.time_base=Fraction(1,120)
            for t in (0,5,11,15,20,26):
                frame=av.VideoFrame(144,192,"yuv420p")
                for plane in frame.planes:
                    plane.update(bytes([90+t])*plane.buffer_size)
                frame.time_base=Fraction(1,120)
                frame.pts=t
                for pkt in st.encode(frame):
                    out.mux(pkt)
            for pkt in st.encode():
                out.mux(pkt)
        result=self.create(self.movie.name)
        self.assertEqual(result["videoSource"],"delivery")
        self.assertEqual(result["prompts"],1)
        self.assertEqual(result["media"]["frames"],6)
        self.assertEqual(result["media"]["size"],[144,192])
        self.assertEqual(result["media"],archive.verify(Path(result["package"]),root=self.root)["media"])
        self.assertEqual(self.create(self.movie.name)["action"],"reused")

    def test_full_default_and_review_revision(self):
        canvas = {"width":128,"height":72}
        prompt = "  镜头推进\n保留空间感 🎥 "
        self.doc = {
            "schemaVersion":"1.0",
            "meta":{"title":"title","duration":0.5,"fps":24,"renderCanvas":canvas,"designCanvas":canvas},
            "compositions":{"main":dict(canvas,duration=0.5,layers=[
                {"id":"bg","name":"background","type":"solid","fill":"#777777","width":128,"height":72}])},
            "story":[{"id":"sh1","title":"shot","takes":[
                {"id":"t1","status":"pending","prompt":prompt,"label":"test"}]}]}
        self.save()
        row = dict(id="n1",text="请提前两帧。",frame=4,fps=24,seconds=4/24,duration=.5,
                   fingerprint="a",createdAt="now",updatedAt="now",status="pending")
        sheet = dict(projectId="one",notes=[row,dict(row,id="n2",frame=None,seconds=None,text=self.secret)],
                     rounds=[dict(id="round1",notes=[row],fingerprint="a",createdAt="now",
                                  state="received",reply=self.secret,thread=self.secret)])
        review_path = self.base/"02-work"/"review"/"spec.json"
        review_path.parent.mkdir(parents=True)
        review_path.write_text(json.dumps(sheet),encoding="utf-8")
        result=archive.process("one",root=self.root,create=True)
        self.assertEqual(result["media"]["frames"],12)
        self.assertEqual(result["videoSource"],"timeline")
        self.assertEqual((result["prompts"],result["feedback"]),(1,1))
        self.assertTrue(result["unredacted"])
        path = Path(result["package"])
        preview = archive.video_copy(path,root=self.root)
        self.assertEqual(preview["action"],"copied")
        self.assertEqual(archive.video_copy(path,root=self.root)["action"],"reused")
        Path(preview["video"]).write_bytes(b"unrelated")
        with self.assertRaises(ValueError):
            archive.video_copy(path,root=self.root)
        self.assertEqual(Path(preview["video"]).read_bytes(), b"unrelated")
        with zipfile.ZipFile(result["package"]) as z:
            data=z.read("professional.json")
            self.assertNotIn(self.secret.encode(),data)
            raw=json.loads(data)
            self.assertEqual(raw["prompts"][0]["text"],prompt)
            self.assertEqual(raw["feedback"][0]["text"],row["text"])
            self.assertEqual(len(raw["feedback"][0]["rounds"]),1)
            self.assertEqual(json.loads(z.read("snapshot.json"))["outputs"],[])
        self.assertEqual(archive.process("one",root=self.root,create=True)["action"],"reused")
        sheet["notes"][0]=dict(row,text="调整到三帧。")
        review_path.write_text(json.dumps(sheet),encoding="utf-8")
        new=archive.process("one",root=self.root,create=True)
        self.assertEqual(new["feedback"],2)
        self.assertNotEqual(new["package"],result["package"])


if __name__=="__main__":
    unittest.main()
