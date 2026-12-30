import hashlib
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from motionforge.export.interview import check_script
from motionforge.export.jianying import (
    install_new, placement, subtitle_size, verify_draft, verify_finished_tracks, verify_neural_tracks,
)
from motionforge.io import atomic_json
from motionforge.schema.project import Layer


class Interview(unittest.TestCase):
    def test_finished_handoff_keeps_the_chosen_picture_and_only_still_overlays(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("base.mp4", "final.mp4", "title.png"):
                (root / name).touch()
            project = SimpleNamespace(assets={
                "graded": SimpleNamespace(src="base.mp4", neural=None),
                "finished": SimpleNamespace(src="final.mp4", neural=SimpleNamespace(sourceId="graded"))
            })
            shots = [SimpleNamespace(id="shot", assetId="finished")]
            shot = dict(material_id="final.mp4", volume=0, clip={"alpha": 1})
            card = dict(material_id="title.png")
            draft = dict(materials=dict(videos=[dict(id=p.name, path=str(p)) for p in root.iterdir()]),
                         tracks=[dict(type="video", segments=[shot]), dict(type="video", segments=[card])])
            self.assertEqual(verify_finished_tracks(draft, shots, project, root), 1)
            for obj, key, bad in ((shot, "material_id", "base.mp4"), (shot, "volume", 1),
                                  (shot["clip"], "alpha", .7), (card, "material_id", "base.mp4")):
                old = obj[key]
                obj[key] = bad
                with self.assertRaises(ValueError):
                    verify_finished_tracks(draft, shots, project, root)
                obj[key] = old
            project.assets["finished"].neural.sourceId = "finished"
            with self.assertRaises(ValueError):
                verify_finished_tracks(draft, shots, project, root)

    def test_neural_alignment_opacity_and_silence(self):
        base = dict(source_timerange=dict(start=1400000, duration=1000000),
                    target_timerange=dict(start=0, duration=1000000),
                    clip=dict(alpha=1, scale=1.2), volume=0)
        top = dict(base, clip=dict(alpha=.7, scale=1.2))
        data = dict(tracks=[dict(segments=[base]), dict(segments=[top])])
        verify_neural_tracks(data, .7)
        for change in (dict(volume=1), dict(clip=dict(alpha=1, scale=1.2)),
                       dict(clip=dict(alpha=.7, scale=1)), dict(target_timerange=dict(start=40000)),
                       dict(source_timerange=dict(start=1440000, duration=1000000))):
            data["tracks"][1]["segments"] = [dict(top, **change)]
            with self.assertRaises(ValueError):
                verify_neural_tracks(data, .7)

    def test_phrase_owner_and_per_cut_omission(self):
        lines = [SimpleNamespace(group="02_乙/对白字幕", text="我们，特意数了。", start=5)]
        cue = dict(group="01_甲", phrase="我们特意数了", omit={"短版": "保留结论"})
        self.assertEqual(check_script([cue], lines, "主版")[0]["status"], "缺失")
        self.assertEqual(check_script([cue], lines, "短版")[0]["status"], "取舍")
        cue.update(group="02_乙")
        self.assertEqual(check_script([cue], lines, "短版")[0]["time"], 5)
        for invalid in ([], [dict(group="a", phrase="!?")], [None]):
            with self.assertRaises(ValueError):
                check_script(invalid, lines, "主版")

    def test_anchor_coordinates(self):
        l = Layer(type="video", id="v", width=1920, height=1080, assetId="x", fit="cover",
                  transform=dict(x=480, y=270, anchor=(480,270), scale=(150,150)))
        settings = placement(l, 1920, 1080)
        self.assertEqual(settings, dict(scale_x=1.5, scale_y=1.5, transform_x=.25, transform_y=-.25))
        l.transform.rotation = 20
        with self.assertRaises(ValueError):
            placement(l, 1920, 1080)
        self.assertEqual(subtitle_size(47, 1080), 5)

    def test_wrong_text_and_timing_do_not_pass(self):
        expected = [("text", [(40000, 960000, 0, "相聚")])]
        segment = dict(material_id="a", target_timerange=dict(start=40000, duration=960000))
        material = dict(id="a", content=json.dumps(dict(text="相聚")))
        d = dict(duration=1000000, materials=dict(texts=[material]),
                 tracks=[dict(type="text", segments=[segment])])
        verify_draft(d, expected, 1)
        segment["target_timerange"]["start"] = 0
        with self.assertRaises(ValueError):
            verify_draft(d, expected, 1)
        segment["target_timerange"]["start"] = 40000
        material["content"] = json.dumps(dict(text="相距"))
        with self.assertRaises(ValueError):
            verify_draft(d, expected, 1)

    @patch("motionforge.studio.local_apps.permission", lambda name: "synthetic-grant" if name == "jianying" else "")
    def test_install_only_new_verified_draft(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "stage" / "草稿"
            library = Path(tmp) / "library"
            library.mkdir()
            atomic_json(folder / "draft_meta_info.json", dict(draft_id="123", draft_name=folder.name))
            atomic_json(folder.parent / "verified.json", dict(verified=True, folder=str(folder),
                id="123", contentSha256=hashlib.sha256(b"{}").hexdigest()))
            (folder / "draft_content.json").write_bytes(b"{}")
            (folder / "draft_cover.jpg").write_bytes(b"jpeg")
            dest = install_new(folder, library)
            (dest / "draft_content.json").write_bytes(b"manually changed")
            with self.assertRaises(FileExistsError):
                install_new(folder, library)
            self.assertEqual((dest / "draft_content.json").read_bytes(), b"manually changed")
            (folder / "draft_content.json").write_bytes(b"stale")
            with self.assertRaises(ValueError):
                install_new(folder, library)
            self.assertEqual(list(library.iterdir()), [dest])
