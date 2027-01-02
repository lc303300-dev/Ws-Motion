"""The creative entry point is local, advisory, compact and shared across hosts."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from motionforge import __main__, workspace
from motionforge.agent_output import MAX_CHARS, compact
from motionforge.experience import catalog
from motionforge.studio import mcp_server

ROOT = Path(__file__).resolve().parents[1]


class CreativeStart(TestCase):
    def test_start_across_modules(self):
        examples = {
            "请写脚本": "av/use/script", "重排分镜": "av/use/board",
            "从航拍素材里选镜": "av/use/assets", "出图时车灯长得不一样": "av/use/image",
            "把这张照片做成六秒视频": "av/use/video",
            "把这些素材剪成一条短片": "av/use/edit", "这里再快一点": "av-edit/pace",
            "三维建筑漫游": "av/use/space", "文字动效的缓动很僵硬": "av/use/motion",
            "想让3D相机跟拍小车": "av-camera/follow", "镜头停稳再切": "av-camera/timing",
            "字幕排版怎么更好读": "av/use/type", "调色": "av/use/grade",
            "白平衡偏黄": "av-visual/color", "横版改竖版": "av-visual/crop",
            "这段背景音乐抢台词": "av-sound/pause", "音乐怎么选": "av/use/music",
            "脚步拟音": "av-sound/foley", "mix balance": "av/use/audio",
            "camera orbit": "av-camera/arc", "review": "av/use/review",
            "改错别字，另外重新设计运镜": "av-camera/blend",
            "修正错字并重新设计跟拍镜头": "av-camera/follow",
            "把标题改成更吸引人的一句": "av/use/type",
            "重做分镜并导出竖版成片": "av/use/board",
            "rename the file and rethink the pacing": "av-edit/pace",
            "骑车经过走廊，镜头跟着他转弯，别一转就贴到边上": "av-camera/follow",
            "让镜头围着汽车转一圈": "av-camera/arc", "相机慢慢往前靠近": "av-camera/scale",
            "镜头别再晃了": "av-camera/hold", "这几个镜头接得有点跳": "av-edit/continuity",
            "这行字没时间看完": "av/use/type", "最后一句旁白被乐器和音效盖掉": "av-sound/pause",
            "keep the rider in frame": "av-camera/follow", "重做分镜": "av/use/board",
        }
        with patch.object(workspace, "read_spec", side_effect=AssertionError("project access")), \
             patch("motionforge.agent_output.cache_result", side_effect=AssertionError("disk write")), \
             patch("subprocess.Popen", side_effect=AssertionError("external process")), \
             patch("socket.socket.connect", side_effect=AssertionError("network")):
            for cue, expected in examples.items():
                with self.subTest(cue=cue):
                    result = workspace.inspect("guides", path="core", query=cue)
                    advice = result["experience"]
                    self.assertEqual(advice.get("id"), expected)
                    self.assertTrue(advice["optional"])
                    self.assertTrue({"try","avoid","check","tools"} <= advice["data"].keys())
                    self.assertNotIn("obs", advice["data"])
                    self.assertLessEqual(len(advice.get("other", [])), 2)
                    self.assertNotIn("nextOffset", result)
                    direct = workspace.inspect("experience", path="auto", query=cue)
                    direct.pop("cursor")
                    self.assertEqual(direct, advice)

    def test_routine_and_opt_out_do_not_open_the_index(self):
        simple = ["打开 Studio", "导出竖版成片", "把音乐关掉", "请关闭这里的音乐",
                  "把背景音乐压到-6 dB", "字幕字号设为 20", "标题改为“五月”",
                  "只修字幕错别字", "重命名配乐文件", "别用经验库，重新设计运镜",
                  "skip experience for this storyboard", "set music gain to -6 dB", "fix a subtitle typo",
                  "只把标题改成初一", "跟拍"*200+"不想用经验库"+"跟拍"*200,
                  "跳过检索，设计跟拍镜头", "把字幕改成欢迎光临", "不要检索，重写分镜",
                  "change the caption to welcome", "do not search for storyboard references",
                  "只要帮我把音乐调成静音"]
        with patch("motionforge.experience_start.catalog", side_effect=AssertionError("unneeded index")):
            for cue in ["", *simple]:
                with self.subTest(cue=cue):
                    self.assertNotIn("experience", workspace.inspect("guides", path="core", query=cue))
                    if cue:
                        self.assertTrue(workspace.inspect("experience", path="auto", query=cue)["skipped"])
            self.assertNotIn("experience", workspace.inspect("guides", path="core", query="跟拍", offset=1))
            self.assertNotIn("experience", workspace.inspect("guides", path="av/index", query="跟拍"))

    def test_story_requests_follow_the_decision_not_boilerplate(self):
        from motionforge.studio.review_thread import _STAGE_DECISION
        for stage, cue, expected in [
            ("execution", "根据创意脚本写执行脚本，用镜头卡引导多个景别。", "av/use/board"),
            ("prompts", "根据执行脚本写即梦 AI 脚本，按需选用一张镜头卡引导多景别。", "av/use/video"),
            ("prompts", "根据分组文字稿写即梦提示词，字幕和标识留给剪辑。", "av/use/video"),
            ("director", "跟拍时人物别出画", "av-camera/follow"),
            ("director", "av/use/grade", "av/use/grade"),
            ("execution", "继续本轮", "av/use/board"),
        ]:
            with self.subTest(stage=stage, cue=cue):
                response = workspace.creative_advice(cue, default=_STAGE_DECISION[stage])
                self.assertEqual(response["id"], expected)
        self.assertIsNone(workspace.creative_advice("别查经验，按原稿执行", default="av/use/board"))

    def test_budget_and_no_project_text(self):
        for key in catalog(ROOT):
            with self.subTest(key=key):
                result = workspace.inspect("guides", path="core", query=key)
                advice = result["experience"]
                self.assertEqual(advice["id"], key)
                self.assertTrue(advice["data"]["check"])
                self.assertLessEqual(len(compact(advice)), 1050)
                self.assertLessEqual(len(compact(result)), MAX_CHARS)
        result = workspace.inspect("experience", path="auto", query="private filename "*80 + "跟拍")
        self.assertEqual(result["id"], "av-camera/follow")
        self.assertNotIn("private", compact(result))
        result = workspace.inspect("experience", path="auto", query="../../nothing")
        self.assertIsNone(result["data"])
        self.assertEqual(result["fallback"], "experience path=map")
        self.assertIn("follow", result["paths"]["av-camera"].split())

    def test_cli_mcp_and_cursor(self):
        for area, path in [("guides", "core"), ("experience", "auto")]:
            buf = io.StringIO()
            with redirect_stdout(buf):
                self.assertEqual(__main__.main(["workspace", area, "--path", path, "--query", "跟拍"]), 0)
            args = dict(area=area, path=path, query="跟拍")
            result = mcp_server._call_tool("wsmotion_workspace", args)
            self.assertEqual(result, json.loads(buf.getvalue()))
            args["since"] = result["cursor"]
            self.assertEqual(workspace.inspect(**args), {"unchanged":True})
            args["query"] = "脚步拟音"
            self.assertNotEqual(result["cursor"], workspace.inspect(**args)["cursor"])
        alias = workspace.inspect("guides", path=workspace.CORE, query="跟拍")
        self.assertIn("cameraMotion", alias["experience"]["data"]["tools"]["cut"])

    def test_migrated_core_failure_and_recovery(self):
        (ROOT/"outputs").mkdir(exist_ok=True)
        root = Path(self.enterContext(TemporaryDirectory(dir=ROOT/"outputs"))).resolve()
        manuals = root/"knowledge/guides"
        manuals.mkdir(parents=True)
        copyfile(ROOT/"AGENT-WORKFLOWS.md", manuals/"AGENT-WORKFLOWS.md")
        self.enterContext(patch.object(workspace, "ROOT", root))
        args = dict(area="guides", path="core", query="分镜")
        missing = workspace.inspect(**args)
        self.assertTrue(missing["experience"]["unavailable"])
        self.assertIn("100 积分", missing["data"])
        self.assertNotIn(str(root), compact(missing))
        (root/"knowledge/av").mkdir()
        copyfile(ROOT/"knowledge/av/queries.json", root/"knowledge/av/queries.json")
        book = manuals/"av.guide.json"
        book.write_text("{}", encoding="utf-8")
        self.assertTrue(workspace.inspect(**args)["experience"]["unavailable"])
        copyfile(ROOT/"knowledge/guides/av.guide.json", book)
        live = workspace.inspect(**args, since=missing["cursor"])
        self.assertEqual(live["experience"]["id"], "av/use/board")
        records = json.loads(book.read_text(encoding="utf-8"))
        records["use/board"]["check"] = "Another check."
        book.write_text(compact(records), encoding="utf-8")
        changed = workspace.inspect(**args, since=live["cursor"])
        self.assertEqual(changed["experience"]["data"]["check"], "Another check.")
        records["use/board"]["try"] = {"unexpected": True}
        book.write_text(compact(records), encoding="utf-8")
        self.assertTrue(workspace.inspect(**args)["experience"]["unavailable"])

    def test_clients_discover_creative_entry(self):
        for folder in [".agents", ".agents/plugins/wsmotion", "dsh"]:
            skill = ROOT/folder/"skills/wsmotion-studio/SKILL.md"
            text = skill.read_text(encoding="utf-8")
            self.assertIn("path=core", text)
            self.assertIn("query=", text)
            self.assertIn("主动查", text)
        intro = next(t for t in mcp_server.advertised_tools() if t["name"]=="wsmotion_workspace")
        for text in (intro["description"], mcp_server.CREATIVE_START, workspace.guide("core")):
            self.assertIn("path=auto", text)
            self.assertIn("query=", text)
