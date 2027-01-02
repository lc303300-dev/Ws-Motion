"""Regression tests for token-efficiency upgrades. No browser or GPU required."""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from motionforge import __main__ as cli
from motionforge.io import atomic_json
from motionforge.schema import read_spec
from motionforge.studio import cut_agent, mcp_server, server
from motionforge.studio.cut_edits import compile_edits, select, summarize

ROOT = Path(__file__).resolve().parents[1]


class TokenEfficiencyTests(unittest.TestCase):
    def setUp(self):
        cache = ROOT / "tasks/_cache"
        cache.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(prefix="tok-", dir=cache)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

        doc = read_spec(server.TASKS / "_template/project/spec.json")
        doc["meta"].update(fps=25, duration=20.0)
        doc["meta"]["renderCanvas"] = {"width": 1920, "height": 1080}
        doc["meta"]["designCanvas"] = {"width": 1920, "height": 1080}
        doc["compositions"]["main"].update(width=1920, height=1080, duration=20.0)
        doc["assets"] = {
            "v1": {"type": "video", "src": "a.mp4", "duration": 30},
            "bgm": {"type": "audio", "src": "m.wav"},
        }
        doc["fonts"] = {"f1": {"family": "Microsoft YaHei"}}
        layers = [
            {
                "id": "intro_bg", "type": "solid", "group": "01_开场/背景",
                "fill": "#112233", "width": 1920, "height": 1080, "in": 0, "out": 4,
            },
            {
                "id": "intro_title", "type": "text", "group": "01_开场/文字",
                "fontId": "f1", "text": "欢迎", "in": 0.5, "out": 4,
                "transform": {"x": 100, "y": 200, "opacity": {"k": [{"t": 0.5, "v": 0}, {"t": 1.0, "v": 100}]}},
            },
            {
                "id": "ungrouped_card", "type": "solid",
                "fill": "#334455", "width": 200, "height": 100, "in": 2, "out": 6,
            },
            {
                "id": "main_vid", "type": "video", "group": "02_主体",
                "assetId": "v1", "in": 4, "out": 10, "mediaStart": 1,
                "grade": {"exposure": 0.2},
            },
        ]
        doc["compositions"]["main"]["layers"] = layers
        doc["audio"] = {"tracks": [{"id": "bg", "assetId": "bgm", "start": 0, "dur": 20, "group": "BGM"}]}
        doc["adjustments"] = [{"id": "look1", "kind": "lut", "start": 4, "end": 10, "lut": "a.cube"}]
        self.doc = doc
        self.spec = self.root / "project/spec.json"
        atomic_json(self.spec, self.doc)

    def _large_doc(self, count=100):
        doc = json.loads(json.dumps(self.doc))
        doc["meta"]["duration"] = 120.0
        doc["compositions"]["main"]["duration"] = 120.0
        doc["compositions"]["main"]["layers"] = [
            {
                "id": f"l{i:03d}", "type": "solid", "group": f"G{i // 25:02d}/sub",
                "fill": "#223344", "width": 100, "height": 100,
                "in": float(i), "out": float(i + 1),
            }
            for i in range(count)
        ]
        return doc

    def test_selectors_summary_and_shift(self):
        # group substring + empty ungrouped
        self.assertEqual([r["key"] for r in select(self.doc, {"group": "01_开场"})],
                         ["layer:intro_bg", "layer:intro_title"])
        self.assertEqual([r["key"] for r in select(self.doc, {"group": ""})],
                         ["layer:ungrouped_card", "fx:look1"])
        # type across layer / audio / fx
        self.assertEqual([r["key"] for r in select(self.doc, {"type": "text"})], ["layer:intro_title"])
        self.assertEqual([r["key"] for r in select(self.doc, {"type": "audio"})], ["audio:bg"])
        self.assertEqual([r["key"] for r in select(self.doc, {"type": "lut"})], ["fx:look1"])
        # range overlap + invalid range
        self.assertEqual([r["key"] for r in select(self.doc, {"range": [4, 5]})],
                         ["layer:ungrouped_card", "layer:main_vid", "audio:bg", "fx:look1"])
        for bad in ([5, 4], [1], [1, 2, 3], [float("nan"), 2]):
            with self.assertRaises(ValueError):
                select(self.doc, {"range": bad})

        # summary accuracy
        s = summarize(self.doc)
        self.assertEqual(s["totalRows"], 6)
        self.assertEqual(s["assetCount"], 2)
        self.assertEqual(s["tracks"]["lut"]["count"], 1)
        self.assertEqual([g["group"] for g in s["groups"]], ["01_开场", "BGM", "(ungrouped)", "02_主体"])
        self.assertEqual(s["groups"][0]["count"], 2)
        self.assertIn("layer:intro_bg", s["groups"][0]["sampleKeys"])

        # shift moves multiple layers and internal keyframes
        updated, _, touched, _ = compile_edits(self.doc, [{"op": "shift", "target": {"group": "01_开场"}, "delta": 1.0}])
        self.assertEqual(set(touched), {"layer:intro_bg", "layer:intro_title"})
        bg = select(updated, "layer:intro_bg")[0]
        title = select(updated, "layer:intro_title")[0]
        self.assertEqual((bg["start"], bg["end"]), (1.0, 5.0))
        # 1.5s is half way between frames 37 and 38 at 25 fps -> snap() rounds to 38/25 = 1.52
        self.assertEqual((title["start"], title["end"]), (1.52, 5.02))
        self.assertEqual([k["t"] for k in title["item"]["transform"]["opacity"]["k"]], [1.52, 2.02])

        # shift overlap rejected on video track
        doc_vid = json.loads(json.dumps(self.doc))
        doc_vid["compositions"]["main"]["layers"].append(
            {"id": "main_vid2", "type": "video", "assetId": "v1", "in": 10, "out": 14, "mediaStart": 5}
        )
        with self.assertRaises(ValueError):
            compile_edits(doc_vid, [{"op": "shift", "target": "layer:main_vid", "delta": 1.0}])

    def test_cut_agent_summary_fields_paging_autocap_and_dryrun(self):
        large = self._large_doc(100)
        large_spec = self.root / "large/project/spec.json"
        atomic_json(large_spec, large)
        (large_spec.parent / "a.cube").write_text(
            "LUT_3D_SIZE 2\n" + "\n".join(
                f"{r} {g} {b}" for b in (0, 1) for g in (0, 1) for r in (0, 1)
            ) + "\n",
            encoding="utf-8",
        )
        routes = {r.path: r.endpoint for r in server.create_app(large_spec).routes if hasattr(r, "endpoint")}

        def call(client, route, data=None, **query):
            if data is None:
                return routes["/api/" + route](**query)
            model = server.Patch if route == "spec/patch" else server.Revision
            return routes["/api/" + route](model(**data))

        with patch.object(cut_agent.Studio, "call", call), patch("motionforge.__main__._port_open", return_value=True):
            def run(action, **params):
                return cut_agent.execute(str(large_spec), {"action": action, **params})

            # summary (100 layers + 1 audio + 1 fx)
            sm = run("inspect", summary=True)
            self.assertEqual(sm["totalRows"], 102)
            self.assertEqual(len(sm["groups"]), 6)
            self.assertNotIn("rows", sm)

            # Counts by default. Fetch bounded rows or request expanded metadata explicitly.
            counts = run("inspect")
            self.assertEqual(sum(counts["tracks"].values()), 102)
            self.assertNotIn("rows", counts)
            self.assertLess(len(json.dumps(counts)), 240)
            capped = run("inspect", fields=["group"])
            self.assertEqual(len(capped["rows"]), 12)
            self.assertEqual(capped["totalRows"], 102)
            self.assertEqual(capped["omittedRows"], 90)
            self.assertEqual(capped["nextOffset"], 12)
            self.assertIn("fingerprint", capped)
            self.assertNotIn("url", capped)
            self.assertIn("url", run("inspect", details=True))
            self.assertEqual(len(run("inspect", full=True)["rows"]), 102)
            self.assertEqual(run("describe", topic="trim")["fields"], "target start end")
            self.assertIn("presets", run("describe", details=True))

            # paging + fields projection
            page = run("inspect", offset=75, limit=10, fields=["group"])
            self.assertEqual(len(page["rows"]), 10)
            self.assertEqual(page["rows"][0]["key"], "layer:l075")
            self.assertEqual(list(page["rows"][0]["item"].keys()), ["group"])

            # invalid fields / paging rejected
            with self.assertRaises(ValueError):
                run("inspect", fields="group")
            with self.assertRaises(ValueError):
                run("inspect", limit=0)
            with self.assertRaises(ValueError):
                run("inspect", offset=-1)

            # compact dryRun includes mutated keys without dumping full object
            dr = run("edit", revision=0, dryRun=True,
                     edits=[{"op": "set", "target": "layer:l000", "values": {"fill": "#abcdef"}}])
            self.assertTrue(dr["dryRun"])
            item = dr["proposed"][0]["item"]
            self.assertEqual(item["fill"], "#abcdef")
            self.assertNotIn("width", item)
            self.assertNotIn("height", item)

            # full dryRun restores complete object
            dr_full = run("edit", revision=0, dryRun=True, full=True,
                          edits=[{"op": "set", "target": "layer:l000", "values": {"fill": "#abcdef"}}])
            self.assertIn("width", dr_full["proposed"][0]["item"])

    def test_offline_spec_cli_and_compact_stdout(self):
        def run_cli(*args):
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli.main(list(args))
            self.assertEqual(rc, 0)
            raw = buf.getvalue().strip()
            self.assertNotIn("\n  ", raw)
            return json.loads(raw)

        # default bare call returns summary (01_开场, BGM, (ungrouped), 02_主体)
        sm = run_cli("spec", str(self.spec))
        self.assertEqual(sm["totalRows"], 6)
        self.assertEqual(len(sm["groups"]), 4)

        # filter by group + fields
        grp = run_cli("spec", str(self.spec), "--group", "01_开场", "--fields", "text,group")
        self.assertEqual(len(grp["rows"]), 2)
        self.assertEqual(grp["rows"][1]["item"], {"group": "01_开场/文字", "text": "欢迎"})

        # filter by range
        rng = run_cli("spec", str(self.spec), "--range", "0", "1.5")
        self.assertEqual([r["key"] for r in rng["rows"]], ["layer:intro_bg", "layer:intro_title", "audio:bg"])

        # exact key + assets
        keyed = run_cli("spec", str(self.spec), "--key", "layer:intro_title", "--assets")
        self.assertEqual(len(keyed["rows"]), 1)
        self.assertIn("v1", keyed["assets"])
        self.assertIn("fonts", keyed)

        # conflicting --key and filter rejected
        err = io.StringIO()
        with patch("sys.stderr", err):
            self.assertEqual(cli.main(["spec", str(self.spec), "--key", "layer:intro_title", "--group", "01_开场"]), 1)
        self.assertIn("--key", err.getvalue())

    def test_windowed_and_capped_contact_sheet(self):
        sheet_doc = read_spec(server.TASKS / "_template/project/spec.json")
        sheet_doc["meta"].update(fps=25, duration=8.0)
        sheet_doc["meta"]["renderCanvas"] = {"width": 1920, "height": 1080}
        sheet_doc["meta"]["designCanvas"] = {"width": 1920, "height": 1080}
        sheet_doc["compositions"]["main"].update(width=1920, height=1080, duration=8.0, layers=[
            {"id": "bg", "type": "solid", "fill": "#112233", "width": 1920, "height": 1080, "in": 0, "out": 8},
            {"id": "box", "type": "solid", "fill": "#ee6622", "width": 400, "height": 300, "in": 2, "out": 6},
        ])
        sheet_spec = self.root / "sheet/project/spec.json"
        atomic_json(sheet_spec, sheet_doc)

        out_capped = self.root / "sheet_capped.jpg"
        res = cli.render_contact_sheet(
            sheet_spec, start=2.0, end=5.0, count=6, columns=3, scale=0.8, max_edge=640, output=out_capped
        )
        self.assertTrue(out_capped.is_file())
        self.assertTrue(all(2.0 - 1e-6 <= t <= 5.0 + 1e-6 for t in res["times"]))
        self.assertLessEqual(max(res["sheetSize"]["width"], res["sheetSize"]["height"]), 640)

        out_uncapped = self.root / "sheet_uncapped.jpg"
        res_full = cli.render_contact_sheet(
            sheet_spec, start=0.0, end=2.0, count=2, columns=2, scale=0.35, max_edge=0, output=out_uncapped
        )
        self.assertGreater(res_full["sheetSize"]["width"], 1200)

        with self.assertRaises(ValueError):
            cli.render_contact_sheet(sheet_spec, start=6.0, end=4.0, output=out_capped)

    def test_visual_delta_scope(self):
        from motionforge.studio.agent_context import save, snapshot
        doc = read_spec(server.TASKS / "_template/project/spec.json")
        doc["meta"].update(fps=25, duration=6.0)
        doc["meta"]["renderCanvas"] = {"width": 640, "height": 360}
        doc["meta"]["designCanvas"] = {"width": 640, "height": 360}
        doc["compositions"]["main"].update(width=640, height=360, duration=6, layers=[
            {"id":"bg", "type":"solid", "fill":"#112233", "width":640, "height":360, "out":6},
            {"id":"box", "type":"solid", "fill":"#EE9988", "width":80, "height":80, "in":2, "out":4}])
        atomic_json(self.spec, doc)
        token = save(self.spec, snapshot(self.spec, doc))
        sheet = cli.render_contact_sheet
        self.assertIsNone(sheet(self.spec, since=token)["output"])
        raw = sheet(self.spec, times=[1,3,5], scale=1, auto_crop=True)
        self.assertEqual(raw["scope"], "baseline")
        self.assertEqual(sheet(self.spec, times=[1,3,5], scale=1, auto_crop=True)["scope"], "identicalSamples")
        doc["compositions"]["main"]["layers"][1]["fill"] = "#11CC99"
        atomic_json(self.spec, doc)
        diff = sheet(self.spec, times=[1,3,5], scale=1, auto_crop=True)
        self.assertEqual(diff["times"], [3])
        self.assertLess(diff["tileSize"]["width"], raw["tileSize"]["width"])
        changed = sheet(self.spec, since=token, region=[0,0,.5,.5], scale=1)
        self.assertEqual(changed["tileSize"], dict(width=320, height=180))
        self.assertTrue(all(2 <= t < 4 for t in changed["times"]))
        with patch.object(cli, "resolve_studio_target", return_value=(self.spec, "sample", self.root)):
            result = mcp_server._call_tool("wsmotion_project_contact_sheet",
                                           dict(project="sample", validate=True, since=token))
            self.assertTrue(result["validation"]["valid"])
            self.assertEqual(result["scope"], "changed")
            self.assertTrue(Path(result["output"]).is_file())
            self.assertEqual(result["times"], changed["times"])
        with self.assertRaises(ValueError):
            sheet(self.spec, region=[0,0,2,1])
        with self.assertRaises(ValueError):
            sheet(self.spec, times=[2], since=token)

    def test_combined_validation_and_sheet(self):
        from motionforge.studio.agent_context import save, snapshot
        doc = read_spec(server.TASKS / "_template/project/spec.json")
        atomic_json(self.spec, doc)
        token = save(self.spec, snapshot(self.spec, doc))
        args = dict(project="demo", validate=True, since=token)
        with patch.object(cli,"resolve_studio_target",return_value=(self.spec,"demo",self.root)):
            result = mcp_server._call_tool("wsmotion_project_contact_sheet", args)
            self.assertTrue(result["validation"]["valid"])
            self.assertIsNone(result["output"])
            self.assertEqual(result["scope"],"noVisualSpecChanges")
            with patch.object(cli,"validate_project",return_value=dict(valid=False, canvasIssues=["odd"])), \
                    patch.object(cli,"render_contact_sheet",side_effect=AssertionError):
                bad = mcp_server._call_tool("wsmotion_project_contact_sheet", args)
                self.assertEqual(bad["validation"]["canvasIssues"],["odd"])
                self.assertIsNone(bad["output"])
        with patch.object(cli,"render_contact_sheet",side_effect=lambda *a,**kw: atomic_json(self.spec, dict(doc, changed=True))):
            with self.assertRaisesRegex(ValueError, "工程已变化"):
                cli.review_sheet(self.spec, validate=True)

    def test_mcp_cold_session_does_not_load_render_stack(self):
        code = """
import sys
from unittest.mock import patch
from motionforge.studio import mcp_server as mcp
assert mcp.advertised_tools()
assert mcp._call_tool("wsmotion_workspace", {"area": "capabilities"})
assert mcp._call_tool("wsmotion_cut", {"project": "test", "request": {"action": "describe", "topic": "edit"}})
with patch.object(mcp.mf_main, "task_projects", return_value={}), patch.object(mcp.mf_main, "_port_open", return_value=False):
    assert mcp.mf_main.resolve_studio_target(for_test=True)
    assert not mcp._call_tool("wsmotion_studio_status", {"details": True})["running"]
print(sorted({"numpy","cv2","skia","av","motionforge.studio.server"}.intersection(sys.modules)))
"""
        result = subprocess.run([sys.executable,"-B","-X","utf8","-c",code], cwd=ROOT,
                                capture_output=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "[]")

    def test_mcp_compact_output_tool_names_and_status_limit(self):
        names = [t["name"] for t in mcp_server.TOOLS]
        self.assertEqual(len(names), 14)
        self.assertEqual(set(names), {
            "wsmotion_review_create", "wsmotion_review_update",
            "wsmotion_review_status", "wsmotion_review_results",
            "wsmotion_cut", "wsmotion_workspace",
            "wsmotion_api_settings_read",
            "wsmotion_api_settings_update",
            "wsmotion_project_validate",
            "wsmotion_project_contact_sheet",
            "wsmotion_studio_start",
            "wsmotion_studio_restart",
            "wsmotion_studio_status",
            "wsmotion_studio_stop",
        })
        sheet_props = next(t for t in mcp_server.TOOLS if t["name"] == "wsmotion_project_contact_sheet")["inputSchema"]["properties"]
        self.assertTrue({"start", "end", "maxEdge"}.issubset(sheet_props.keys()))

        # status limit / projectCount / omittedProjects (bypass reload so patch holds)
        fake_projects = {f"p{i:02d}": Path(f"tasks/p{i:02d}") for i in range(30)}
        with patch.object(mcp_server.mf_main, "task_projects", return_value=fake_projects), \
                patch.object(mcp_server.mf_main, "_port_open", return_value=False):
            self.assertEqual(mcp_server._call_tool("wsmotion_studio_status", {}), {"running": False})
            status_default = mcp_server._call_tool("wsmotion_studio_status", {"details": True})
            self.assertEqual(status_default["projectCount"], 30)
            self.assertEqual(len(status_default["projects"]), 20)
            self.assertEqual(status_default["omittedProjects"], 10)
            status_five = mcp_server._call_tool("wsmotion_studio_status", {"limit": 5})
            self.assertEqual(status_five["projects"], sorted(fake_projects, reverse=True)[:5])
            self.assertEqual(status_five["omittedProjects"], 25)
            status_all = mcp_server._call_tool("wsmotion_studio_status", {"limit": 0})
            self.assertEqual(len(status_all["projects"]), 30)
            self.assertEqual(status_all["omittedProjects"], 0)

        # MCP stdio JSON-RPC response text is compact (no indented newlines)
        req = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                          "params": {"name": "wsmotion_studio_status", "arguments": {"limit": 5}}}) + "\n"
        env = {**os.environ, "PYTHONUTF8": "1"}
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "motionforge.studio.mcp_server"],
            input=req, capture_output=True, text=True, encoding="utf-8", cwd=ROOT, env=env, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        resp = json.loads(proc.stdout.strip())
        text = resp["result"]["content"][0]["text"]
        self.assertNotIn("\n  ", text)
        # A newly updated workstation can have zero production projects.
        status = json.loads(text)
        self.assertEqual(len(status["projects"]), min(status["projectCount"], 5))
        self.assertEqual(status["omittedProjects"], max(0, status["projectCount"] - 5))

    def test_one_call_start_preserves_existing_history(self):
        health = dict(service="motionforge-studio", tasksRoot=str(server.TASKS),
                      initialSpec=str(self.spec), foreground=True, pythonExecutable=str(cli._studio_python()),
                      signature="outdated", canRestart=True)
        state = dict(projectId=".", path=str(self.spec), revision=7)
        validation = dict(valid=True, project=str(self.spec), fontWarnings=[])
        with patch.object(cli, "resolve_studio_target", return_value=(self.spec, ".", server.TASKS)), \
                patch.object(cli, "_port_open", return_value=True), \
                patch.object(cli, "validate_project", return_value=validation), \
                patch.object(cli, "_http_json", side_effect=[(200, health), (200, state)]) as http:
            response = mcp_server._call_tool("wsmotion_studio_start", {})
        self.assertEqual(response, dict(apiReady=True, action="reused", studioOutdated=True,
                                       url="http://127.0.0.1:8765/"))
        self.assertEqual([c.args[0].split("/api/")[1] for c in http.call_args_list], ["health", "project?brief=1"])
        self.assertTrue(all(not c.kwargs for c in http.call_args_list))
        for bad in (dict(revision=0, projectId="other"), dict(state, externalError="invalid"),
                    dict(state, path=str(self.root/"other.json"))):
            with patch.object(cli, "_http_json", return_value=(200, bad)):
                self.assertFalse(cli.studio_ready(dict(response, projectId=".", validation=validation)))

    def test_compact_inventory_and_validation(self):
        rows = {str(i):i for i in range(25)}
        data = cut_agent.paged(dict(sources=rows, cues=list(rows), warnings=["preserve"]), {"offset": 12})
        self.assertEqual(data["page"]["totals"], {"sources":25, "cues":25})
        self.assertEqual(list(data["sources"]), list(rows)[12:24])
        self.assertEqual(data["cues"], list(rows)[12:24])
        self.assertEqual(data["warnings"], ["preserve"])
        self.assertEqual(cut_agent.paged(dict(items=list(rows)), {"details":True})["items"], list(rows))
        validation = dict(valid=False, canvasIssues=["odd"], fontWarnings=[{"missing":"字"}], title="film")
        with patch.object(cli, "resolve_studio_target", return_value=(self.spec, "task", self.root)), \
                patch.object(cli, "validate_project", return_value=validation):
            report = mcp_server._call_tool("wsmotion_project_validate", {})
            self.assertFalse(report["valid"])
            self.assertEqual(report["canvasIssues"], ["odd"])
            self.assertEqual(report["fontWarnings"], validation["fontWarnings"])
            self.assertNotIn("title", report)
            self.assertEqual(mcp_server._call_tool("wsmotion_project_validate", {"details":True})["title"], "film")

    def test_review_pages_preserve_notes_without_history_echo(self):
        from motionforge.studio.cut_brief import review_page
        rounds = [dict(id=str(i), state="received", notes=[dict(text="反馈"*200)],
                       motion=dict(kind="audio", prompt="旧的生成提示"*200), reply="旧答复"*100) for i in range(80)]
        sheet = dict(projectId="film", revision=4, fingerprint="fp", rounds=rounds, notes=[dict(text="本轮修改")])
        page = review_page(sheet, {})
        self.assertLess(len(json.dumps(page, ensure_ascii=False)), 1600)
        self.assertEqual(page["notes"], sheet["notes"])
        self.assertEqual(page["rounds"][0]["id"], "79")
        self.assertEqual(page["page"]["totals"], dict(rounds=80))
        uncertain = [dict(rounds[0], deliveryUncertain=True), *rounds[1:]]
        self.assertEqual(review_page(dict(sheet, rounds=uncertain), {})["uncertainDeliveries"], 1)
        self.assertEqual(review_page(sheet, {"since": page["cursor"]}), {"unchanged":True})
        self.assertIn("notes",review_page(dict(sheet,revision=5), {"since":page["cursor"]}))
        one = review_page(sheet, dict(key="4"))
        self.assertEqual(one["round"]["reply"], rounds[4]["reply"])
        self.assertEqual(one["notes"], rounds[4]["notes"])
        self.assertEqual(review_page(sheet, dict(details=True))["rounds"], rounds)
        with self.assertRaises(ValueError):
            review_page(sheet, dict(key="missing"))

    def test_status_wait_only_repeats_reads_and_stops(self):
        def call(**kwargs):
            return cut_agent.execute("film", kwargs)

        with patch.object(cut_agent, "Studio") as cls, patch.object(cut_agent, "time") as clock:
            clock.monotonic.return_value = 0
            run = cls.return_value.run
            for bad in (True, -1, 31, "5", 0.5):
                with self.assertRaises(ValueError):
                    call(action="exportStatus", job="one",waitSeconds=bad)
            for action, mode in (("storyDraw","manifest"), ("storyDraw","queue"), ("export","")):
                with self.assertRaises(ValueError):
                    call(action=action,mode=mode,waitSeconds=3)
            cls.assert_not_called()
            run.side_effect = [dict(status=s) for s in ("queued","rendering","done")]
            self.assertEqual(call(action="exportStatus",job="one",waitSeconds=5), dict(status="done"))
            self.assertFalse(cls.call_args.kwargs["autostart"])
            self.assertEqual(clock.sleep.call_count,2)
            self.assertTrue(all(c.args[0]["action"]=="exportStatus" for c in run.call_args_list))
            run.side_effect = [dict(handledByStudio=True,running=1), dict(handledByStudio=True,running=1,blocked=1)]
            self.assertEqual(call(action="storyDraw",key="one",mode="status",waitSeconds=5)["blocked"],1)
            self.assertFalse(cls.call_args.kwargs["autostart"])
            clock.monotonic.side_effect = [0, 0, 2]
            run.side_effect = [dict(status="rendering",progress=p) for p in (.1,.2)]
            self.assertEqual(call(action="exportStatus",job="one",waitSeconds=2)["progress"],.2)

    def test_short_error_text(self):
        from pydantic import TypeAdapter, ValidationError
        with self.assertRaises(ValidationError) as err:
            TypeAdapter(list[int]).validate_python(["x"*500]*100)
        self.assertIn("100 validation errors", cli.error_text(err.exception))
        self.assertLess(len(cli.error_text(err.exception)), 500)

    def test_inspire_file_keeps_detail_without_echo(self):
        output = self.root / "search.json"
        data = [{"id":"01", "title":"参考", "timing":"long"*500}]
        with patch("motionforge.knowledge.search", return_value=data), redirect_stdout(io.StringIO()) as buf:
            self.assertEqual(cli.main(["inspire", "--query", "参考", "--json", str(output)]), 0)
        self.assertNotIn("timing", json.loads(buf.getvalue())["matches"][0])
        self.assertEqual(json.loads(output.read_text(encoding="utf-8"))["matches"], data)

    def test_bounded_batch_preview(self):
        doc = self._large_doc(100)
        keys = [f"layer:l{i:03d}" for i in range(100)]
        edits = [dict(op="set", values=dict(fill="#112233"), target=keys)]
        preview = cut_agent.dry_run_preview(doc, edits, keys)
        self.assertEqual(len(preview["proposed"]), 12)
        self.assertEqual(preview["omittedProposed"], 88)
        self.assertEqual(len(cut_agent.dry_run_preview(doc, edits, keys, full=True)["proposed"]), 100)

    def test_prompt_and_skill_hygiene(self):
        agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertLessEqual(len(agents), 1000)
        self.assertIn("wsmotion_studio_start", agents)
        self.assertTrue((ROOT / "AGENT-WORKFLOWS.md").is_file())
        self.assertTrue((ROOT / "knowledge/guides/production-workflow.md").is_file())

        blender_doc = (ROOT / "docs/studio/BLENDER.md").read_text(encoding="utf-8")
        self.assertLessEqual(len(blender_doc), 7500)
        self.assertTrue((ROOT / "knowledge/guides/blender/fab.md").is_file())
        self.assertTrue((ROOT / "knowledge/guides/blender/offline-tools.md").is_file())

        skill_paths = [
            ROOT / ".agents/skills/wsmotion-studio/SKILL.md",
            ROOT / ".agents/plugins/wsmotion/skills/wsmotion-studio/SKILL.md",
            ROOT / "dsh/skills/wsmotion-studio/SKILL.md",
        ]
        texts = [p.read_text(encoding="utf-8") for p in skill_paths]
        self.assertLessEqual(len(texts[0]), 750)
        self.assertEqual(texts[0], texts[1])
        self.assertEqual(texts[0], texts[2])

    def test_motion_primitives_and_offline_edit_cli(self):
        # setMeta syncs main.duration, addLayer/addAudio insert cleanly, clone shifts keyframes
        ops = [
            {"op": "setMeta", "values": {"duration": 24.0}},
            {"op": "addLayer", "index": 0, "layer": {
                "id": "added_bg", "type": "solid", "group": "00_底层",
                "fill": "#000000", "width": 1920, "height": 1080, "in": 0, "out": 24,
            }},
            {"op": "addAudio", "track": {
                "id": "sfx1", "assetId": "bgm", "start": 2, "dur": 4, "group": "SFX",
            }},
            {"op": "clone", "target": "layer:intro_title", "id": "intro_title_2",
             "delta": 2.0, "values": {"text": "第二句"}},
            {"op": "clone", "target": "audio:bg", "id": "bg_2", "values": {"enabled": False}},
            {"op": "clone", "target": "fx:look1", "id": "look2", "delta": 6.0},
        ]
        updated, _, touched, _ = compile_edits(self.doc, ops)
        self.assertEqual(updated["meta"]["duration"], 24.0)
        self.assertEqual(updated["compositions"]["main"]["duration"], 24.0)
        self.assertEqual(updated["compositions"]["main"]["layers"][0]["id"], "added_bg")
        cloned = select(updated, "layer:intro_title_2")[0]
        self.assertEqual(cloned["item"]["text"], "第二句")
        self.assertEqual((cloned["start"], cloned["end"]), (2.52, 6.02))
        self.assertEqual([k["t"] for k in cloned["item"]["transform"]["opacity"]["k"]], [2.52, 3.02])
        self.assertIn("audio:sfx1", touched)
        self.assertIn("audio:bg_2", touched)
        self.assertIn("fx:look2", touched)

        # duplicate ID rejected
        with self.assertRaises(ValueError):
            compile_edits(self.doc, [{"op": "addLayer", "layer": {
                "id": "intro_bg", "type": "solid", "fill": "#111111", "width": 10, "height": 10, "in": 0, "out": 1,
            }}])

        # offline edit CLI: dry-run does not modify file; real write updates atomically
        (self.spec.parent / "a.cube").write_text(
            "LUT_3D_SIZE 2\n" + "\n".join(
                f"{r} {g} {b}" for b in (0, 1) for g in (0, 1) for r in (0, 1)
            ) + "\n",
            encoding="utf-8",
        )
        req_dry = json.dumps([{"op": "set", "target": "layer:intro_bg", "values": {"fill": "#123456"}}])
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["edit", str(self.spec), "--dry-run", "--request", req_dry])
        self.assertEqual(rc, 0)
        dry_res = json.loads(buf.getvalue().strip())
        self.assertTrue(dry_res["dryRun"])
        self.assertEqual(dry_res["proposed"][0]["item"]["fill"], "#123456")
        self.assertEqual(read_spec(self.spec)["compositions"]["main"]["layers"][0]["fill"], "#112233")

        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(["edit", str(self.spec), "--request", req_dry])
        self.assertEqual(rc, 0)
        self.assertEqual(read_spec(self.spec)["compositions"]["main"]["layers"][0]["fill"], "#123456")

        # invalid op fails cleanly without mutating spec
        err = io.StringIO()
        with patch("sys.stderr", err):
            rc = cli.main(["edit", str(self.spec), "--request", json.dumps([{"op": "delete", "target": "layer:missing"}])])
        self.assertEqual(rc, 1)
        self.assertEqual(read_spec(self.spec)["compositions"]["main"]["layers"][0]["fill"], "#123456")

    def test_video_frames_cli(self):
        import av
        import numpy as np

        vid = self.root / "sample.mov"
        with av.open(str(vid), "w") as container:
            stream = container.add_stream("png", rate=10)
            stream.width, stream.height, stream.pix_fmt = 320, 180, "rgb24"
            for i in range(40):
                arr = np.full((180, 320, 3), (i * 6 % 256, 80, 160), dtype=np.uint8)
                frame = av.VideoFrame.from_ndarray(arr, format="rgb24")
                container.mux(stream.encode(frame))
            container.mux(stream.encode())

        out_img = self.root / "frames.jpg"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main([
                "frames", str(vid), "--start", "1.0", "--end", "3.0",
                "--count", "6", "--columns", "3", "--max-edge", "640", "-o", str(out_img),
            ])
        self.assertEqual(rc, 0)
        res = json.loads(buf.getvalue().strip())
        self.assertTrue(out_img.is_file())
        self.assertLessEqual(max(res["sheetSize"]["width"], res["sheetSize"]["height"]), 640)
        self.assertEqual(len(res["times"]), 6)
        self.assertTrue(all(0.9 <= t <= 3.1 for t in res["times"]))

        err = io.StringIO()
        with patch("sys.stderr", err):
            self.assertEqual(cli.main(["frames", str(vid), "--start", "3.0", "--end", "1.0"]), 1)

    def test_handoff_compact_and_inspire_brief_lookup(self):
        from motionforge.handoff import handoff
        from motionforge.knowledge import lookup, search

        tasks = self.root / "tasks"
        task = tasks / "demo"
        (task / "project").mkdir(parents=True)
        atomic_json(task / "task.json", {
            "title": "测试工程",
            "exports": [{"id": f"e{i}"} for i in range(5)],
            "ae_exports": [{"id": f"a{i}"} for i in range(4)],
        })
        atomic_json(task / "project/spec.json", self.doc)
        (task / "00-brief.md").write_text(
            "# 测试工程\n\n## 背景\n" + ("长" * 2000) + "\n\n## 当前接手状态\n只改开场标题节奏。",
            encoding="utf-8",
        )

        from motionforge.handoff import quick_handoff
        quick = quick_handoff("demo", tasks=tasks)
        self.assertIn("只改开场标题节奏", quick["brief"])
        self.assertNotIn("timeline", quick["project"])
        self.assertNotIn("recentHistory", quick)
        full = handoff("demo", tasks)
        compact = handoff("demo", tasks, compact=True)
        self.assertEqual(compact["project"]["tracks"]["video"], 1)
        self.assertEqual(compact["project"]["tracks"]["music"], 1)
        self.assertEqual(compact["project"]["tracks"]["lut"], 1)
        self.assertIn("只改开场标题节奏", compact["brief"])
        self.assertNotIn("长" * 20, compact["brief"])
        self.assertTrue(compact["briefTruncated"])
        self.assertEqual(compact["paths"]["spec"], "project/spec.json")
        self.assertEqual(len(compact["recordedExports"]), 2)
        self.assertEqual(compact["totalExports"], 5)
        self.assertEqual(len(compact["recordedAeExports"]), 2)
        self.assertEqual(compact["totalAeExports"], 4)
        self.assertLess(len(json.dumps(compact, ensure_ascii=False)), len(json.dumps(full, ensure_ascii=False)))

        # inspire brief vs full & lookup by ID
        full_hits = search("文字", 3, brief=False)
        brief_hits = search("文字", 3, brief=True)
        self.assertTrue(full_hits)
        self.assertEqual(len(full_hits), len(brief_hits))
        self.assertLessEqual(
            len(json.dumps(brief_hits, ensure_ascii=False)),
            len(json.dumps(full_hits, ensure_ascii=False)),
        )
        one = lookup(brief_hits[0]["id"])
        self.assertEqual(one["id"], brief_hits[0]["id"])

        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(cli.main(["inspire", "--id", brief_hits[0]["id"]]), 0)
        self.assertEqual(json.loads(buf.getvalue().strip())["match"]["id"], brief_hits[0]["id"])

    def test_blender_grading_sheet_caps_and_fab_cache(self):
        import numpy as np
        from PIL import Image
        from motionforge.blender import fab, review
        from motionforge.grading import workflow

        # Blender review.sheet: 2-tile comparison stays 800x250; 24-tile sheet capped <= 1536
        img_path = self.root / "tile.png"
        Image.new("RGB", (320, 180), "#336699").save(img_path)
        two = self.root / "two.png"
        review.sheet([("A", img_path), ("B", img_path)], two, columns=2)
        with Image.open(two) as im:
            self.assertEqual(im.size, (800, 250))

        many = self.root / "many.png"
        review.sheet([(f"f{i}", img_path) for i in range(24)], many, columns=4)
        with Image.open(many) as im:
            self.assertLessEqual(max(im.size), 1536)

        # Grading workflow.contact: 2-row stays 1200x512; 10-row capped <= 1536
        rgb = np.full((64, 96, 3), 0.5, dtype=np.float32)
        c2 = self.root / "c2.jpg"
        workflow.contact([[("A", rgb), ("B", rgb), ("C", rgb)] for _ in range(2)], c2)
        with Image.open(c2) as im:
            self.assertEqual(im.size, (1200, 512))

        c10 = self.root / "c10.jpg"
        workflow.contact([[("A", rgb), ("B", rgb), ("C", rgb)] for _ in range(10)], c10)
        with Image.open(c10) as im:
            self.assertLessEqual(max(im.size), 1536)

        # fab stage reuses cached index.json instead of rescanning when key hits
        fake_cache = self.root / "fab_cache"
        fake_cache.mkdir()
        lib_dir = self.root / "fab_lib"
        lib_dir.mkdir()
        cached_doc = {
            "libraries": [str(lib_dir)],
            "entries": [{"key": "uid/fbx/mid", "library": str(lib_dir)}],
        }
        atomic_json(fake_cache / "index.json", cached_doc)
        args = type("Args", (), {
            "operation": "stage", "library": lib_dir, "query": "uid/fbx/mid",
            "output": self.root / "out_stage", "variant": None, "lod": None,
        })()
        with patch.object(fab, "CACHE", fake_cache), \
                patch.object(fab, "roots", return_value=[lib_dir]), \
                patch.object(fab, "index", side_effect=AssertionError("should reuse cache")), \
                patch.object(fab, "stage", return_value={"ok": True}) as mock_stage:
            self.assertEqual(fab.command(args), {"ok": True})
            mock_stage.assert_called_once()

    def test_docs_anchors_and_cut_parity(self):
        import re
        from motionforge.handoff import handoff

        # Verify wsmotion-blender SKILL.md byte-for-byte sync across all 3 locations
        b_paths = [
            ROOT / ".agents/skills/wsmotion-blender/SKILL.md",
            ROOT / ".agents/plugins/wsmotion/skills/wsmotion-blender/SKILL.md",
            ROOT / "dsh/skills/wsmotion-blender/SKILL.md",
        ]
        b_texts = [p.read_text(encoding="utf-8") for p in b_paths]
        self.assertEqual(b_texts[0], b_texts[1])
        self.assertEqual(b_texts[0], b_texts[2])

        # Verify zero broken heading anchors across active docs
        def slugify(h):
            s = h.strip().lower()
            s = re.sub(r"[^\w\u4e00-\u9fff -]", "", s)
            return re.sub(r"\s+", "-", s)

        active_docs = [
            ROOT / "AGENTS.md",
            ROOT / "AGENT-WORKFLOWS.md",
            ROOT / "docs/studio/BLENDER.md",
            ROOT / "README.md",
            ROOT / "WINDOWS-DEPLOYMENT.md",
            *sorted((ROOT / "knowledge/guides").rglob("*.md")),
            *sorted((ROOT / ".agents").rglob("SKILL.md")),
            *sorted((ROOT / "dsh").rglob("SKILL.md")),
        ]
        anchor_cache = {}
        link_re = re.compile(r"\[[^\]]*\]\(([^)#]+)#([^)]+)\)")
        broken = []
        for md in active_docs:
            if not md.is_file():
                continue
            txt = md.read_text(encoding="utf-8", errors="ignore")
            for m in link_re.finditer(txt):
                tgt, anc = m.group(1).strip(), m.group(2).strip()
                if tgt.startswith(("http://", "https://")):
                    continue
                resolved = (md.parent / tgt).resolve()
                if not resolved.is_file():
                    continue
                if resolved not in anchor_cache:
                    hs = re.findall(r"^#+\s+(.+)$", resolved.read_text(encoding="utf-8", errors="ignore"), re.M)
                    anchor_cache[resolved] = {slugify(h) for h in hs}
                if slugify(anc) not in anchor_cache[resolved]:
                    broken.append(f"{md.relative_to(ROOT)} -> {tgt}#{anc}")
        self.assertEqual(broken, [])

        # dry_run_preview preserves clone custom values and includes meta on setMeta
        edits = [
            {"op": "setMeta", "values": {"duration": 22.0}},
            {"op": "clone", "target": "layer:intro_bg", "id": "bg_copy", "values": {"fill": "#abcdef"}},
        ]
        updated, _, changed, _ = compile_edits(self.doc, edits)
        preview = cut_agent.dry_run_preview(updated, edits, changed)
        self.assertEqual(preview["meta"]["duration"], 22.0)
        self.assertEqual(preview["proposed"][0]["item"]["fill"], "#abcdef")
        self.assertNotIn("width", preview["proposed"][0]["item"])

        # handoff rejects invalid brief_limit
        with self.assertRaises(ValueError):
            handoff("demo", self.root, brief_limit=0)


if __name__ == "__main__":
    unittest.main()
