"""A comparison must not depend on camera files, clocks, or list indices."""
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from motionforge.io import atomic_json
from motionforge.schema import Project
from motionforge.studio import cut_agent, server
from motionforge.studio.timeline_delta import compare


def timeline():
    size = dict(width=160, height=90)

    def comp(duration, *layers):
        return dict(**size, duration=duration, layers=list(layers))

    return dict(schemaVersion="1.0", meta=dict(title="样片", designCanvas=size, renderCanvas=size, fps=24, duration=10),
                assets={"img": dict(type="image", src="image.png"), "bg": dict(type="audio", src="bg.wav")},
                compositions=dict(main=comp(10,
                    dict(id="plate", type="solid", **size),
                    dict(id="one", type="precomp", name="主镜头", compId="nested", **{"in": 2, "out": 3}),
                    dict(id="two", type="precomp", compId="nested", **{"in": 7, "out": 8})),
                    nested=comp(1, dict(id="child", type="precomp", compId="photo")),
                    photo=comp(1, dict(id="card", type="image", assetId="img"))),
                audio=dict(tracks=[dict(id="voice", assetId="bg", group="SFX", start=3, dur=1)]))


class TimelineDelta(unittest.TestCase):
    def setUp(self):
        self.old = timeline()
        self.before = Project.model_validate(self.old)
        self.edited = deepcopy(self.old)

    def test_stable_insertion_timing_and_audio(self):
        self.edited["compositions"]["main"]["layers"].insert(0, dict(id="intro", type="solid", out=1, width=8, height=8))
        self.edited["audio"]["tracks"][0].update(gainDb=-4, enabled=False)
        new = Project.model_validate(self.edited)
        delta = compare(self.before, new)
        self.assertEqual(delta["counts"], dict(added=1, removed=0, changed=1))
        self.assertEqual([row["key"] for row in delta["items"]], ["layer:intro", "audio:voice"])
        self.assertEqual(delta["items"][1]["changes"], ["停用", "音量 0 → -4 dB"])
        self.assertEqual(server.changed_time_intervals(self.before, new), [(0, 1)])
        self.assertEqual(compare(new, self.before, limit=1)["items"][0]["status"], "removed")
        self.assertEqual(compare(new, self.before, offset=1)["items"][0]["key"], "audio:voice")
        self.edited["meta"]["fps"] = 30
        self.edited["audio"]["tracks"][0]["start"] = 3.5
        delta = compare(self.before, Project.model_validate(self.edited))
        voice = delta["items"][1]
        self.assertEqual((voice["before"]["firstFrame"], voice["after"]["lastFrame"]), (72, 134))
        self.assertIn("帧率", delta["sections"])

    def test_reused_nested_asset_and_precomp_content_invalidate_only_relevant_intervals(self):
        self.edited["assets"]["img"]["src"] = "new.png"
        for stage in range(2):
            if stage:
                self.edited = deepcopy(self.old)
                self.edited["compositions"]["photo"]["layers"][0]["transform"] = {"x": 12}
            after = Project.model_validate(self.edited)
            self.assertEqual(server.changed_time_intervals(self.before, after), [(2, 3), (7, 8)])
            rows = compare(self.before, after)["items"]
            self.assertEqual([r["key"] for r in rows], ["layer:one", "layer:two"])
            self.assertEqual([r["changes"] for r in rows], [["子合成内容"], ["子合成内容"]])
        self.edited = deepcopy(self.old)
        self.edited["assets"]["unused"] = dict(type="image", src="unused.png")
        after = Project.model_validate(self.edited)
        self.assertEqual(server.changed_time_intervals(self.before, after), [])
        self.assertEqual(compare(self.before, after)["sections"], ["素材库"])

    def test_source_ink_changes_propagate_through_text_and_precomps(self):
        doc = self.old
        doc["fonts"] = dict(t=dict(family="Demo"))
        ink = dict(assetId="img", x=2, y=4, width=150, height=22)
        text = dict(type="text", fontId="t", text="标题", sourceInk=ink)
        doc["compositions"]["photo"]["layers"] = [dict(id="child", **text)]
        doc["compositions"]["main"]["layers"].append(dict(id="title", **text, out=1))
        before = Project.model_validate(doc)
        doc["assets"]["img"]["src"] = "new.png"
        after = Project.model_validate(doc)
        self.assertEqual(server.changed_time_intervals(before, after), [(0, 1), (2, 3), (7, 8)])
        rows = compare(before, after)["items"]
        self.assertEqual([r["changes"] for r in rows], [["文字原图"], ["子合成内容"], ["子合成内容"]])

    def test_reorder_and_explicit_defaults(self):
        layers = self.edited["compositions"]["main"]["layers"]
        layers[1].update(enabled=True, blend="normal")
        self.assertEqual(compare(self.before, Project.model_validate(self.edited))["total"], 0)
        layers[0], layers[1] = layers[1], layers[0]
        rows = compare(self.before, Project.model_validate(self.edited))["items"]
        self.assertEqual([r["changes"] for r in rows], [["顺序"], ["顺序"]])

    def test_scoped_comparison_rejects_stale_and_unrelated_versions(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        spec = root / "demo/project/spec.json"
        ref = spec.with_name("spec.v-前版.json")
        self.edited["compositions"]["main"]["layers"][1]["name"] = "镜头更新"
        atomic_json(spec, self.edited)
        atomic_json(ref, self.old)
        atomic_json(root / "other/project/spec.json", self.old)
        original = spec.read_bytes(), ref.read_bytes()
        routes = {r.path:r.endpoint for r in server.create_app(spec, tasks=root).routes if hasattr(r, "endpoint")}
        version = "demo/versions/前版"
        compare_version = routes["/api/versions/compare"]
        with patch.object(server, "probe_video_metadata", side_effect=AssertionError("no probes")), \
             patch.object(server, "FontRegistry", side_effect=AssertionError("no font scan")):
            info = routes["/api/project"](scope="header")
            self.assertNotIn("spec", info)
            self.assertEqual(routes["/api/project"](scope="timeline")["spec"], self.edited)

            def call(client, route, data=None, **query):
                if data is None:
                    return routes["/api/" + route](**query)
                return routes["/api/" + route](server.VersionComparison(**data))

            with patch.object(cut_agent.Studio, "call", call), patch("motionforge.__main__._port_open", return_value=True):
                result = cut_agent.execute(str(spec), dict(action="compareVersion", versionId=version))
            self.assertEqual(result["items"][0]["name"], "镜头更新")
            self.assertEqual(result["fingerprint"], info["fingerprint"])
            self.assertEqual(result["before"]["name"], "前版")
            self.assertEqual((spec.read_bytes(), ref.read_bytes()), original)
            for key, status in [("demo", 422), ("other", 404), ("../bad", 404)]:
                with self.assertRaises(HTTPException) as caught:
                    compare_version(server.VersionComparison(versionId=key))
                self.assertEqual(caught.exception.status_code, status)
            atomic_json(ref, self.edited)
            for guards in ({"referenceFingerprint": result["before"]["fingerprint"]}, {"revision": 12},
                           {"fingerprint": "old"}):
                with self.assertRaises(HTTPException) as caught:
                    compare_version(server.VersionComparison(versionId=version, **guards))
                self.assertEqual(caught.exception.status_code, 409)
            routes["/api/versions/delete"](server.VersionTarget(versionId=version))
            with self.assertRaises(HTTPException) as caught:
                compare_version(server.VersionComparison(versionId=version))
            self.assertEqual(caught.exception.status_code, 404)
