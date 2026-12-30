"""Isolated video excerpts retain the composition's frame clock and audio trims."""

import json
from pathlib import Path
import os
import tempfile
import time
import unittest
from unittest.mock import patch
import wave

import av
import numpy as np
from fastapi import HTTPException

from motionforge import __main__ as cli
from motionforge.export.movie_range import hide_layers, resolve_range, window_ranges
from motionforge.io import atomic_json
from motionforge.schema import load_project
from motionforge.studio.server import Export, create_app
from scripts.clock_cards import clock_cards


class MovieRangeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.spec = self.root / "demo/project/spec.json"
        self.spec.parent.mkdir(parents=True)
        size = dict(width=160, height=96)
        clock_cards(self.spec.parent/"code.mp4", 120, gop=72)
        with wave.open(str(self.spec.parent/"guide.wav"), "wb") as f:
            f.setparams((1, 2, 48000, 0, "NONE", ""))
            f.writeframes(np.full(48000*5, 8192, dtype="<i2").tobytes())
        atomic_json(self.spec, dict(schemaVersion="1.0",
            meta=dict(title="选段", designCanvas=size, renderCanvas=size, fps=24, duration=4,
                      motionWindows=[[0,.4],[1,2],[3,3.5]]),
            assets=dict(v=dict(type="video", src="code.mp4"), a=dict(type="audio", src="guide.wav")),
            audio=dict(tracks=[dict(id="first", assetId="a", start=0, dur=.7, group="SFX"),
                               dict(id="fade", assetId="a", start=.75, dur=2, fadeIn=1, mediaStart=.1, group="BGM")]),
            compositions=dict(main=dict(**size, duration=4, layers=[
                dict(id="before", type="video", assetId="v", out=.5),
                dict(id="keep", type="video", assetId="v", mediaStart=1, **{"in":.5})]))))
        self.original = self.spec.read_bytes()
        self.project = load_project(self.spec)
        app = create_app(self.spec, tasks=self.root)
        self.api = {r.path:r.endpoint for r in app.routes if hasattr(r,"endpoint")}

    def submit(self, first=None, last=None, format="mp4", **kwargs):
        job = self.api["/api/export"](Export(firstFrame=first, lastFrame=last,
                                              format=format, outputName="片段", **kwargs))
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            state = self.api["/api/export/{job_id}"](job["jobId"])
            if state["status"] in {"failed", "cancelled", "done"}:
                self.assertEqual(state["status"], "done", state.get("error") or state.get("verification"))
                return state
            time.sleep(.02)
        self.fail("Video export did not finish")

    def numbers(self, path):
        with av.open(str(path)) as media:
            return [int((f.to_ndarray(format="rgb24")[46, 10::20, 0] > 100) @ (1 << np.arange(8)))-1
                    for f in media.decode(video=0)]

    def packets(self, state, kind="video"):
        with av.open(state["render"]["output"]) as media:
            stream = getattr(media.streams, kind)[0]
            return [(pkt.pts * pkt.time_base, pkt.dts * pkt.time_base, pkt.is_keyframe, bytes(pkt))
                    for pkt in media.demux(stream) if pkt.size]

    def test_selected_video_keeps_original_clock_and_separates_reuse_keys(self):
        one = self.submit(24, 47)
        movie = one["render"]["output"]
        self.assertEqual(self.numbers(movie), list(range(36, 60)))
        self.assertTrue(one["render"]["audio"])
        info = one["verification"]
        self.assertEqual(info["timeline"]["start"], 1)
        self.assertEqual(info["fullDecode"]["expected"], 24)
        origin = info["storyOrigin"]
        self.assertEqual(origin["duration"], 1)
        self.assertEqual([c["id"] for c in origin["clips"]], ["keep"])
        self.assertEqual([t["id"] for t in origin["tracks"]], ["fade"])
        self.assertAlmostEqual(origin["tracks"][0]["mediaStart"], .35)
        self.assertTrue(self.submit(24,47)["render"]["reused"])
        silent = self.submit(24,47,mute=True)
        self.assertFalse(silent["render"]["audio"])
        self.assertTrue(silent["render"]["videoReused"])
        self.assertEqual(self.packets(one), self.packets(silent))
        self.assertNotEqual(silent["render"]["output"], movie)
        self.assertFalse(silent["verification"]["storyOrigin"]["tracks"])
        other = self.submit(72,95,mute=True)
        self.assertFalse(other["render"].get("videoReused"))
        self.assertEqual(self.numbers(other["render"]["output"]), list(range(84,108)))
        self.assertFalse(self.submit(72,95)["render"]["audio"])
        whole = self.submit()
        self.assertEqual(whole["render"]["frames"], 96)
        self.assertNotIn("timeline", whole["verification"])
        self.assertEqual(self.original, self.spec.read_bytes())

    def test_replace_sound_preserves_packet_times_and_updates_provenance(self):
        first = self.submit(9, 67, fps=29.97, mute=True)
        with patch("motionforge.studio.movie_delivery.render_project", side_effect=AssertionError("redraw")):
            mixed = self.submit(9, 67, fps=29.97)
            self.assertTrue(mixed["render"]["videoReused"])
            self.assertEqual(self.packets(first), self.packets(mixed))
            self.assertTrue(mixed["verification"]["video"]["fastStart"])
            # Changing only the sound does not affect any H.264 samples.
            self.project.audio.tracks[1].gainDb = -15
            atomic_json(self.spec, self.project.model_dump(mode="json", by_alias=True))
            quiet = self.submit(9, 67, fps=29.97)
            self.assertEqual(self.packets(first), self.packets(quiet))
            self.assertNotEqual(self.packets(mixed, "audio"), self.packets(quiet, "audio"))
            self.assertNotEqual(mixed["sourceFingerprint"], quiet["sourceFingerprint"])
            self.assertEqual(quiet["verification"]["storyOrigin"]["tracks"][1]["gainDb"], -15)
            self.assertTrue(self.submit(9, 67, fps=29.97)["render"]["reused"])
            sound = self.spec.parent / "guide.wav"
            before = sound.stat()
            with wave.open(str(sound), "wb") as f:
                f.setparams((1, 2, 48000, 0, "NONE", ""))
                f.writeframes(np.full(48000*5, -4096, dtype="<i2").tobytes())
            os.utime(sound, ns=(before.st_atime_ns, before.st_mtime_ns))
            changed = self.submit(9, 67, fps=29.97)
            self.assertEqual(self.packets(first), self.packets(changed))
            self.assertNotEqual(self.packets(quiet, "audio"), self.packets(changed, "audio"))

    def test_music_variants_share_picture_preserve_sfx_and_do_not_edit_project(self):
        from motionforge.studio import movie_delivery
        with wave.open(str(self.spec.parent / "second.wav"), "wb") as f:
            f.setparams((1, 2, 48000, 0, "NONE", ""))
            f.writeframes(np.full(48000*5, -4096, dtype="<i2").tobytes())
        variants = [dict(name="A"), dict(name="B", tracks=[dict(src="second.wav", mediaStart=.2,
                        start=.75, dur=2, gainDb=-3, fadeOut=.5)]), dict(name="仅原声", tracks=[])]
        with patch.object(movie_delivery, "render_project", wraps=movie_delivery.render_project) as render:
            job = self.submit(bgmVariants=variants)
            render.assert_called_once()
        a, b, dry = job["render"]["variants"]
        self.assertEqual(job["render"]["output"], a["output"])
        for mix in (b, dry):
            self.assertTrue(mix["videoReused"])
            self.assertEqual(self.packets({"render": a}), self.packets({"render": mix}))
            self.assertNotEqual(self.packets({"render": a}, "audio"), self.packets({"render": mix}, "audio"))
        reports = [json.loads(Path(r["output"]).with_suffix(".verify.json").read_text(encoding="utf-8"))
                   for r in (a, b, dry)]
        self.assertTrue(all(r["pass"] for r in reports))
        for report in reports:
            self.assertEqual(report["storyOrigin"]["tracks"][0], reports[0]["storyOrigin"]["tracks"][0])
            self.assertEqual(report["storyOrigin"]["tracks"][0]["id"], "first")
        self.assertEqual(reports[0]["bgm"][0]["id"], "fade")
        self.assertEqual(reports[1]["bgm"][0]["src"], "second.wav")
        self.assertEqual(reports[1]["bgm"][0]["gainDb"], -3)
        self.assertEqual(reports[2]["bgm"], [])
        self.assertEqual(len(reports[2]["storyOrigin"]["tracks"]), 1)
        self.assertEqual(self.spec.read_bytes(), self.original)
        self.assertFalse(list(self.spec.parent.glob("spec.v-*.json")))
        with patch.object(movie_delivery, "render_project", side_effect=AssertionError("redraw")):
            repeat = self.submit(bgmVariants=[dict(name="A"), dict(name="C", tracks=["fade"])])
            self.assertEqual(len(repeat["render"]["variants"]), 2)
            self.assertTrue(all(r["videoReused"] for r in repeat["render"]["variants"]))
            self.assertNotEqual(repeat["render"]["output"], a["output"])

    def test_music_variant_selects_muted_alternate_for_excerpt_only(self):
        alternate = self.project.audio.tracks[1].model_copy(update={
            "id": "alternate", "enabled": False, "gainDb": -9, "mediaStart": .5})
        self.project.audio.tracks.append(alternate)
        atomic_json(self.spec, self.project.model_dump(mode="json", by_alias=True))
        before = self.spec.read_bytes()
        job = self.submit(24, 47, fps=30, bgmVariants=[
            dict(name="A"), dict(name="B", tracks=["alternate"]), dict(name="无配乐", tracks=[])])
        a, b, dry = job["render"]["variants"]
        self.assertEqual(self.packets({"render": a}), self.packets({"render": b}))
        self.assertEqual(self.packets({"render": a}), self.packets({"render": dry}))
        self.assertFalse(dry["audio"])
        report = json.loads(Path(b["output"]).with_suffix(".verify.json").read_text(encoding="utf-8"))
        track, = report["storyOrigin"]["tracks"]
        self.assertEqual(track["id"], "alternate")
        self.assertEqual(track["mediaStart"], .75)
        self.assertEqual(track["gainDb"], -9)
        self.assertEqual(self.spec.read_bytes(), before)

    def test_music_variants_validate_whole_batch_before_render(self):
        submit = self.api["/api/export"]
        for bad in (dict(name="a"), dict(name="bad/name"), dict(name="B", tracks=["first"]),
                    dict(name="B", tracks=["fade", "fade"]), dict(name="B", tracks=["missing"]),
                    dict(name="B", tracks=[dict(src="missing.wav")]),
                    dict(name="B", tracks=[dict(src="guide.wav", mediaStart=6)]),
                    dict(name="B", tracks=[dict(src="guide.wav", dur=1, fadeOut=2)])):
            with self.subTest(bad=bad), self.assertRaises(HTTPException) as err:
                submit(Export(format="mp4", bgmVariants=[dict(name="A"), bad]))
            self.assertEqual(err.exception.status_code, 422)
        for args in (dict(format="mov"), dict(format="mp4", mute=True),
                     dict(format="mp4", firstFrame=72, lastFrame=95)):
            with self.assertRaises(HTTPException):
                submit(Export(**args, bgmVariants=[dict(name="A", tracks=["fade"])]))
        self.assertIsNone(self.api["/api/export/latest"]()["job"])

    def test_music_variants_failed_second_mix_does_not_publish_first(self):
        variants = [dict(name="第一版"), dict(name="第二版", tracks=[])]
        with patch("motionforge.studio.movie_delivery.remix", side_effect=RuntimeError("mix failed")):
            job = self.api["/api/export"](Export(format="mp4", bgmVariants=variants))
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                state = self.api["/api/export/{job_id}"](job["jobId"])
                if state["status"] in ("failed", "done", "cancelled"):
                    break
                time.sleep(.02)
        self.assertEqual(state["status"], "failed")
        self.assertIn("mix failed", state["error"])
        self.assertFalse(list(self.root.rglob("*.verify.json")))
        self.assertFalse(list(self.root.rglob("*第一版*.mp4")))

    def test_removed_or_changed_previous_copy_falls_back_to_rendering(self):
        from motionforge.export.remix import remix

        def race(*args):
            result = remix(*args)
            args[2].with_suffix(".verify.json").unlink()
            return result

        first = self.submit(24, 47)
        with patch("motionforge.studio.movie_delivery.remix", side_effect=race) as copy:
            second = self.submit(24, 47, mute=True)
            copy.assert_called_once()
        self.assertFalse(second["render"].get("videoReused"))
        self.assertEqual(self.numbers(first["render"]["output"]), self.numbers(second["render"]["output"]))
        path = Path(second["render"]["output"])
        before = path.stat()
        path.write_bytes(b"x" * before.st_size)
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        with patch("motionforge.studio.movie_delivery.remix", side_effect=AssertionError("invalid source")):
            third = self.submit(24, 47)
            self.assertFalse(third["render"].get("videoReused"))
            self.assertTrue(third["render"]["audio"])

    def test_opaque_and_alpha_excerpts_and_single_frame_clock(self):
        for fmt in ("mov", "webm"):
            item = self.submit(30,41,fmt)
            self.assertEqual(self.numbers(item["render"]["output"]), list(range(42,54)))
            self.assertTrue(item["verification"]["alpha"]["channel"])
        item = self.submit(47,47, mute=True)
        self.assertEqual(self.numbers(item["render"]["output"]), [59])
        item = self.submit(24,47, fps=30)
        self.assertEqual(item["render"]["frames"], 30)
        self.assertEqual(item["verification"]["timeline"]["end"], 2)
        options = ["verify", item["render"]["output"], "--project", str(self.spec),
                   "--selection", "24", "47", "--fps", "30"]
        with patch.object(cli, "report") as out:
            self.assertEqual(cli.main(options), 0)
            self.assertEqual(cli.main([*options, "--mute"]), 1)
            self.assertIn("静音交付包含音轨", str(out.call_args.args[0]))

    def test_text_and_selected_layers_are_hidden_only_in_the_movie(self):
        data = self.project.model_dump(mode="json", by_alias=True, exclude_none=True)
        data["fonts"] = {"ui": dict(family="Arial")}
        title = dict(id="title", type="text", fontId="ui", fontSize=40, text="TEST")
        data["compositions"]["overlay"] = dict(width=160, height=96, duration=4, layers=[
            dict(id="matte", type="solid", fill="#FF0000"), title])
        data["compositions"]["main"]["layers"].extend([
            dict(id="over", type="precomp", compId="overlay"), title])
        atomic_json(self.spec, data)
        before = self.spec.read_bytes()
        original = load_project(self.spec)
        masked = hide_layers(original, {"overlay": ["matte"]}, text=True)
        self.assertEqual([l.enabled for l in masked.compositions["overlay"].layers], [False, False])
        self.assertFalse(masked.compositions["main"].layers[-1].enabled)
        self.assertTrue(all(l.enabled for c in original.compositions.values() for l in c.layers))
        self.assertTrue(masked.compositions["main"].layers[-2].enabled)
        selective = hide_layers(original, {"main": ["title"]})
        self.assertTrue(selective.compositions["overlay"].layers[1].enabled)
        self.assertFalse(selective.compositions["main"].layers[-1].enabled)
        for fmt in ("mp4", "mov"):
            state = self.submit(30, 35, fmt, hiddenLayers={"overlay": ["matte"]}, hideText=True, mute=True)
            self.assertEqual(self.numbers(state["render"]["output"]), list(range(42, 48)))
        with patch.object(cli, "report") as out:
            self.assertEqual(cli.main(["render", str(self.spec), "--frames", "30", "35", "--mute",
                                       "--hide-layer", "overlay", "matte", "--hide-text"]), 0)
            result = out.call_args.args[0]
        self.assertEqual(self.numbers(result["output"]), list(range(42, 48)))
        self.assertIn("-no-text-filtered-silent", result["output"])
        for invalid in ({"overlay": ["unknown"]}, {"unknown": ["matte"]}):
            with self.assertRaises(HTTPException) as error:
                self.submit(hiddenLayers=invalid)
            self.assertEqual(error.exception.status_code, 409)
        with self.assertRaises(HTTPException) as error:
            self.submit(format="aep", hideText=True)
        self.assertEqual(error.exception.status_code, 422)
        self.assertEqual(before, self.spec.read_bytes())

    def test_inclusive_selection_and_cli(self):
        self.assertEqual(resolve_range(self.project.meta, 24, 47, fps=60000/1001), (60,120))
        self.assertEqual(list(window_ranges([[0,.5],[.9,1],[.8,3.2]], 24, 96, (24,48))), [(0,23)])
        with patch.object(cli, "report") as out:
            self.assertEqual(cli.main(["render", str(self.spec), "--frames", "29", "47", "--mute"]), 0)
        result = out.call_args.args[0]
        self.assertEqual(self.numbers(result["output"]), list(range(41,60)))
        self.assertFalse(result["audio"])
        self.assertIn("-F29-47-silent", result["output"])
        options = ["verify", result["output"], "--project", str(self.spec), "--selection", "29", "47"]
        with patch.object(cli, "report") as out:
            self.assertEqual(cli.main(options), 1)
            self.assertEqual(cli.main([*options, "--mute"]), 0)
            self.assertEqual(out.call_args.args[0]["timeline"]["firstFrame"], 29)
        for a,b,kind in [(0,96,"mp4"),(1,None,"mp4"),(1,0,"mov"),(0,1,"aep"),(2,2,"bundle_full")]:
            with self.assertRaises(HTTPException) as failure:
                self.submit(a,b,kind)
            self.assertEqual(failure.exception.status_code, 422)
