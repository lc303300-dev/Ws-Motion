"""Cross-module Agent output tests. Synthetic projects and mocked integrations only."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from motionforge import __main__ as cli, agent_output as output, workspace
from motionforge.io import atomic_json
from motionforge.studio import mcp_server, server
from motionforge.versions import delivery_for


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        root = server.TASKS / "_cache"
        root.mkdir(exist_ok=True)
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory(dir=root))).resolve()
        self.tasks = self.temp/"tasks"
        self.spec = self.tasks/"demo/project/spec.json"
        self.enterContext(patch.object(server, "TASKS", self.tasks))
        self.enterContext(patch.object(output, "CACHE", self.temp/"results"))
        self.enterContext(patch.dict("os.environ", MOTIONFORGE_RAW="0"))
        keys = [{"t": i, "v":i*3} for i in range(80)]
        self.doc = {"meta":{"title":"演示", "fps":25}, "compositions":{"main":{"layers":[
            {"type":"text", "id":"title", "text":"片头", "transform":{"x":{"k":keys}}},
            {"type":"video", "id":"shot", "grade":{"exposure":0.1}}]}},
            "scenes3d":{"product":{"camera":{"fov":48}, "objects":[{"name":"box","keys":keys}]}},
            "audio":{"tracks":[{"id":"music","gainDb":-5}]},
            "assets":{"bg":{"src":"demo.png"}}, "fonts":{"f":{"family":"Test"}}}
        atomic_json(self.spec,self.doc)

    def command(self,*args):
        with redirect_stdout(io.StringIO()) as buf:
            rc = cli.main(list(args))
        self.assertEqual(rc,0)
        return json.loads(buf.getvalue())

    def test_motion_three_audio_grade_and_projection(self):
        result = self.command("workspace","motion","--project","demo","--path","main/layers/title/transform/x/k",
                              "--offset","4","--limit","2","--fields","v")
        self.assertEqual(result["data"],[{"v":12},{"v":15}])
        self.assertEqual(result["nextOffset"],6)
        for area,path,value in (("three","product/camera/fov",48),("audio","tracks/0/gainDb",-5),
                               ("color","layers/shot/grade/exposure",0.1),("assets","bg/src","demo.png"),
                               ("fonts","f/family","Test")):
            args = dict(area=area,path=path,project="demo")
            result = mcp_server._call_tool("wsmotion_workspace",args)
            self.assertEqual(result["data"],value)
            self.assertEqual(workspace.inspect(**args,since=result["cursor"]),{"unchanged":True})
        self.doc["fonts"]["f"]["family"] = "Next"
        atomic_json(self.spec,self.doc)
        self.assertEqual(workspace.inspect(**args,since=result["cursor"])["data"],"Next")

    def test_project_library_jobs_and_files(self):
        self.assertEqual(workspace.inspect("projects", query="demo")["total"],1)
        task=self.spec.parent.parent
        atomic_json(task/"02-work/music/demo/job.json",{"id":"music","request":{"prompt":"secret"},"status":"done"})
        atomic_json(task/"02-work/video-backgrounds.json",{"shots":{"p01":{
            "status":"needs-credit","minimumCreditCeiling":101,"applied":"unchanged",
            "clearedAutoCamera":True,"transformWarning":"warn","batchBlockedBy":["p02"]}}})
        bg_row = workspace.inspect("backgrounds",project="demo")["data"][0]
        self.assertEqual(bg_row["applied"],"unchanged")
        self.assertTrue(bg_row["clearedAutoCamera"])
        self.assertEqual(bg_row["transformWarning"],"warn")
        self.assertEqual(bg_row["batchBlockedBy"],["p02"])
        atomic_json(task/"02-work/blender/work.json",{})
        atomic_json(delivery_for(self.spec)/"after-effects/manifest.json",{})
        for area in ("deliveries","music","backgrounds","blender"):
            info=workspace.inspect(area,project="demo")
            self.assertEqual(info["total"],1)
            self.assertNotIn("secret",str(info))
        self.assertEqual(workspace.inspect("backgrounds",project="demo")["data"][0]["minimumCreditCeiling"],101)
        with patch("motionforge.studio.grade.load",return_value=({"shots":[{"name":"a"}],"title":"x","assets":{}}, {})):
            self.assertEqual(workspace.inspect("grade",project="demo",path="shots/0/name")["data"],"a")
        self.assertEqual(workspace.inspect("review",project="demo",path="notes")["total"],0)
        self.assertEqual(workspace.inspect("versions",project="demo",path="versions")["total"],1)
        with self.assertRaises(ValueError):
            workspace.inspect("three",project="demo",path="../studio")
        with self.assertRaises(ValueError):
            workspace.inspect("shutdown")

    def test_storage_counts_shared_bytes_once_and_keeps_recovery_separate(self):
        work = self.tasks / "demo/02-work/blender"
        work.mkdir(parents=True)
        (work / "scene.blend").write_bytes(b"scene")
        proxy = self.spec.parent / ".cache/proxy"
        proxy.mkdir(parents=True)
        (proxy / "demo.mp4").write_bytes(b"proxy")
        recovery = self.tasks / ("_deleting-" + "1" * 32)
        recovery.mkdir()
        (recovery / "movie.mov").write_bytes(b"movie")
        os.link(work / "scene.blend", recovery / "linked.blend")
        report = mcp_server._call_tool("wsmotion_workspace", {"area": "storage"})["data"]
        self.assertEqual(report["logicalBytes"] - report["uniqueBytes"], 5)
        self.assertEqual(report["uniqueBytes"], self.spec.stat().st_size + 15)
        for group in ("interruptedDeletion", "sharedFiles", "previewProxies"):
            self.assertEqual(report["groups"][group], 5)
        self.assertEqual((recovery / "movie.mov").read_bytes(), b"movie")

    def test_settings_without_launch(self):
        from motionforge.studio.api_settings import APISettings
        with patch.object(APISettings,"read",return_value={"pool":[dict(id="abc",apiKey="not-public",enabled=False,available=True)]}) as read, \
                patch("motionforge.studio.local_apps.APP_DIR", self.temp), \
                patch("subprocess.run",side_effect=AssertionError):
            data = workspace.inspect("settings",path="pool")["data"][0]
            read.assert_called_once()
            self.assertFalse(workspace.inspect("settings",path="apps")["data"]["codex"])
            (self.temp/"codex").touch()
            self.assertTrue(workspace.inspect("settings",path="apps")["data"]["codex"])
            read.assert_called_once()
            self.assertNotIn("apiKey",data)
            self.assertFalse(data["enabled"])
            self.assertTrue(data["available"])

    def test_large_cli_report_round_trip_and_raw(self):
        payload={"pass":False,"clips":[{"id":i,"status":"ok"} for i in range(400)],
                 "errors":["problem"],"apiKey":"private-value"}
        payload["clips"][-1].update(status="needs-credit",minimumCreditCeiling=175)
        with patch.object(cli,"verify",return_value=payload):
            with redirect_stdout(io.StringIO()) as buf:
                self.assertEqual(cli.main(["verify","clip.mp4","--json",str(self.temp/"full.json")]),1)
            info=json.loads(buf.getvalue())
            self.assertFalse(info["pass"])
            self.assertEqual(info["statuses"]["needs-credit"],1)
            self.assertIn("175",str(info["firstIssues"]))
            self.assertLess(len(buf.getvalue()),1300)
            self.assertEqual(json.loads((self.temp/"full.json").read_text(encoding="utf-8")),payload)
            self.assertNotIn("private-value",str(output.read_result(info["resultId"])))
            result = self.command("workspace","report","--result-id",info["resultId"],"--path","clips/399/status")
            self.assertEqual(result["data"],"needs-credit")
            with redirect_stdout(io.StringIO()) as buf:
                self.assertEqual(cli.main(["--raw","verify","clip.mp4"]),1)
            self.assertEqual(len(json.loads(buf.getvalue())["clips"]),400)
        with self.assertRaises(ValueError):
            output.read_result("../../private")

    def test_disabled_apps_not_advertised(self):
        with patch("motionforge.studio.local_apps.APP_DIR", self.temp/"apps"), \
                patch("shutil.which", side_effect=AssertionError), patch("subprocess.run", side_effect=AssertionError):
            areas = workspace.inspect("areas")
            self.assertFalse(any(areas["apps"].values()))
            self.assertIn("three",areas["project"])
            self.assertNotIn("blender",areas["project"])
            commands = workspace.inspect("commands",limit=50)["data"]
            self.assertEqual(commands[0],"render-3d")
            self.assertIn("cinema", commands)
            self.assertFalse({"live","mj","blender"}.intersection(commands))
            (self.temp/"apps").mkdir(exist_ok=True)
            (self.temp/"apps/blender").touch()
            self.assertIn("blender",workspace.inspect("commands",limit=50)["data"])

    def test_core_and_named_sections(self):
        core = self.command("workspace", "guides", "--path", "core")
        self.assertEqual(core["data"], workspace.guide("AGENT-WORKFLOWS/核心硬约束"))
        self.assertIn("verify:true", core["data"])
        self.assertIn("100 积分", core["data"])
        self.assertIn("微信", core["data"])
        self.assertNotIn("nextOffset", core)
        self.assertEqual(workspace.inspect("guides", path="core", since=core["cursor"]), {"unchanged":True})
        self.assertIn("确认按以上内容修改吗", workspace.guide("AGENT-WORKFLOWS/微信改稿"))
        self.assertEqual(workspace.guide("agent-cut-workspace/精简输出"), workspace.guide("agent-cut-workspace/1"))
        for path in ("agent-cut-workspace/缺少章节", "AGENT-WORKFLOWS/../AGENTS.md"):
            with self.assertRaises(ValueError):
                workspace.guide(path)

    def test_access_combines_actual_switches_and_settings_without_catalog(self):
        service = dict(id="demo", enabled=True, available=False, account="test", apiKey="secret",
                       models=["not-needed"]*800, baseUrl="private")
        pool = [service, dict(id="off", enabled=False, available=True)]
        with patch("motionforge.studio.local_apps.app_permissions", return_value={"blender":False}) as apps, \
                patch("motionforge.studio.api_settings.APISettings.read",return_value=dict(pool=pool)), \
                patch("motionforge.studio.api_settings.APISettings.catalog",side_effect=AssertionError):
            result = self.command("workspace", "settings", "--path", "access", "--limit", "1")
            self.assertEqual(result["nextOffset"], 1)
            self.assertEqual(result["data"], {"apps": {"blender":False},
                "pool":[dict(id="demo", enabled=True, available=False, account="test")]})
            self.assertEqual(workspace.inspect("settings",path="access",limit=1,since=result["cursor"]),
                             {"unchanged": True})
            apps.return_value = {"blender":True}
            self.assertIn("data",workspace.inspect("settings",path="access",limit=1,since=result["cursor"]))
            selected = mcp_server._call_tool("wsmotion_workspace",dict(area="settings",path="access",query="off"))
            self.assertFalse(selected["data"]["pool"][0]["enabled"])
            self.assertEqual(selected["total"], 1)

    def test_discovery_guides_and_receipts(self):
        self.assertIn("data", workspace.inspect("guides",path="production-workflow/0"))
        with self.assertRaises(ValueError):
            workspace.inspect("guides",path="../.env")
        with redirect_stdout(io.StringIO()) as buf:
            self.assertEqual(cli.main(["dreamina-guides","ad","--receipt"]),0)
        token=buf.getvalue().split("=",1)[1].split("]",1)[0]
        self.assertEqual(self.command("dreamina-guides","ad","--if-read",token),{"unchanged":True})
        with redirect_stdout(io.StringIO()) as other:
            self.assertEqual(cli.main(["dreamina-guides","drama","--if-read",token]),0)
        self.assertGreater(len(other.getvalue()),500)

    def test_local_asset_fields_and_offset(self):
        from scripts import index_local_assets as index
        from argparse import Namespace
        args = Namespace(data=".",query=["lamp"],offset=1,limit=1,category="",root="",fields="bytes",json=True)
        rows = [dict(name=str(i),bytes=i,details="large") for i in range(2)]
        with patch.object(index,"search_index",return_value=dict(results=rows)), redirect_stdout(io.StringIO()) as buf:
            self.assertEqual(index.cmd_search(args),0)
        self.assertEqual(json.loads(buf.getvalue())["results"],[dict(name="1",bytes=1)])

    def test_priority_and_validation_receipt(self):
        info = output.alerts([{"error":"bad"}] * 8 + [{"requiresApproval": True,"minimumCreditCeiling":250}])
        self.assertEqual(info["approvalOrBlockedCount"],1)
        self.assertEqual(info["firstIssues"][0]["minimumCreditCeiling"],250)
        result = mcp_server._validation(dict(valid=False,canvasIssues=["wrong dimensions"]*500))
        self.assertFalse(result["valid"])
        self.assertEqual(len(output.read_result(result["resultId"])["canvasIssues"]),500)

    def test_external_never_replayed(self):
        data=json.dumps({"results":list(range(2000)),"password":"private-value"})
        token=output.COMMAND.set("live")
        try:
            with patch("subprocess.run",return_value=subprocess.CompletedProcess([],5,data)) as run, redirect_stdout(io.StringIO()) as buf:
                self.assertEqual(output.external_json(["mock"]),5)
                run.assert_called_once()
                self.assertNotIn("private-value",buf.getvalue())
                self.assertIn("resultId",json.loads(buf.getvalue()))
            self.assertLessEqual(sum(output.progress(i,1000) for i in range(1000)),10)
        finally:
            output.COMMAND.reset(token)
