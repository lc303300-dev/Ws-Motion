"""Only previously verified, independent H.264 groups may cross a picture edit."""

from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import av

from motionforge.io import atomic_json
from motionforge.schema import Project
from motionforge.studio.movie_cache import movie_key
from motionforge.studio.patch_plan import picture_plan
from motionforge.studio.server import Export, create_app


SIZE = {"width": 192, "height": 112}


def project():
    def place(name, start, end):
        return dict(type="precomp", id=name, compId="card", out=end, collapse=True,
                    **{"in": start}, parent="position")

    return Project.model_validate(dict(
        schemaVersion="1.0", meta=dict(designCanvas=SIZE, renderCanvas=SIZE, fps=24, duration=18),
        assets={},
        compositions=dict(main=dict(**SIZE, duration=18, layers=[
            dict(type="solid", id="base", fill="#21368e"),
            dict(type="null", id="position", out=1),
            place("early", 4.25, 5.75), place("late", 8, 9.75)]),
            card=dict(**SIZE, duration=2, layers=[dict(type="solid", id="ink", fill="#ca821a")]))))


def packets(path):
    with av.open(path) as media:
        return [(p.pts, p.dts, p.duration, p.is_keyframe, bytes(p))
                for p in media.demux(video=0) if p.size]


class PatchTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.doc = project()

    def plan(self, doc, rate=25):
        key = movie_key(doc, self.root, rate, lambda: None)
        return picture_plan(doc, key.picture)

    def test_child_content_and_external_media_reused_in_two_placements(self):
        doc = self.doc.model_dump(mode="json", by_alias=True)
        doc["assets"]["plate"] = dict(type="image", src="card.png")
        doc["compositions"]["card"]["layers"].append(dict(id="still", type="image", assetId="plate"))
        p = Project.model_validate(doc)
        source = self.root / "card.png"
        source.write_bytes(b"AAA")
        original = self.plan(p)
        self.assertIsNone(self.plan(p).changes(original))
        source.write_bytes(b"BBB")
        self.assertEqual(self.plan(p).changes(original), (96, 240))
        source.write_bytes(b"AAA")
        p.compositions["card"].layers[0].fill = "#221166"
        self.assertEqual(self.plan(p).changes(original), (96, 240))
        p.compositions["main"].layers[-1].out = 10.1
        self.assertEqual(self.plan(p).changes(original), (96, 252))
        p.compositions["main"].layers[-1].out = 16
        self.assertIsNone(self.plan(p).changes(original))

    def test_global_rendering_changes_never_use_patches(self):
        original = self.plan(self.doc)
        for key in ("parent", "clock", "canvas", "order", "blend", "color", "rate"):
            p = self.doc.model_copy(deep=True)
            p.compositions["card"].layers[0].fill = "#202625"
            if key == "parent":
                p.compositions["main"].layers[1].transform.x = 25
            if key == "clock":
                p.meta.fps = 25
            if key == "canvas":
                p.meta.renderCanvas.width = 312
            if key == "order":
                p.compositions["main"].layers.reverse()
            if key == "blend":
                p.compositions["card"].layers[0].blend = "screen"
            if key == "color":
                p.meta.backgroundColor = "#102010"
            self.assertIsNone(self.plan(p, 20 if key == "rate" else 25).changes(original), key)

    def run_edit(self, fps, *, incompatible=False):
        path = self.root / "demo/project/spec.json"
        path.parent.mkdir(parents=True, exist_ok=True)

        def save():
            atomic_json(path, self.doc.model_dump(mode="json", by_alias=True))

        save()
        app = create_app(path, tasks=self.root)
        api = {r.path: r.endpoint for r in app.routes if hasattr(r, "endpoint")}

        def export():
            job = api["/api/export"](Export(outputName="样片", format="mp4", fps=fps, bitrateMbps=3))
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                state = api["/api/export/{job_id}"](job["jobId"])
                if state["status"] in {"done", "failed", "cancelled"}:
                    self.assertEqual(state["status"], "done", state.get("error"))
                    self.assertTrue(state["verification"]["video"]["fastStart"])
                    return state["render"]
                time.sleep(.02)
            self.fail("export timed out")

        one = export()
        self.doc.compositions["card"].layers[0].fill = "#16a333"
        save()
        if incompatible:
            with patch("motionforge.studio.movie_delivery.splice", side_effect=ValueError("different PPS")) as join:
                two = export()
            join.assert_called_once()
            self.assertNotIn("redrawn", two)
        else:
            two = export()
            self.assertGreater(two["copiedFrames"], two["frames"] / 2)
            before, after = packets(one["output"]), packets(two["output"])
            start, stop = two["redrawn"]["firstFrame"], two["redrawn"]["lastFrame"] + 1
            self.assertEqual(len(after), two["frames"])
            self.assertEqual(before[:start], after[:start])
            self.assertEqual(before[stop:], after[stop:])
            self.assertEqual(len(after) - stop + start, two["copiedFrames"])
            self.assertTrue(after[start][3] and after[stop][3])
            self.assertTrue(export()["reused"])
        with av.open(two["output"]) as result:
            stream = result.streams.video[0]
            self.assertEqual(stream.frames, two["frames"])
            for at in (0, 4.21, 4.3, 5.74, 5.8, 8.1, 9.7, 9.9, 17.9):
                result.seek(int(at / stream.time_base), stream=stream)
                frame = next(f for f in result.decode(stream) if f.time >= at - 1e-7)
                rgb = frame.to_ndarray(format="rgb24")[20, 20]
                self.assertEqual(int(rgb.argmax()), 1 if 4.25 <= frame.time < 5.75 or 8 <= frame.time < 9.75 else 2)

    def test_software_packets_and_random_seeks(self):
        with patch("motionforge.export.ffmpeg_pipe._nvenc_available", return_value=False):
            self.run_edit(24)

    def test_fractional_rate(self):
        self.run_edit(29.97)

    def test_header_mismatch_restarts_from_project(self):
        self.run_edit(24, incompatible=True)
