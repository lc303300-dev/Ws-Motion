"""Text-only installation, cue retrieval and private-to-public handoff."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from motionforge import __main__, workspace
from motionforge.agent_output import compact
from motionforge.experience import BOOKS, catalog, rank
from motionforge.studio.mcp_server import _call_tool
from scripts import reference_study as study
from scripts import experience_release as release

ROOT = Path(__file__).resolve().parents[1]


class Experience(TestCase):
    def setUp(self):
        (ROOT/"outputs").mkdir(exist_ok=True)
        self.root = Path(self.enterContext(TemporaryDirectory(dir=ROOT/"outputs"))).resolve()
        self.guides = self.root/"knowledge/guides"
        self.guides.mkdir(parents=True)
        (self.root/"knowledge/av").mkdir()
        for file in ["av/queries.json",*("guides/"+k+".guide.json" for k in BOOKS)]:
            copyfile(ROOT/"knowledge"/file,self.root/"knowledge"/file)
        self.enterContext(patch.object(workspace,"ROOT",self.root))
        self.enterContext(patch.object(study,"ROOT",self.root))

    def test_text_only(self):
        audit = workspace.inspect("experience",path="verify")
        self.assertEqual((audit["decisions"],audit["examples"],audit["optionalArt"]),(66,81,[]))
        routes = catalog(self.root)
        for route in routes:
            item = workspace.inspect("experience",query=route)
            self.assertEqual(route,item["id"])
            self.assertTrue(item["optional"])
            self.assertEqual(list(item["data"]),["try","avoid","check"])
            self.assertLess(len(compact(item).encode()),1450)
        original = self.guides/"av.guide.json"
        original.write_text('{"index":1,"index":2}',encoding="utf8")
        with self.assertRaises(ValueError):
            workspace.inspect("experience",path="verify")

    def test_questions_and_independence(self):
        samples = {
            "铭牌横屏改竖版别被裁掉":"av-visual/crop", "字幕可读性和字号":"av/use/type",
            "3D 相机路径和机位":"av/use/space", "拟音脚步":"av-sound/foley",
            "人物旁白听不清":"av-sound/pause","谁在同框":"av/presence",
            "quiet opening before first word":"av-sound/voice", "FOLEY contact":"av-sound/foley",
            "reframe to portrait":"av-visual/crop","轴线与对视":"av-visual/axis",
            "机械声开场":"av-sound/trigger","主色与配色":"av-visual/color",
            "低频上升音":"av-sound/swell","空镜后声音延续":"av-sound/bridge",
            "storyboard":"av/use/board","审批错别字之外的审片":"av/use/review"}
        with patch("motionforge.workspace.read_spec",side_effect=AssertionError("no project")):
            for q,k in samples.items():
                with self.subTest(q=q):
                    item = workspace.inspect("experience",query=q)
                    self.assertEqual(item["id"],k)
                    self.assertEqual(item["data"]["check"], workspace.guide(k)["check"])
                    self.assertNotIn("obs",item["data"])
        self.assertIsNone(workspace.inspect("experience",query="螺纹装配公差")["data"])
        self.assertEqual(workspace.inspect("experience",query="机械声开场",offset=1)["id"],"av-sound/opening")
        self.assertFalse(rank("typewriter",{"av/use/type":"type"}))
        with self.assertRaises(ValueError):
            workspace.inspect("experience",path="../../secret")
        with self.assertRaises(ValueError):
            workspace.inspect("experience",query="X"*601)

    def test_natural_questions_and_ambiguous_numbers(self):
        examples=[
            ("改成9:16，左边那个人没了","av-visual/crop"),
            ("换成１６×９","av-visual/crop"),
            ("唇形和声音差两帧","av-sound/sync"),
            ("人说话时背景音乐抢台词","av-sound/pause"),
            ("last syllable gets buried under the score","av-sound/pause"),
            ("这次要从两分钟剪到二十秒","av-edit/recut"),
            ("把这张照片做成六秒视频","av/use/video"),
            ("出图时车灯长得不一样","av/use/image"),
            ("想让人第一眼看见角落里的猫","av-visual/focus"),
            ("远景里说话还像贴在耳边","av/distance"),
            ("水壶的响声能不能接成火车鸣笛","av/sound-bridge"),
            ("画面已经黑了还要留一声吗","av/black"),
        ]
        for question,route in examples:
            with self.subTest(question=question):
                result=workspace.inspect("experience",query=question)
                self.assertEqual(result["id"],route)
        for q in ("打开工作台","启动 Studio","当前版本号","这个开关能走 API 吗","01:16:09","01:09:16"):
            with self.subTest(q=q):
                self.assertIsNone(workspace.inspect("experience",query=q)["data"])
        wrong_scope=workspace.inspect("experience",query="9:16",path="av-sound")
        self.assertIsNone(wrong_scope["data"])

    def test_cli_mcp_cursor(self):
        request = dict(area="experience",query="3D 相机",fields=["check","see"])
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(0,__main__.main(["workspace","experience","--query",request["query"],"--fields","check,see"]))
        reply = _call_tool("wsmotion_workspace",request)
        self.assertEqual(json.loads(out.getvalue()),reply)
        self.assertEqual(_call_tool("wsmotion_workspace",dict(request,since=reply["cursor"])),{"unchanged":True})
        self.assertNotIn("try",reply["data"])
        self.assertIn("try",workspace.inspect("experience",query=request["query"],since=reply["cursor"])["data"])

    def test_readonly_tools_on_demand(self):
        from motionforge.studio.cut_agent import ACTIONS
        from motionforge.experience_tools import links
        self.assertEqual(set(links()),set(catalog(self.root)))
        for key in links():
            result=workspace.inspect("experience",path=key,fields=["tools"])
            route=result["data"]["tools"]
            self.assertTrue(set(route["cut"])<=ACTIONS.keys())
            self.assertTrue(set(route["cut"])<={"riskFrames","cutPlan","referenceMotion","impact","cues",
                                                 "preflight","mixTrial","reuse","cameraMotion"})
            self.assertTrue(set(route["workspace"])<=set(workspace.PROJECT))
            self.assertTrue((ROOT/"knowledge/guides"/(route["guide"]+".md")).is_file())
        previous=workspace.inspect("experience",query="改竖版")
        self.assertNotIn("tools",previous["data"])
        result=workspace.inspect("experience",query="改竖版",fields=["check","tools"],since=previous["cursor"])
        self.assertIn("riskFrames",result["data"]["tools"]["cut"])

    def test_optional_map_is_complete_and_bounded(self):
        result=workspace.inspect("experience")
        self.assertLess(len(compact(result).encode()),2000)
        self.assertEqual(workspace.inspect("experience",since=result["cursor"]),{"unchanged":True})
        routes={group+"/"+key for group,items in result["data"].items() for key in items}
        self.assertEqual(routes,set(catalog(self.root)))
        narrow=workspace.inspect("experience",path="map",fields=["av-sound"])
        self.assertEqual(list(narrow["data"]),["av-sound"])
        self.assertEqual(narrow,_call_tool("wsmotion_workspace",dict(area="experience",path="map",fields=["av-sound"])))
        with self.assertRaises(ValueError):
            workspace.inspect("experience",path="map",fields=["obs"])

    def test_portable_offline_reader(self):
        from zipfile import ZipFile
        (self.root/"motionforge").mkdir()
        for module in release.MODULES:
            rel="motionforge/"+module+".py"
            copyfile(ROOT/rel,self.root/rel)
        (self.guides/"av-private.guide.json").write_text("test",encoding="utf8")
        (self.root/"knowledge/av/source.mp4").write_bytes(b"private")
        built=release.build(root=self.root,art=False)
        self.assertEqual(built,release.build(root=self.root,art=False))
        self.assertEqual(built["version"],workspace.inspect("experience",path="verify")["version"])
        with ZipFile(self.root/built["archive"]) as archive:
            self.assertFalse(any("private" in n or n.endswith((".mp4",".svg")) for n in archive.namelist()))
            self.assertTrue({"read.py","manifest.json"}.issubset(archive.namelist()))
            self.assertLess(built["bytes"],180000)

    def test_stage(self):
        folder = self.root/"outputs/reference-studies/B02"
        source = self.root/"private"
        source.mkdir()
        (source/"private-example.mov").write_bytes(b"test")
        (source/"other.mp4").write_bytes(b"other")
        study.run("scan","B02",str(source))
        with self.assertRaises(ValueError):
            study.run("stage","B02",slug="pilot")
        study.run("freeze","B02")
        row = json.loads((folder/"manifest.json").read_text(encoding="utf8"))["items"][1]
        (folder/"reviews").mkdir()
        path = folder/"reviews"/(row["id"]+".json")
        trial = dict(key="decay",terms="异响 test-cue",when="Action stops",observed="Tail after stop",
                     avoid="Locked speech",check="Listen before and after",**{"try":["Allow a tail"]})
        record = dict(id=row["id"],sha256=row["sha256"],review="approved",raw="not public!",
                      public=dict(id="R082",decisions=[trial]))
        def write():
            path.write_text(json.dumps(record,ensure_ascii=False),encoding="utf8")
        write()
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(0,study.main(["stage","B02","pilot"]))
        result=json.loads(out.getvalue())
        self.assertEqual((result["pending"],result["approved"],result["installed"]),(1,1,False))
        filtered=study.run("stage","B02",slug="part",only=[row["id"]])
        self.assertEqual((filtered["excluded"],filtered["pending"]),(1,0))
        for invalid in ([],["missing"],[row["id"],row["id"]]):
            with self.assertRaisesRegex(ValueError,"only"):
                study.run("stage","B02",slug="part",only=invalid)
        self.assertIsNone(workspace.inspect("experience",query="异响")["data"])
        candidate = folder/result["file"]
        self.assertNotIn(row["sha256"],candidate.read_text(encoding="utf8"))
        self.assertNotIn("not public!", candidate.read_text(encoding="utf8"))
        for bad in ["private-example","preview.mp4","C:/a.mp4",row["sha256"],row["id"]]:
            trial["observed"]=bad
            write()
            with self.assertRaises(ValueError):
                study.run("stage","B02",slug="pilot")
        trial["observed"]="Tail after stop"
        record["sha256"]="0"*64
        write()
        with self.assertRaises(ValueError):
            study.run("stage","B02",slug="pilot")
        copyfile(candidate,self.guides/candidate.name)
        self.assertEqual(workspace.inspect("experience",query="异响")["id"],"av-pack-pilot/decay")
        self.assertEqual(workspace.inspect("experience",path="map")["packs"],["av-pack-pilot"])
        audit=workspace.inspect("experience",path="verify")
        self.assertEqual((audit["extensions"],audit["examples"],audit["decisions"]),(1,82,67))
        for bad in ["R00082","R081","R000","R999999999"]:
            (self.guides/candidate.name).write_text(candidate.read_text(encoding="utf8").replace(
                "R082",bad),encoding="utf8")
            with self.assertRaises(ValueError):
                workspace.inspect("experience",path="verify")
        copyfile(candidate,self.guides/candidate.name)
        self.assertEqual(len(
            [k for k in workspace.guide("av-cases") if k.startswith("R")]),81)
