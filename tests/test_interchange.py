import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import wave
import xml.etree.ElementTree as ET
import zipfile
from fractions import Fraction

import av
import numpy as np
from PIL import Image

from motionforge.export.interchange import instances
from motionforge.export.jianying_zip import export_zip
from motionforge.export.premiere import export_xml, rate
from motionforge.io import atomic_json
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema import load_project


def noop(*args):
    pass


class LayeredInterchange(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.path = self.root / "spec.json"
        self.size = dict(width=210, height=90)
        self.fps = Fraction(24000, 1001)
        self.duration = 48 / float(self.fps)
        self.half = self.duration / 2
        self.quarter = self.half / 2
        with av.open(str(self.root / "clip.mp4"), "w") as media:
            stream = media.add_stream("libx264", rate=self.fps)
            stream.width, stream.height = 224, 96
            for i in range(48):
                values = np.full((96, 224, 3), 16 + i * 4, dtype=np.uint8)
                media.mux(stream.encode(av.VideoFrame.from_ndarray(values, format="rgb24")))
            media.mux(stream.encode())
        with wave.open(str(self.root / "dialogue.wav"), "wb") as wav:
            wav.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
            wav.writeframes(bytes(48000 * 3 * 4))
        Image.new("RGB", (96, 82), (22, 66, 44)).save(self.root / "photo.png")
        shot = dict(type="video", assetId="v", fit="cover")
        layers = [dict(shot, id="a", out=self.half),
                  dict(shot, id="b", mediaStart=self.half, **{"in": self.half}),
                  dict(type="precomp", id="group", compId="graphics", collapse=True,
                       **{"in": self.quarter, "out": self.quarter + self.half}),
                  dict(type="precomp", id="disabled", compId="graphics", enabled=False)]
        sub = [dict(type="image", id="photo", assetId="p", fit="contain", width=85, height=71,
                    transform=dict(x=dict(k=[dict(t=0, v=4), dict(t=self.half, v=44, ease="ease")]),
                                   opacity=dict(k=[dict(t=0, v=0), dict(t=self.quarter, v=100)]))),
               dict(shot, id="screen", blend="screen", transform=dict(opacity=88)),
               dict(type="text", id="vo", fontId="font", text="旁白", fontSize=9, align="center",
                    transform=dict(x=105, y=80), group="旁白字幕", out=self.quarter)]
        sound = dict(group="SFX", assetId="sound", dur=self.half, fadeIn=.05, fadeOut=.07)
        self.doc = dict(schemaVersion="1.0", meta=dict(designCanvas=self.size, renderCanvas=self.size,
                        fps=float(self.fps), duration=self.duration), fonts=dict(font=dict(family="Arial")),
                        assets=dict(v=dict(type="video", src="clip.mp4"), p=dict(type="image", src="photo.png"),
                                    sound=dict(type="audio", src="dialogue.wav"),
                                    spare=dict(type="video", src="absent.mp4", sourceKey="1"*24)),
                        audio=dict(tracks=[dict(sound, id="one"), dict(sound, id="two", start=self.half),
                                           dict(sound, id="muted", enabled=False)]),
                        compositions=dict(main=dict(**self.size, duration=self.duration, layers=layers),
                                          graphics=dict(**self.size, duration=self.half, layers=sub)))

    def project(self):
        atomic_json(self.path, self.doc)
        return load_project(self.path)

    def test_fractional_clocks(self):
        for fps in [23.976, 24000/1001, 29.97, 30000/1001, 59.94, 60000/1001, 25, 50]:
            root = ET.Element("test")
            rate(root, fps)
            self.assertEqual(int(root.findtext("./rate/timebase")), round(fps))
            self.assertEqual(root.findtext("./rate/ntsc"), "FALSE" if fps == round(fps) else "TRUE")

    def test_xml_overlay_motion_opacity_fades_and_caption_clock(self):
        project = self.project()
        target = self.root / "edit.xml"
        result = export_xml(self.path, project, target, noop, noop)
        self.assertEqual(result["isolatedLayers"], [])
        self.assertEqual((result["shots"], result["subtitles"], result["audioFades"]), (3, 1, 2))
        seq = ET.parse(target).find("./sequence")
        self.assertEqual(seq.findtext("duration"), "48")
        video = seq.findall("./media/video/track")
        self.assertEqual([len(track.findall("clipitem")) for track in video], [2, 1, 1])
        self.assertEqual(video[1].findtext("./clipitem/start"), "12")
        self.assertEqual(video[1].findtext("./clipitem/end"), "36")
        self.assertEqual(video[2].findtext("./clipitem/compositemode"), "screen")
        self.assertTrue(video[1].findall(".//parameter[parameterid='center']/keyframe"))
        self.assertTrue(video[1].findall(".//parameter[parameterid='opacity']/keyframe"))
        self.assertEqual(len(seq.findall(".//pathurl")), 3)
        for row in seq.findall("./media/audio/track"):
            self.assertEqual(len(row.findall(".//parameter[parameterid='level']/keyframe")), 4)
        folder = Path(result["resources"])
        self.assertEqual(len(list(folder.glob("*.png"))), 1)
        self.assertIn("00:00:00,500 --> 00:00:01,001", (folder/"dialogue.srt").read_text(encoding="utf-8-sig"))
        self.assertEqual(list(self.root.glob(".studio-pr-*")), [])

    def test_cancel_or_late_collision_leaves_no_xml_side_folder(self):
        project = self.project()
        target = self.root / "edit.xml"
        before = set(self.root.iterdir())
        def cancelled():
            raise InterruptedError
        with self.assertRaises(InterruptedError):
            export_xml(self.path, project, target, noop, cancelled)
        self.assertEqual(set(self.root.iterdir()), before)
        with self.assertRaises(FileExistsError):
            export_xml(self.path, project, target, noop, lambda: target.write_bytes(b"original"))
        self.assertEqual(set(self.root.iterdir()), before | {target})
        self.assertEqual(target.read_bytes(), b"original")

    def test_isolated_overlay_preserves_changing_content(self):
        self.doc["compositions"]["graphics"]["layers"] = [
            dict(type="solid", id="change", fill=dict(k=[dict(t=0,v="#000000"), dict(t=self.half,v="#ffffff")]))]
        result = export_xml(self.path, self.project(), self.root/"movie.xml", noop, noop)
        self.assertEqual(result["isolatedLayers"], ["group/change"])
        with av.open(str(next(Path(result["resources"]).glob("*.mov")))) as media:
            frames = [f.to_ndarray(format="bgra") for f in media.decode(video=0)]
        self.assertEqual(len(frames), 24)
        self.assertGreater(float(frames[-1][0,0,0]) - float(frames[0][0,0,0]), 200)

    def test_tail_hold_links_source_then_freezes_last_frame(self):
        self.doc["compositions"]["main"]["layers"] = [
            dict(id="short", type="video", assetId="v", mediaStart=self.half)]
        project = self.project()
        target = self.root / "hold.xml"
        result = export_xml(self.path, project, target, noop, noop)
        clips = ET.parse(target).findall("./sequence/media/video/track/clipitem")
        self.assertEqual([(c.findtext("start"), c.findtext("end")) for c in clips], [("0", "24"), ("24", "48")])
        self.assertEqual(clips[0].findtext("name"), "clip.mp4")
        self.assertEqual(clips[0].findtext("in"), "24")
        self.assertEqual(clips[1].findtext("stillframe"), "TRUE")
        with Image.open(Path(result["resources"]) / clips[1].findtext("name")) as photo:
            self.assertAlmostEqual(photo.getpixel((100, 40))[0], 16 + 47*4, delta=4)
        self.assertEqual(result["isolatedLayers"], [])
        if importlib.util.find_spec("pyJianYingDraft"):
            dest = self.root / "hold.zip"
            export_zip(self.path, project, noop, noop, noop, target=dest)
            with zipfile.ZipFile(dest) as archive:
                data = json.loads(archive.read(next(k for k in archive.namelist() if k.endswith("/draft_content.json"))))
                segments = data["tracks"][0]["segments"]
                self.assertEqual([s["target_timerange"] for s in segments],
                                 [dict(start=0, duration=1001000), dict(start=1001000, duration=1001000)])
                self.assertEqual(segments[0]["source_timerange"], dict(start=1001000, duration=1001000))

    def test_between_frame_overlay_and_short_audio_keep_their_own_clocks(self):
        fps = float(self.fps)
        layer = dict(id="brief", type="solid", fill=dict(k=[dict(t=0, v="#000000"), dict(t=2,v="#ffffff")]),
                     **{"in": 1.2 / fps, "out": 13.8 / fps})
        self.doc["compositions"]["main"]["layers"] = [layer]
        self.doc["audio"]["tracks"] = [dict(self.doc["audio"]["tracks"][0], mediaStart=2.5)]
        project = self.project()
        dest = self.root / "clock.xml"
        result = export_xml(self.path, project, dest, noop, noop)
        self.assertEqual(result["isolatedLayers"], ["brief"])
        seq = ET.parse(dest)
        video = seq.find("./sequence/media/video/track/clipitem")
        self.assertEqual([int(video.findtext(k)) for k in ("start","end","in","out")], [2,14,0,12])
        audio = seq.find("./sequence/media/audio/track/clipitem")
        self.assertEqual([int(audio.findtext(k)) for k in ("start","end","in","out")], [0,12,60,72])
        if importlib.util.find_spec("pyJianYingDraft"):
            dest = self.root / "clock.zip"
            export_zip(self.path, project, noop, noop, noop, target=dest)
            with zipfile.ZipFile(dest) as archive:
                data = json.loads(archive.read(next(k for k in archive.namelist() if k.endswith("/draft_content.json"))))
                v, a = [track["segments"][0] for track in data["tracks"]]
                self.assertEqual(v["target_timerange"], dict(start=round(2e6/fps), duration=500500))
                self.assertEqual(a["source_timerange"], dict(start=2500000, duration=500000))
                self.assertEqual(a["common_keyframes"][0]["keyframe_list"][-1]["values"], [1.0])

    def test_animated_anchor_survives_video_to_held_frame_cut(self):
        anchor = dict(k=[dict(t=0, v=[0,0]), dict(t=self.duration, v=[16,16])])
        self.doc["compositions"]["main"]["layers"] = [
            dict(id="moving", type="video", assetId="v", mediaStart=self.half, transform=dict(anchor=anchor))]
        dest = self.root / "anchor.xml"
        result = export_xml(self.path, self.project(), dest, noop, noop)
        self.assertFalse(result["isolatedLayers"])
        clips = ET.parse(dest).findall("./sequence/media/video/track/clipitem")
        self.assertEqual(len(clips), 2)
        self.assertEqual(clips[1].findtext("stillframe"), "TRUE")
        for clip in clips:
            self.assertTrue(clip.findall(".//parameter[parameterid='center']/keyframe"))

    def test_pr_isolated_motion_retains_source_clock_grade_and_parent(self):
        self.doc["compositions"]["main"]["layers"] = [
            dict(type="null", id="rig", enabled=False,
                 transform=dict(x=dict(k=[dict(t=0,v=0), dict(t=self.duration,v=80)]))),
            dict(id="graded", type="video", assetId="v", parent="rig", mediaStart=self.quarter,
                 grade=dict(exposure=.7), **{"in": self.half})]
        project = self.project()
        result = export_xml(self.path, project, self.root/"graded.xml", noop, noop)
        self.assertEqual(result["isolatedLayers"], ["graded"])
        with av.open(str(next(Path(result["resources"]).glob("*.mov")))) as media, Renderer(project, self.root) as ref:
            frames = [f.to_ndarray(format="rgba") for f in media.decode(video=0)]
            self.assertEqual(len(frames), 24)
            for i in (0, 8, 23):
                pixels = ref._pixels((i+24)/float(self.fps), alpha=True, scale=1., destination=None, premul=False)
                expected = np.frombuffer(pixels, np.uint8).reshape((90,210,4))
                np.testing.assert_allclose(frames[i][40, 140], expected[40, 140], atol=4)
                np.testing.assert_allclose(frames[i][:,:,3], expected[:,:,3], atol=2)

    def test_pr_unequal_axes_and_exposed_cover_are_independent(self):
        self.doc["compositions"]["main"]["layers"] = [
            dict(id="normal", type="video", assetId="v"),
            dict(id="wide", type="video", assetId="v", transform=dict(scale=[88, 66]), out=self.quarter),
            dict(id="inset", type="video", assetId="v", width=50, height=50, out=self.quarter)]
        target = self.root/"motion.xml"
        result = export_xml(self.path, self.project(), target, noop, noop)
        self.assertEqual(result["isolatedLayers"], ["wide", "inset"])
        tracks = ET.parse(target).findall("./sequence/media/video/track")
        self.assertEqual(len(tracks), 3)
        self.assertEqual(tracks[0].findtext("clipitem/name"), "clip.mp4")

    @unittest.skipUnless(importlib.util.find_spec("pyJianYingDraft"), "Optional Jianying library")
    def test_trimmed_fade_does_not_restart_and_nested_look_stays_local(self):
        self.doc["audio"]["tracks"][1].update(dur=self.half+.2, fadeOut=.4)
        (self.root / "look.cube").write_text(
            "LUT_3D_SIZE 2\n" + "0 0 1\n"*8, encoding="utf-8")
        self.doc["adjustments"] = [dict(id="tint", kind="lut", start=self.quarter, end=self.half, lut="look.cube")]
        target = self.root/"graded.zip"
        result = export_zip(self.path, self.project(), noop, noop, noop, target=target)
        self.assertEqual(result["audioFades"], 2)
        with zipfile.ZipFile(target) as archive:
            data = json.loads(archive.read(next(k for k in archive.namelist() if k.endswith("/draft_content.json"))))
            tracks = [t["segments"] for t in data["tracks"] if t["type"] == "video"]
            self.assertEqual(len(tracks[0]), 3)
            self.assertTrue(tracks[0][1]["enable_lut"])
            self.assertEqual(len(tracks[2]), 1)
            effects = {e["id"] for e in data["materials"]["effects"] if e["type"] == "lut"}
            self.assertTrue(effects.isdisjoint(tracks[2][0]["extra_material_refs"]))
            audio = [t for t in data["tracks"] if t["type"] == "audio"][-1]["segments"][0]
            keys = audio["common_keyframes"][0]["keyframe_list"]
            self.assertAlmostEqual(keys[-1]["values"][0], .5)

    @unittest.skipUnless(os.name == "nt" and importlib.util.find_spec("pyJianYingDraft")
                         and shutil.which("powershell.exe"), "Windows receiver and Jianying library")
    def test_light_relink_script_checks_existing_media_and_rejects_changed_drafts(self):
        # Run the static receiver on our own synthetic archive. Never start Jianying.
        target = self.root / "light.zip"
        export_zip(self.path, self.project(), noop, noop, noop, target=target, include_media=False)
        dest = self.root / "接收端"
        with zipfile.ZipFile(target) as archive:
            archive.extractall(dest)
        draft, = dest.glob("Draft-*")
        content = draft / "draft_content.json"
        original = content.read_bytes()

        def relink():
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(dest / "relink.ps1")],
                encoding="utf-8", errors="replace", capture_output=True, cwd=dest,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=30)
            return result.returncode

        self.assertNotEqual(relink(), 0)
        self.assertEqual(content.read_bytes(), original)
        movie = draft / "Resources" / "clip.mp4"
        movie.write_bytes(bytes((self.root / "clip.mp4").stat().st_size))
        self.assertNotEqual(relink(), 0)
        self.assertEqual(content.read_bytes(), original)
        shutil.copyfile(self.root / "clip.mp4", movie)
        content.write_bytes(original + b" ")
        self.assertNotEqual(relink(), 0)
        self.assertEqual(content.read_bytes(), original + b" ")
        content.write_bytes(original)
        self.assertEqual(relink(), 0)
        linked = json.loads(content.read_text(encoding="utf-8"))
        for material in linked["materials"]["videos"]:
            self.assertTrue(Path(material["path"]).is_file())
        self.assertNotEqual(relink(), 0)
        self.assertEqual(linked, json.loads(content.read_text(encoding="utf-8")))

    @unittest.skipUnless(importlib.util.find_spec("pyJianYingDraft"), "Optional Jianying library")
    def test_jianying_light_relink_manifest_preserves_handles_and_grades(self):
        self.doc["compositions"]["main"]["layers"][0]["grade"] = {"exposure": .3}
        project = self.project()
        target = self.root / "light.zip"
        with patch("motionforge.export.native_grade.bundle_path") as discover:
            result = export_zip(self.path, project, noop, noop, noop, target=target, include_media=False)
            discover.assert_not_called()
        self.assertFalse(result["hostVerified"])
        self.assertEqual(result["requiresRelink"], 1)
        with zipfile.ZipFile(target) as archive:
            self.assertIsNone(archive.testzip())
            self.assertFalse(any(name.endswith(".mp4") for name in archive.namelist()))
            self.assertTrue(any(name.endswith(".wav") for name in archive.namelist()))
            self.assertIn("clip-grades.json", archive.namelist())
            manifest = json.loads(archive.read("media-manifest.json"))
            self.assertFalse(manifest["includeMedia"])
            self.assertEqual(manifest["fps"], [24000, 1001])
            self.assertEqual(manifest["draftId"], result["draftId"])
            self.assertIn("Get-WsMotionDigest", archive.read("relink.ps1").decode("utf-8-sig"))
            content = next(n for n in archive.namelist() if n.endswith("/draft_content.json"))
            self.assertEqual(manifest["contentSha256"], hashlib.sha256(archive.read(content)).hexdigest())
            info, = manifest["files"]
            self.assertEqual(info["sha256"], hashlib.sha256((self.root / "clip.mp4").read_bytes()).hexdigest())
            self.assertEqual(info["path"], "Resources/clip.mp4")
            by_id = {entry["useId"]: entry for entry in info["uses"]}
            self.assertEqual(by_id["a"]["availableFrames"], [0, 24])
            self.assertEqual(by_id["b"]["availableFrames"], [24, 0])
            self.assertEqual(len(info["uses"]), 3)
            for name in archive.namelist():
                if name.endswith(".json"):
                    raw = archive.read(name).decode("utf-8")
                    self.assertNotIn(self.root.as_posix(), raw)
                    self.assertNotIn(json.dumps(str(self.root))[1:-1], raw)

    @unittest.skipUnless(importlib.util.find_spec("pyJianYingDraft"), "Optional Jianying library")
    def test_portable_draft_keeps_video_layers_motion_and_fades(self):
        project = self.project()
        self.assertEqual(len(list(instances(project))), 5)
        target = self.root/"draft.zip"
        result = export_zip(self.path, project, noop, noop, noop, target=target)
        self.assertEqual((result["shots"], result["subtitles"], result["audioFades"]), (3, 1, 2))
        with zipfile.ZipFile(target) as archive:
            self.assertIsNone(archive.testzip())
            files = json.loads(archive.read("media-manifest.json"))["files"]
            self.assertTrue(files[0]["included"])
            self.assertEqual(files[0]["bytes"], (self.root / "clip.mp4").stat().st_size)
            key = next(k for k in archive.namelist() if k.endswith("/draft_content.json"))
            data = json.loads(archive.read(key))
            self.assertEqual(data["fps"], float(self.fps))
            self.assertEqual(data["duration"], 2002000)
            videos = [t["segments"] for t in data["tracks"] if t["type"] == "video"]
            self.assertEqual(list(map(len, videos)), [2, 1, 1])
            self.assertEqual(videos[2][0]["clip"]["alpha"], .88)
            self.assertEqual(len(data["materials"]["audio_fades"]), 2)
            self.assertEqual(len(data["materials"]["audios"]), 1)
            self.assertEqual(len(data["materials"]["videos"]), 2)
            self.assertTrue(any(m.get("type")=="mix_mode" for m in data["materials"]["effects"]))
            self.assertEqual({k["property_type"] for k in videos[1][0]["common_keyframes"]},
                             {"KFTypePositionX", "KFTypeAlpha"})
            self.assertIn("group/screen", archive.read("镜头对照.csv").decode("utf-8-sig"))
            for kind in ("videos", "audios"):
                for material in data["materials"][kind]:
                    self.assertIn(key.split("/")[0] + "/" + material["path"], archive.namelist())
