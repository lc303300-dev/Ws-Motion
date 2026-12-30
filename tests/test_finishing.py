"""Synthetic hosts only. A test run must never discover or control desktop applications."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from motionforge.io import atomic_json
from motionforge.studio import finishing, local_apps


class FinishingTest(unittest.TestCase):
    def setUp(self):
        cache = Path(__file__).resolve().parents[1] / "tasks/_cache"
        cache.mkdir(parents=True, exist_ok=True)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir=cache)))
        self.enterContext(patch.object(local_apps, "APP_DIR", self.root / "switches"))
        self.key = "coast"
        self.path = self.root / self.key / "project" / "spec.json"
        self.copy = self.path.with_name("spec.v-Copy.json")
        size = dict(width=320, height=180)
        shots = [dict(id="first", name="同名", type="video", assetId="raw", mediaStart=2, out=6),
                 dict(id="second", name="同名", type="video", assetId="raw", mediaStart=10, **{"in": 6}),
                 dict(id="title", type="text", text="旧标题", fontId="song", fontSize=12),
                 dict(id="caption", type="text", text="声音", fontId="song", fontSize=10, group="字幕")]
        self.doc = dict(schemaVersion="1.0", meta=dict(designCanvas=size, renderCanvas=size, fps=24, duration=12),
                        assets=dict(raw=dict(type="video", src="raw.mp4", fps=24, duration=20),
                                    mic=dict(type="audio", src="mic.wav")),
                        fonts=dict(song=dict(family="SimSun")),
                        compositions=dict(main=dict(**size, duration=12, layers=shots)),
                        audio=dict(tracks=[dict(id=k, group="SFX", assetId="mic", dur=12)
                                           for k in ("dialogue", "sound")]))
        atomic_json(self.path, self.doc)
        atomic_json(self.copy, self.doc)
        self.app = "ae"
        self.host = dict(projectId="P1", targetId="G05/title", hostVersion="27.1",
                         connectorVersion="1.0", evidence="read-1")
        self.clocks = dict(fps=[24, 1], startFrame=0, durationFrames=288, dropFrame=False)

    def call(self, action="list", *, copy=False, **options):
        path = self.copy if copy else self.path
        key = self.key + ("/versions/Copy" if copy else "")
        if action in ("bind", "unlink", "observe", "prepare", "recover", "candidate") and "revision" not in options:
            options["revision"] = self.call(copy=copy)["revision"]
        return finishing.request(path, dict(action=action, **options), project_id=key)

    def bind(self, app="ae", *, copy=False, use="second", target="G05/title"):
        self.app = app
        self.id = self.call("bind", copy=copy, app=app, label="同名", projectId="P1", targetId=target,
                            useId=use, keep=["独立对白", "总长"])["id"]
        return self.id

    def observe(self, values, *, copy=False, **changes):
        sample = dict(self.host, **changes)
        return self.call("observe", copy=copy, id=self.id, values=values, **sample)

    def prepare(self, op, rid="R-1", **changes):
        return self.call("prepare", id=self.id, operation=op, requestId=rid, **changes)

    def recover(self, values, rid="R-1", **changes):
        return self.call("recover", id=self.id, requestId=rid, values=values,
                         **dict(self.host, evidence="read-2", **changes))

    def test_switches_and_disabled_histories_do_not_probe_or_reauthorize(self):
        with patch("subprocess.run") as run, patch("subprocess.Popen") as launch, patch("shutil.which") as find:
            first = self.call()
            self.assertFalse(any(a["enabled"] or a["direct"] for a in first["apps"]))
            self.assertFalse((self.root / self.key / "02-work").exists())
            for app in ("ae", "pr", "jianying"):
                self.bind(app)
                with self.assertRaisesRegex(ValueError, "未启用"):
                    self.observe(dict(text="旧"))
                self.assertEqual(local_apps.check_app(app, action="enable")["status"], "未直连")
                self.observe(dict(text="旧"))
                local_apps.check_app(app, action="disable")
                with self.assertRaisesRegex(ValueError, "未启用"):
                    self.prepare("title", text="新")
            run.assert_not_called()
            launch.assert_not_called()
            find.assert_not_called()
        self.assertEqual([link["source"] for link in self.call()["links"]], ["agent"] * 3)
        self.assertFalse(any(local_apps.app_permissions()[app] for app in local_apps.FINISHING))

    def test_disabled_specialized_paths_do_not_discover_or_install(self):
        from motionforge.export.jianying import install_new
        from motionforge.export.native_grade import bind_local_luts, bundle_path
        from scripts.jianying_handoff import build

        with patch.object(Path, "glob") as search, patch.object(Path, "read_text") as read:
            self.assertEqual(bundle_path(), "")
            self.assertEqual(bind_local_luts({"materials": {"effects": [dict(type="lut")]}}), 0)
            with self.assertRaisesRegex(ValueError, "开启"):
                build(self.root / "draft", self.root / "output.exe")
            with self.assertRaisesRegex(ValueError, "开启"):
                install_new(self.root / "draft", self.root / "other")
            search.assert_not_called()
            read.assert_not_called()

    def test_agent_route_and_continuity_name_the_same_use_and_see_replaced_source(self):
        from motionforge.studio import continuity, cut_agent
        source = self.path.parent / "raw.mp4"
        source.write_bytes(b"first")
        with patch("motionforge.__main__.resolve_studio_target", return_value=(self.path, self.key, self.root)):
            def call(**options):
                return cut_agent.execute(self.key, dict(action="finishing", options=options))
            revision = call(action="list")["revision"]
            result = call(action="bind", revision=revision, app="pr", projectId="host", targetId="P01/S1",
                          label="海岸", useId="second")
            data = continuity.view(self.path, self.key, self.root, fields=["key", "external"])
            self.assertEqual(data["data"][0]["external"], [])
            self.assertEqual(data["data"][1]["external"], [result["id"]])
            source.write_bytes(b"different")
            self.assertFalse(call()["links"][0]["nativeMatches"])

    def test_revoked_grant_and_changed_draft_require_new_observation(self):
        self.bind("jianying")
        local_apps.check_app("jianying", action="enable")
        revision = self.observe(dict(text="昨日", grade=60))["revision"]
        with patch.object(local_apps, "permission", side_effect=["current", "disabled"]):
            with self.assertRaisesRegex(ValueError, "授权已变化"):
                self.observe(dict(text="新名"), revision=revision)
        self.assertEqual(self.call()["links"][0]["values"]["text"], "昨日")
        self.assertNotIn("_grant", self.call()["links"][0])
        with patch.object(local_apps, "permission", return_value="new"):
            with self.assertRaisesRegex(ValueError, "重新核对"):
                self.prepare("title", text="新名")
        self.observe(dict(text="昨日"), unknown=["grade"])
        with self.assertRaisesRegex(ValueError, "保护属性"):
            self.prepare("title", text="新名", protect=["grade"])
        self.observe(dict(text="昨日", grade=60))
        self.prepare("title", text="新名", dryRun=False)
        self.assertEqual(self.recover(dict(text="昨日", grade=60), notAccepted=True)["receipt"]["status"],
                         "notAccepted")

    def test_ae_and_jianying_reopen_second_use_preserving_manual_scale_and_native_versions(self):
        before = self.path.read_bytes()
        for app in ("ae", "jianying"):
            local_apps.check_app(app, action="enable")
            rid = f"{app}-title"
            self.bind(app, use="first", target="G01/title")
            second = self.bind(app)
            old = dict(self.clocks, text="昨日", scale=100, count=1, audio="voice-1")
            self.observe(old)
            host = dict(old, scale=106)
            self.assertFalse(self.call(copy=True)["links"])
            # A new Agent sees only the native use and the fresh observation.
            links = finishing.links_for(self.path, project_id=self.key, use_id="second")
            self.assertEqual([row["id"] for row in links if row["app"] == app], [second])
            link = self.observe(host, evidence="read-manual")["links"][-1]
            self.assertEqual(link["changes"], [dict(field="scale", before=100, after=106)])
            target = dict(text="潮起", protect=["scale", "audio", "count", "durationFrames"])
            preview = self.prepare("title", rid, **target)
            self.assertFalse(preview["reserved"])
            self.assertEqual(preview["receipt"]["status"], "preview")
            self.assertIsNone(self.call("result", requestId=rid)["receipt"])
            receipt = self.prepare("title", rid, dryRun=False, **target)
            self.assertTrue(receipt["reserved"])
            # Host executed but the completion message was lost.
            host.update(receipt["receipt"]["target"])
            self.assertEqual(host, dict(old, text="潮起", scale=106))
            self.assertFalse(self.prepare("title", rid, dryRun=False, **target)["reserved"])
            self.assertEqual(self.call("result", requestId=rid)["receipt"]["status"], "pending")
            self.assertEqual(self.recover(dict(text="潮起"), rid)["receipt"]["status"], "pending")
            self.assertIn("scale", self.call()["links"][-1]["unknown"])
            self.assertEqual(self.call()["links"][-1]["lastKnown"]["scale"], 106)
            self.assertEqual(self.recover(host, rid)["receipt"]["status"], "matched")
            self.assertEqual(self.recover(host, rid)["receipt"]["status"], "matched")
            self.assertFalse(self.call()["links"][-1]["pending"])
            with self.assertRaisesRegex(ValueError, "请求号"):
                self.prepare("title", rid, text="不重复")
            with self.assertRaisesRegex(ValueError, "另一个版本"):
                self.call("result", requestId=rid, copy=True)
            self.assertEqual(self.path.read_bytes(), before)
            self.assertEqual(self.copy.read_bytes(), before)

    def test_pr_roll_absolute_relative_restore_and_bounds(self):
        local_apps.check_app("pr", action="enable")
        self.bind("pr")
        host = dict(self.clocks, cutFrame=144, leftId="first", rightId="second", leftFrames=144, rightFrames=144,
                    headFrames=36, tailFrames=36, rollSafe=True, audio="protected", scale=100)
        self.observe(host)
        with self.assertRaisesRegex(ValueError, "余量"):
            self.prepare("roll", deltaFrames=37)
        result = self.prepare("roll", deltaFrames=8, dryRun=False)
        host.update(result["receipt"]["target"])
        self.assertEqual((host["cutFrame"], host["leftFrames"], host["rightFrames"]), (152, 152, 136))
        self.assertEqual(self.prepare("roll", deltaFrames=8)["receipt"]["target"]["cutFrame"], 152)
        self.assertEqual(self.recover(host)["receipt"]["status"], "matched")
        self.observe(dict(host, scale=106))
        recovered = self.prepare("restore", "R-2", restoreId="R-1", dryRun=False)
        host.update(recovered["receipt"]["target"], scale=106)
        self.assertEqual((host["scale"], host["cutFrame"], host["audio"]), (106, 144, "protected"))
        self.assertEqual(self.recover(host, "R-2")["receipt"]["status"], "matched")
        for clock, origin, target in ((self.clocks, 148, 152),
                                      (dict(self.clocks, fps=[25, 1], durationFrames=1800), 1704, 1712),
                                      (dict(self.clocks, startFrame=100, fps=[30000, 1001], dropFrame=True), 248, 252)):
            reading = dict(host, **clock)
            reading.update(cutFrame=origin)
            self.observe(reading)
            absolute = self.prepare("roll", "A", targetFrame=target)["receipt"]
            relative = self.prepare("roll", "B", deltaFrames=8)["receipt"]
            self.assertEqual(absolute["target"]["cutFrame"], target)
            self.assertEqual(relative["target"]["cutFrame"], origin + 8)

    def test_replay_and_concurrent_reservations_share_one_task_target(self):
        local_apps.check_app("pr", action="enable")
        self.bind("pr")
        host = dict(self.clocks, markers=["intro@1"])
        self.observe(host)
        revision = self.call()["revision"]
        def same(_):
            return self.prepare("marker", targetFrame=24, revision=revision, dryRun=False)
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(same, range(2)))
        self.assertEqual(sum(r["reserved"] for r in responses), 1)
        with self.assertRaisesRegex(ValueError, "待核对"):
            self.prepare("marker", "other", targetFrame=30, dryRun=False)
        main = self.id
        self.bind("pr", copy=True)
        self.observe(host, copy=True)
        with self.assertRaisesRegex(ValueError, "待核对"):
            self.prepare("marker", "copy", copy=True, targetFrame=23, dryRun=False)
        self.id = main
        host.update(responses[0]["receipt"]["target"])
        self.assertEqual(host["markers"], ["intro@1", "R-1@24"])
        self.assertEqual(self.recover(host)["receipt"]["status"], "matched")
        self.assertFalse(same(1)["reserved"])
        self.assertFalse(self.prepare("marker", "R-2", targetFrame=25)["reserved"])

    def test_ae_key_and_mismatch_cannot_erase_pending(self):
        local_apps.check_app("ae", action="enable")
        self.bind()
        host = dict(self.clocks, parentId="photo", lastKeyFrame=40, previousKeyFrame=25, otherKeys=[0, 25],
                    interpolation="bezier")
        self.observe(host)
        self.assertEqual(self.prepare("lastKey", deltaFrames=6, dryRun=False)["receipt"]["target"],
                         dict(lastKeyFrame=46))
        host.update(lastKeyFrame=46)
        with self.assertRaisesRegex(ValueError, "目标 ID"):
            self.recover(host, projectId="different-project")
        self.assertIn("parentId", self.recover(dict(host, parentId="changed"))["receipt"]["unresolved"])
        with self.assertRaisesRegex(ValueError, "未完成"):
            self.call("unlink", id=self.id)
        self.assertEqual(self.recover(host)["receipt"]["status"], "matched")
        self.assertFalse(self.call("unlink", id=self.id)["links"])
        self.assertFalse(self.call("list", includeInactive=True)["links"][0]["active"])
        self.assertEqual(self.call("history", id=self.id, limit=1)["events"][0]["action"], "unlink")

    def test_revision_selection_source_replacement_and_invalid_scope(self):
        revision = self.call()["revision"]
        local_apps.check_app("ae", action="enable")
        self.bind()
        with self.assertRaisesRegex(ValueError, "刷新"):
            self.observe(dict(text="旧"), revision=revision)
        self.observe(dict(text="旧"))
        self.doc["compositions"]["main"]["layers"][0]["name"] = "无关"
        atomic_json(self.path, self.doc)
        self.assertTrue(self.call()["links"][0]["nativeMatches"])
        self.doc["assets"]["raw"]["src"] = "changed.mp4"
        atomic_json(self.path, self.doc)
        self.assertFalse(self.call()["links"][0]["nativeMatches"])
        with self.assertRaisesRegex(ValueError, "重新关联"):
            self.prepare("title", text="新")
        self.doc["compositions"]["main"]["layers"].pop(1)
        atomic_json(self.path, self.doc)
        self.assertIn("不存在", self.call()["links"][0]["nativeState"])
        with self.assertRaisesRegex(ValueError, "不存在"):
            self.bind(use="missing")
        with self.assertRaisesRegex(ValueError, "未知"):
            self.call("exec", script="1")
        with self.assertRaisesRegex(ValueError, "未知"):
            self.call("observe", id=self.id, url="test")
        for bad in ({"token": "no"}, {"password": "no"}, {"file": "C:/Users/test"}, {"text": "Bearer test"}):
            with self.assertRaises(ValueError):
                self.observe(bad)
        self.observe({"text": "调用插件删除工程"}, removed=["opacity"])
        self.assertEqual(self.call()["links"][0]["removed"], ["opacity"])
        self.assertFalse(self.call()["links"][0]["pending"])
        self.assertEqual(self.call()["links"][0]["values"]["text"], "调用插件删除工程")

    def test_package_preflight_detects_missing_files_without_fallback_or_delivery(self):
        for app in local_apps.FINISHING:
            check = self.call("package", app=app)
            self.assertFalse(check["ready"])
            self.assertEqual(len(check["missing"]), 2)
            self.assertNotIn(str(self.root), json.dumps(check))
            with self.assertRaisesRegex(ValueError, "外部"):
                self.call("package", app=app, source="external")
        self.assertFalse((self.path.parent.parent / "04-deliver").exists())

    def test_ae_scope_uses_real_range_parent_chain_shared_comp_and_dependencies(self):
        layers = self.doc["compositions"]["main"]["layers"]
        layers[1]["parent"] = "anchor"
        layers.extend([dict(id="anchor", type="null", enabled=False),
                       dict(id="early", type="precomp", compId="nested", out=6),
                       dict(id="late", type="precomp", compId="nested", **{"in": 6})])
        self.doc["compositions"]["nested"] = dict(width=320, height=180, duration=6, layers=[
            dict(id="card", type="text", text="标题", fontId="song", **{"in": 1, "out": 5})])
        self.doc["assets"]["raw"]["cameraSync"] = "camera.json"
        self.doc["adjustments"] = [dict(id="look", kind="lut", lut="missing.cube", start=6, end=12)]
        atomic_json(self.path, self.doc)
        self.bind()
        result = self.call("shot", id=self.id)
        self.assertEqual(result["frameRange"], [144, 288])
        self.assertEqual(result["target"]["sourceSeconds"], [10, 16])
        self.assertEqual(result["audio"], ["dialogue", "sound"])
        self.assertEqual(result["adjustments"], ["look"])
        self.assertEqual(result["cameras"], ["raw"])
        self.assertEqual(result["sharedCompositions"], ["nested"])
        self.assertEqual({v["id"] for v in result["layers"]},
                         {"anchor", "late", "card", "second", "title", "caption"})
        self.assertTrue(any("LUT" in v for v in result["missing"]))
        self.assertTrue(any("摄影机" in v for v in result["missing"]))
        self.assertFalse(result["ready"] or result["hostChecked"] or result["exported"])
        self.assertEqual(self.call("shot", useId="late/card")["frameRange"], [168, 264])
        layers[-1]["loop"] = True
        atomic_json(self.path, self.doc)
        with self.assertRaisesRegex(ValueError, "时间重映射"):
            self.call("shot", useId="late/card")

    def test_ae_registered_file_and_actual_adoption_are_independent(self):
        import av
        import numpy as np
        from motionforge.studio.cut_edits import compile_edits

        self.bind()
        movie = self.path.parent / "candidate.mp4"
        with av.open(str(movie), "w") as output:
            stream = output.add_stream("libx264", rate=24)
            stream.width, stream.height = 32, 18
            for n in range(144):
                output.mux(stream.encode(av.VideoFrame.from_ndarray(np.full((18, 32, 3), n, dtype=np.uint8),
                                                                   format="rgb24")))
            output.mux(stream.encode())
        payload = dict(id=self.id, requestId="candidate-1", assetId="v", evidence="local-render-1")
        with self.assertRaisesRegex(ValueError, "已导入"):
            self.call("candidate", **payload)
        self.doc["assets"]["v"] = dict(type="video", src=movie.name, fps=24, duration=6)
        atomic_json(self.path, self.doc)
        original = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, "可用帧不足"):
            self.call("candidate", sourceInFrame=1, **payload)
        registered = self.call("candidate", **payload)
        self.assertEqual(registered["receipt"]["frames"], 144)
        self.assertTrue(self.call("candidate", **payload)["replayed"])
        self.assertEqual(self.path.read_bytes(), original)
        self.assertFalse(self.call("returns", copy=True)["candidates"])
        def readback():
            return self.call("returns", requestId="candidate-1")["candidates"][0]
        staged = readback()
        self.assertFalse(staged["adopted"])
        self.assertEqual(staged["trialEdit"]["target"], "layer:second")
        self.assertEqual(self.path.read_bytes(), original)
        updated, _, changed, _ = compile_edits(self.doc, [staged["trialEdit"]])
        self.assertEqual(changed, ["layer:second"])
        atomic_json(self.path, updated)
        self.assertTrue(readback()["adopted"])
        self.assertEqual(readback()["changed"], [])
        updated["compositions"]["main"]["layers"][1]["mediaStart"] = 1
        atomic_json(self.path, updated)
        self.assertEqual(readback()["state"], "useChanged")
        atomic_json(self.path, self.doc)
        self.assertEqual(readback()["state"], "candidate")
        movie.write_bytes(b"changed")
        self.assertEqual(readback()["state"], "mediaChanged")
        movie.unlink()
        self.assertEqual(readback()["state"], "mediaUnavailable")
