"""An episode lives in the same project as the edit. Everything here uses a temporary project."""
import subprocess
import unittest
from io import BytesIO
from unittest.mock import Mock, patch
from zipfile import ZipFile

from fastapi import HTTPException

from motionforge.drama import HEADER, BLOCKS
from motionforge.schema import read_spec
from motionforge.studio import drama_api, review_thread, server, story, story_api, story_episode as scripts
from motionforge.studio.cut_agent import Studio, dry_run_preview
from motionforge.studio.cut_edits import compile_edits
from motionforge.workspace import project_data
from tests import test_story as canvas


def table(header, *rows):
    return "\n".join("| " + " | ".join(row) + " |" for row in [header, ["---"]*len(header), *rows])


DIRECTOR = table(scripts.DIRECTOR,
    ["1", "3s", "平视", "全景", "她停在门外", "门外", "风声", "固定", "故意迟疑"],
    ["2", "2秒", "俯拍", "特写", "她收起伞", "门外", "咔哒", "推近", "露出钥匙"],
    ["3", "3", "平视", "近景", "他推门", "门外", "你来了", "固定", "迎接"])
TASK = table(HEADER, ["T01", "1-3", "8s", "SC01", "2", "全景", "否", "—", "3", "3", "通过"])
BREAKDOWN = table(scripts.EXECUTION, ["1", "3s", "SC01", "风声", "门前停住", "T01"],
    ["2", "2", "SC01", "咔哒", "收伞", "T01"], ["3", "3", "SC01", "你来啦", "开门", "T01"])
EXECUTION = BREAKDOWN + "\n\n" + TASK
LINES = "镜头一（0-3秒）：全景@图片1\n镜头二（3-5秒）：特写@图片1\n镜头三（5-8秒）：近景@图片1"
PROMPTS = "===T01===\n" + "\n".join("【"+k+"】\n" + (LINES if k == "镜头" else "雨"*1520 if k == "故事背景"
                   else "轻柔") for k in BLOCKS) + "\n【声音】仅音效"
CARD = dict(kind="character", id="C1", name="叶", tasks=["T01"], assetId="ref")
PUBLISH = {"op":"storyPublish"}
NAME = "第一集"


def draft(stage, text):
    return dict(op="storyDraft", stage=stage, text=text)


def approve(stage, yes=True):
    return dict(op="storyApprove", stage=stage, approved=yes)


def changes(*edits, name=NAME):
    return [dict(e, episode=name) for e in edits]


class ScriptTests(unittest.TestCase):
    def apply(self, *edits, doc=None):
        return compile_edits(doc or canvas.example(), changes(*edits))[0]

    def test_no_forced_order_and_late_revisions(self):
        doc = self.apply(draft("dialogue", "回来了。"), approve("dialogue"), draft("director", DIRECTOR),
                         approve("director"), draft("execution", EXECUTION))
        self.assertNotIn("story", doc)
        self.assertEqual(scripts.index(doc)[0]["states"], dict(dialogue="approved",director="approved",execution="draft"))
        doc = self.apply(draft("dialogue", "回来了！"), doc=doc)
        self.assertEqual(scripts.index(doc)[0]["states"], dict(dialogue="draft",director="changed",execution="changed"))
        doc = self.apply(approve("director"), approve("execution"), doc=doc)
        self.assertEqual(scripts.index(doc)[0]["states"]["execution"], "approved")
        self.assertEqual(self.apply(draft("director", DIRECTOR), doc=doc), doc)
        self.assertEqual(scripts.index(self.apply(approve("director", False), doc=doc))[0]["states"]["director"], "draft")

    def test_visible_plan_assigns_lines_and_keeps_old_clip_order(self):
        src = canvas.example()
        doc = self.apply(draft("director", DIRECTOR), dict(op="storyCard",card=CARD),
                         draft("execution", EXECUTION), PUBLISH, doc=src)
        self.assertEqual(doc["compositions"], src["compositions"])
        view = story.board(doc)
        self.assertEqual([s["layerId"] for s in view], ["one", "two", None])
        group = view[-1]
        self.assertEqual(group["id"], NAME+"/T01")
        self.assertEqual(group["scene"], "SC01")
        self.assertEqual(group["characters"], ["叶"])
        self.assertEqual(group["beats"][1]["purpose"], "露出钥匙")
        self.assertEqual(group["beats"][2]["sound"], "你来啦")
        self.assertIn("俯拍", group["beats"][1]["camera"])
        job, = group["takes"]
        self.assertEqual(job["status"], "pending")
        self.assertEqual(job["refs"][0]["assetId"], "ref")
        self.assertEqual([(s["start"],s["end"]) for s in job["segments"]], [(0,3),(3,5),(5,8)])
        self.assertEqual(self.apply(PUBLISH, doc=doc), doc)
        self.assertTrue(scripts.index(doc)[0]["current"])
        later = self.apply(dict(op="storyRemoveCard",id="C1"), doc=doc)
        self.assertFalse(scripts.index(later)[0]["current"])
        self.assertEqual(later["story"], doc["story"])
        self.assertEqual(later["assets"], doc["assets"])

    def test_preserves_selected_version_and_manual_title(self):
        doc = canvas.example()
        doc["assets"]["a"].update(duration=8)
        doc = self.apply(draft("execution", EXECUTION), PUBLISH, doc=doc)
        key = NAME+"/T01"
        doc = compile_edits(doc, [dict(op="storyShot", id=key, title="自定片名", summary="保留这一句"),
            dict(op="storyResult",taskId=key+"/初稿",assetId="a"),dict(op="storyPick",shot=key,takeId="初稿")])[0]
        doc = self.apply(draft("prompts", PROMPTS), doc=doc)
        with self.assertRaisesRegex(ValueError, "新建批次"):
            self.apply(PUBLISH, doc=doc)
        updated = self.apply(dict(PUBLISH, batch="二稿"), doc=doc)
        shot = story.board(updated)[-1]
        self.assertEqual((shot["title"], shot["summary"]), ("自定片名","保留这一句"))
        self.assertEqual((shot["selected"],shot["takes"][0]["assetId"]), ("初稿","a"))
        self.assertEqual(len(shot["takes"]), 2)
        self.assertEqual(shot["takes"][-1]["segments"][1]["id"], "S002")
        self.assertEqual(updated["compositions"], doc["compositions"])

    def test_partial_and_invalid_tables_are_drafts_not_approximate_timings(self):
        doc = self.apply(draft("execution", TASK), PUBLISH)
        self.assertEqual(story.board(doc)[-1]["takes"][0]["segments"], [])
        for script in ("大纲而已", EXECUTION.replace("2 | SC01", "4 | SC01"),
                       EXECUTION.replace("收伞 | T01", "收伞 | T02"), EXECUTION.replace("1-3","1-4")):
            with self.subTest(script=script[:36]):
                doc = self.apply(draft("execution", script))
                self.assertIn("plan", drama_api.script_info(doc, NAME)["warnings"])
                for op in (approve("execution"), PUBLISH):
                    with self.assertRaises(ValueError):
                        self.apply(op, doc=doc)
        with self.assertRaisesRegex(ValueError, "连续"):
            self.apply(draft("director", DIRECTOR.replace("2 | 2秒", "5 | 2秒")), approve("director"))
        self.assertEqual(scripts.director_rows(DIRECTOR.replace("｜", "|"))[-1]["number"], 3)

    def test_material_validation(self):
        for card in (dict(CARD,assetId="unknown"), dict(CARD,assetId="a"), dict(CARD,kind="voice"),
                     dict(CARD,tasks=["1"]),dict(CARD,tasks=["T01","T01"])):
            with self.assertRaises(ValueError):
                self.apply(dict(op="storyCard",card=card))
        with self.assertRaisesRegex(ValueError,"不存在"):
            self.apply(dict(op="storyCard",card=dict(CARD,tasks=["T02"])),draft("execution",TASK),PUBLISH)
        with self.assertRaises(ValueError):
            self.apply(dict(op="storyRemoveCard",id="no"))
        doc = self.apply(dict(op="storyCard",card=CARD),dict(op="storyCard",card={"id":"C1","name":"小叶"}))
        self.assertEqual(scripts.detail(doc,NAME)["materials"][0]["assetId"],"ref")

    def test_manual_groups_never_fake_prompts_or_execution(self):
        doc = self.apply(draft("director", DIRECTOR), dict(PUBLISH,ends=[2,3]))
        data = drama_api.script_info(doc, NAME)
        self.assertTrue(data["plan"]["manual"])
        self.assertEqual(data["ends"],[2,3])
        self.assertNotIn("execution", data["pages"])
        self.assertEqual([group["seconds"] for group in data["plan"]["groups"]],[5,3])
        left, right = story.board(doc)[-2:]
        self.assertEqual(left["unit"],"T01")
        self.assertEqual(right["takes"][0]["segments"][0],{"id":"S003","title":"他推门","start":0.,"end":3.})
        self.assertFalse(left["takes"][0]["provider"])
        self.assertTrue(scripts.index(doc)[0]["current"])
        for ends in ([], [0,3], [2,2,3], [True,3], [4], [2]):
            with self.assertRaises(ValueError):
                self.apply(draft("director",DIRECTOR),dict(PUBLISH,ends=ends))
        with self.assertRaisesRegex(ValueError,"已有执行脚本"):
            self.apply(draft("director",DIRECTOR),draft("execution",TASK),dict(PUBLISH,ends=[3]))
        with self.assertRaisesRegex(ValueError,"原组"):
            self.apply(dict(PUBLISH,ends=[3]),doc=doc)
        updated=self.apply(draft("director",DIRECTOR.replace("他推门","风吹开门")),doc=doc)
        self.assertFalse(scripts.index(updated)[0]["current"])
        self.assertEqual(story.board(self.apply(PUBLISH,doc=updated))[-1]["title"],"T02 · 风吹开门")

    def test_docx_in_memory(self):
        def word(xml):
            buffer = BytesIO()
            with ZipFile(buffer, "w") as z:
                z.writestr("word/document.xml", xml)
            return drama_api.docx_text(buffer.getvalue())
        self.assertEqual(word('<w:document xmlns:w="word"><w:body><w:p><w:r><w:t>雨</w:t></w:r></w:p>'
                 '<w:tbl><w:tr><w:tc><w:p><w:t>1</w:t></w:p></w:tc><w:tc><w:p><w:t>伞</w:t></w:p>'
                 '</w:tc></w:tr></w:tbl></w:body></w:document>'), "雨\n| 1 | 伞 |")
        with self.assertRaises(drama_api.DefusedXmlException):
            word('<!DOCTYPE body [<!ENTITY test "reject">]><document><body><p>&test;</p></body></document>')


class EpisodeRoutes(unittest.TestCase):
    setUp = canvas.StoryTests.setUp
    stamp = canvas.StoryTests.stamp
    local_request = staticmethod(canvas.StoryTests.local_request)

    def save(self, *edits, dry=False, episode=NAME, stamp=None):
        body = drama_api.ScriptChange(**(stamp or self.stamp()), episode=episode, edits=list(edits), dryRun=dry)
        return self.routes["change_drama"](self.local_request(), "demo", body)

    def drop(self, kind, files, *, stamp=None, truncate=0):
        import asyncio, json
        request = self.local_request()
        request.headers["content-type"] = "application/octet-stream"
        manifest = [dict(name=key, size=len(data)) for key, data in files]
        payload = (json.dumps(manifest, ensure_ascii=False) + "\n").encode() + b"".join(b for _, b in files)

        async def stream():
            for i in range(0, len(payload) - truncate, 17):
                yield payload[i:min(i + 17, len(payload) - truncate)]

        request.stream = stream
        return asyncio.run(self.routes["import_references"](request, "demo", NAME, kind, **(stamp or self.stamp())))

    def test_drag_drop_is_one_history_step_and_keeps_filename_stems(self):
        from PIL import Image
        data = BytesIO()
        Image.new("RGB", (12, 16), "#ff4499").save(data, format="PNG")
        files = [("小叶.正面.v1.PNG", data.getvalue()), ("坏图.jpg", b"broken"),
                 ("配音.wav", b"audio"), ("小叶.正面.v1.PNG", data.getvalue())]
        before = self.stamp()
        result = self.drop("character", files)
        self.assertEqual(result["skipped"], ["坏图.jpg", "配音.wav"])
        self.assertEqual(result["revision"], before["revision"] + 1)
        items = self.routes["get_drama"]("demo", NAME)["episode"]["materials"]
        self.assertEqual(len(set(c["assetId"] for c in items)), 2)
        self.assertEqual([c["name"] for c in items], ["小叶.正面.v1"]*2)
        self.assertEqual(read_spec(self.path)["compositions"], self.doc["compositions"])
        with self.assertRaises(HTTPException) as stale:
            self.drop("character", files, stamp=before)
        self.assertEqual(stale.exception.status_code, 409)
        files = [(str(v), data.getvalue()) for v in ["../test.png", r"C:\test.png"]]
        for payload, cut in [(files, 0), ([("好图.png", data.getvalue())], 1)]:
            with self.assertRaises(HTTPException):
                self.drop("prop", payload, truncate=cut)
        self.assertEqual(len(list((self.path.parent / "assets/imports").glob("*/*"))), 2)
        self.routes["undo"](server.Revision(**self.get()), "demo")
        self.assertEqual(self.stamp()["fingerprint"], before["fingerprint"])

    def test_voice_is_playable_media_not_an_image_job_or_timeline_track(self):
        import wave
        from motionforge.studio import story_materials
        data = BytesIO()
        with wave.open(data, "wb") as output:
            output.setparams((1, 2, 16000, 0, "NONE", "NONE"))
            output.writeframes(b"\x00\x00"*8000)
        result = self.drop("voice", [("小叶.对白.wav", data.getvalue()), ("误拖.png", b"image")])
        self.assertEqual(result["skipped"], ["误拖.png"])
        doc = read_spec(self.path)
        self.assertEqual(doc.get("audio"), self.doc.get("audio"))
        card = scripts.detail(doc, NAME)["materials"][0]
        self.assertEqual(card["name"], "小叶.对白")
        self.assertEqual(doc["assets"][card["assetId"]]["type"], "audio")
        with self.assertRaises(ValueError):
            story_materials.jobs(doc, NAME, [card["id"]], "abc")
        self.save(draft("prompts", "只在这一镜使用 @小叶.对白"))
        store = Mock(document=read_spec(self.path), path=self.path)
        handoff = drama_api.story_handoff.generation
        self.assertFalse(handoff(store, NAME, [])["voices"])
        self.assertEqual(handoff(store, NAME, [card["assetId"]])["voices"], [card["assetId"]])

    def test_changing_a_voice_preserves_the_old_recording_and_blocks_stale_jobs(self):
        import wave
        buf = BytesIO()
        with wave.open(buf, "wb") as out:
            out.setparams((1, 2, 16000, 0, "NONE", "NONE"))
            out.writeframes(b"\x00\x00"*16000)
        self.drop("voice", [("上一版.wav", buf.getvalue()), ("新版.wav", buf.getvalue())])
        a, b = scripts.detail(read_spec(self.path), NAME)["materials"]
        self.save(dict(op="storyCard", card=dict(id=a["id"], tasks=["T01"])), draft("execution", EXECUTION), PUBLISH)
        self.save(dict(op="storyRemoveCard", id=b["id"]),
                  dict(op="storyCard", card=dict(id=a["id"], name="音色", assetId=b["assetId"])))
        ep = self.routes["get_drama"]("demo", NAME)["episode"]
        old, = [r for r in ep["usage"][a["id"]] if r["origin"] == "replaced"]
        self.assertEqual(old["assetId"], a["assetId"])
        ref, = [c for c in self.get()["referenceCards"] if c["assetId"] == a["assetId"]]
        self.assertEqual((ref["kind"], ref["disabled"], ref["replaced"]), ("audio", True, True))
        launch = [dict(op="storyTake", shot=NAME+"/T01", take=dict(id="初稿", status="generating"))]
        with self.assertRaisesRegex(ValueError, "停用"):
            compile_edits(read_spec(self.path), launch)
        self.save(dict(op="storyCard", card=dict(id=a["id"], assetId=a["assetId"])))
        compile_edits(read_spec(self.path), launch)

    def test_isolate_disabled_refs_but_keep_submitted_versions_inspectable(self):
        from motionforge.studio import story_materials
        self.save(dict(op="storyCard", card=CARD), draft("execution", EXECUTION), PUBLISH)
        self.save(draft("prompts", "请用 @叶 做参考"))
        info = self.routes["get_drama"]("demo", NAME)["episode"]
        self.assertEqual({r["origin"] for r in info["usage"]["C1"] if r.get("episode", NAME) == NAME}, {"prompts", "take"})
        self.save(dict(op="storyCard", card={"id":"C1", "disabled":True}))
        after = self.routes["get_drama"]("demo", NAME)["episode"]
        self.assertTrue(after["materials"][0]["disabled"])
        self.assertEqual(after["usage"], info["usage"])
        doc = read_spec(self.path)
        self.assertFalse(scripts.detail(doc, NAME)["materials"])
        self.assertFalse(project_data("drama", self.path, "demo", self.tasks)[NAME]["materials"])
        with self.assertRaises(ValueError):
            story_materials.jobs(doc, NAME, ["C1"], "abc")
        with self.assertRaisesRegex(ValueError, "停用"):
            drama_api.story_handoff.generation(Mock(document=doc, path=self.path), NAME, [])
        take = dict(id="new", status="pending", refs=[dict(assetId="ref")])
        with self.assertRaisesRegex(ValueError, "停用"):
            compile_edits(doc, [dict(op="storyTake", shot=NAME+"/T01", take=take)])
        self.save(dict(op="storyCard", card={"id":"C1", "disabled":False}))
        self.assertEqual(len(scripts.detail(read_spec(self.path), NAME)["materials"]), 1)

    def test_rename_keeps_old_script_links_and_replacement_flags_the_exact_take(self):
        from PIL import Image
        self.save(dict(op="storyCard", card=CARD), draft("execution", EXECUTION), PUBLISH)
        self.save(draft("prompts", "请参考 @叶 的服装"))
        data = BytesIO()
        Image.new("RGB", (16, 10), "#334455").save(data, format="PNG")
        self.drop("prop", [("新造型.png", data.getvalue())])
        other = read_spec(self.path)["drama"][0]["materials"][-1]
        self.save(dict(op="storyRemoveCard", id=other["id"]),
                  dict(op="storyCard", card=dict(id="C1", name="小叶", assetId=other["assetId"])))
        ep = self.routes["get_drama"]("demo", NAME)["episode"]
        usage = ep["usage"]["C1"]
        self.assertIn("prompts", {u["origin"] for u in usage})
        old, = [u for u in usage if u["origin"] == "replaced" and u.get("episode") == NAME]
        self.assertEqual((old["assetId"], old["shot"], old["take"]), ("ref", NAME+"/T01", "初稿"))
        self.assertEqual(ep["pages"]["prompts"]["text"], "请参考 @叶 的服装")
        take = dict(id="new", status="pending", refs=[dict(assetId="ref")])
        with self.assertRaisesRegex(ValueError, "停用"):
            compile_edits(read_spec(self.path), [dict(op="storyTake", shot=NAME+"/T01", take=take)])
        self.save(dict(op="storyCard", card={"id":"C1", "disabled":True}))
        with self.assertRaisesRegex(ValueError, "停用"):
            drama_api.story_handoff.generation(Mock(document=read_spec(self.path), path=self.path), NAME, [])

    def test_ambiguous_script_must_not_pick_a_file_by_upload_order(self):
        self.save(dict(op="storyCard", card=CARD), dict(op="storyCard", card=dict(CARD, id="C2")),
                  draft("prompts", "请参考 @叶 的发型"))
        with self.assertRaisesRegex(ValueError, "同名"):
            drama_api.story_handoff.generation(Mock(document=read_spec(self.path), path=self.path), NAME, [])
        self.save(dict(op="storyCard", card=dict(id="C2", name="叶的背面")))
        from motionforge.studio.story_materials import mentions
        ep = scripts.detail(read_spec(self.path), NAME)
        self.assertEqual(mentions(ep, "@叶的背面 为准", strict=True), {"C2"})
        self.assertEqual(mentions(ep, "＠叶 的手", strict=True), {"C1"})

    def test_version_lock_preview_and_undo(self):
        old = self.stamp()
        cmd = draft("execution", EXECUTION)
        trial = self.save(cmd, PUBLISH, dry=True)
        self.assertEqual(trial["plan"]["shots"], 3)
        self.assertEqual(self.stamp(), old)
        self.assertFalse(self.get()["episodes"])
        self.save(cmd)
        with self.assertRaises(HTTPException) as err:
            self.save(PUBLISH, stamp=old)
        self.assertEqual(err.exception.status_code,409)
        with self.assertRaises(HTTPException):
            self.save(PUBLISH, stamp=dict(self.stamp(), fingerprint="0"*64))
        self.save(PUBLISH)
        self.assertEqual(self.get()["episodes"][0]["groups"], 1)
        self.routes["undo"](server.Revision(**self.get()), "demo")
        self.assertEqual(self.get()["episodes"][0]["groups"], 0)
        self.assertEqual(self.routes["get_drama"]("demo", NAME)["episode"]["plan"]["shots"], 3)
        self.assertEqual(len(self.get()["shots"]), 3)
        self.assertEqual(read_spec(self.path)["compositions"],self.doc["compositions"])

    def test_route_rejects_cross_episode_and_edit_commands(self):
        for edit in (changes(draft("outline","x"))[0], dict(op="storyTake"),dict(op="storyAssemble"),
                     dict(op="storyDraft",stage="xx",text="x"), dict(op="storyDraft",stage="outline",text=[])):
            with self.assertRaises(HTTPException) as err:
                self.save(edit)
            self.assertEqual(err.exception.status_code,422)
        self.assertFalse(self.get()["episodes"])

    def test_append_an_episode_is_explicit_and_does_not_move_existing_cuts(self):
        self.save(draft("director",DIRECTOR),dict(PUBLISH,ends=[3]))
        key=NAME+"/T01"
        def append(flag):
            return self.routes["decide_story"](story_api.Decision(op="storyEpisodeCut",episode=NAME,
                shot="",takeId=None,append=flag,dryRun=True,**self.stamp()),"demo")
        with self.assertRaises(HTTPException):
            append(True)
        doc=read_spec(self.path)
        edits=[dict(op="storyTake",shot=key,take=dict(id="new",assetId="c",trim=dict(start=.4,end=1.6))),
               dict(op="storyPick",shot=key,takeId="new")]
        selected,ops,*_=compile_edits(doc,edits)
        self.routes["edit"](server.Patch(**self.stamp(),operations=ops),"demo")
        with self.assertRaises(HTTPException):
            append(False)
        before=self.stamp()
        trial=append(True)
        self.assertEqual((trial["start"],trial["count"],trial["duration"]),(6,1,7.2))
        self.assertEqual(before,self.stamp())
        self.routes["decide_story"](story_api.Decision(op="storyEpisodeCut",episode=NAME,append=True,
                shot="",takeId=None,dryRun=False,**before),"demo")
        updated=read_spec(self.path)
        layers=updated["compositions"]["main"]["layers"]
        self.assertEqual(layers[:-1],selected["compositions"]["main"]["layers"])
        self.assertEqual(layers[-1]["mediaStart"],.4)
        self.assertEqual(self.get()["shots"][-1]["clip"]["id"],layers[-1]["id"])
        with self.assertRaises(HTTPException):
            append(True)
        self.routes["undo"](server.Revision(**self.get()),"demo")
        self.assertEqual(self.stamp()["fingerprint"],before["fingerprint"])

    def test_agent_reads_one_page_and_gets_link(self):
        self.save(draft("execution", EXECUTION), draft("dialogue", "原稿"))
        self.save(draft("outline","另一集"),episode="第二集")
        state = dict(self.stamp(), spec=read_spec(self.path), projectId="demo", canUndo=True,canRedo=False)
        studio = Mock(state=state,port=8775,key="demo")
        data = Studio.run(studio, dict(action="drama", episode=NAME,stage="dialogue",full=True))
        self.assertIn("production=drama",data["url"])
        self.assertEqual(list(data["episode"]["pages"]), ["dialogue"])
        self.assertEqual(data["total"],1)
        self.assertEqual(Studio.run(studio, dict(action="drama",episode=NAME,stage="groups",full=True))["plan"]["seconds"],8)
        self.assertEqual(set(project_data("drama",self.path,"demo",self.tasks)), {NAME,"第二集"})
        edits=changes(draft("outline","简介"))
        doc, _, changed, _ = compile_edits(state["spec"],edits)
        self.assertEqual([r["name"] for r in dry_run_preview(doc,edits,changed)["drama"]], [NAME])

    @patch.dict("os.environ", CODEX_THREAD_ID="12345678-1234-1234-1234-123456789abc")
    @patch.object(review_thread, "queue_message")
    def test_simple_drama_scopes_generation_to_the_saved_script_and_checked_cards(self, queue):
        review_thread.bind(self.tasks, "demo")
        self.save(draft("novel","她在车站等雨停。"),draft("execution","第 1 段三镜，8 秒。"),
                  dict(op="storyCard",card=dict(CARD,kind="shot")))
        def send(request_id="c",stage="prompts",assets=None):
            consent=drama_api.GenerateConsent(assets=["ref"] if assets is None else assets,
                permission="generate-this-episode-with-quoted-total-at-most-100")
            body=drama_api.ScriptRequest(**self.stamp(),episode=NAME,stage=stage,generate=consent,
              requestId=request_id*32, destination=self.get()["destination"],text="测试，请勿实际生成。")
            return self.routes["send_drama_request"](self.local_request(),"demo",body)
        with self.assertRaisesRegex(HTTPException,"即梦"):
            send()
        self.save(draft("prompts","8 秒，三镜。雨中的车站，按时间顺序呈现。"))
        with self.assertRaises(HTTPException):
            send()
        (self.path.parent/"ref.webp").write_bytes(b"fixture")
        for invalid in [dict(stage="novel"),dict(assets=["ref","ref"]),dict(assets=["a"])]:
            with self.assertRaises(HTTPException):
                send(**invalid)
        queue.assert_not_called()
        self.assertEqual(len(self.get()["episodes"]),1)
        self.assertEqual(self.get()["episodes"][0]["cards"],1)
        receipt=send()["receipt"]
        with self.assertRaises(HTTPException):
            send(request_id="d")
        self.assertEqual(queue.call_count,1)
        self.assertIn("短剧生成",queue.call_args.args[1])
        self.assertNotIn("车站",queue.call_args.args[1])
        info=review_thread.receipt(self.tasks,"demo",receipt)
        self.assertTrue(info["generate"]["requireQuote"])
        self.assertNotIn("experience", info)
        self.assertFalse(info["generate"]["autoPick"])
        self.assertEqual(info["generate"]["maxCredits"],100)
        self.assertEqual(info["generate"]["assets"],["ref"])
        self.assertTrue(self.get()["scriptRequests"][0]["generate"])
        self.assertEqual(len(self.get()["shots"]),3)

    @patch.dict("os.environ", CODEX_THREAD_ID="12345678-1234-1234-1234-123456789abc")
    @patch.object(review_thread, "queue_message")
    def test_request_is_scoped_idempotent_and_separate_from_shot_notes(self, queue):
        review_thread.bind(self.tasks, "demo")
        self.save(draft("outline","屋外下起了雨"))
        def request(**values):
            args=dict(self.stamp(),requestId="a"*32, destination=self.get()["destination"],
                      episode=NAME,stage="director",text="请写分镜，保留伞的动作")
            return self.routes["send_drama_request"](self.local_request(),"demo",drama_api.ScriptRequest(**(args|values)))
        for invalid in (dict(destination="not-bound"),dict(episode="第二集"),dict(revision=-1)):
            with self.assertRaises(HTTPException):
                request(**invalid)
        queue.return_value = "已入队，未能唤醒对话。"
        sent = request()
        self.assertEqual(sent["notice"], queue.return_value)
        receipt = sent["receipt"]
        with self.assertRaises(HTTPException):
            request()
        self.assertEqual(queue.call_count,1)
        self.assertIn("短剧创作",queue.call_args.args[1])
        self.assertNotIn("保留伞",queue.call_args.args[1])
        info = review_thread.receipt(self.tasks,"demo",receipt)
        self.assertEqual(info["skill"],"drama-director-script")
        self.assertEqual(info["experience"]["id"], "av/use/board")
        self.assertEqual((info["episode"],info["stage"]),(NAME,"director"))
        self.assertTrue(self.get()["scriptRequests"][0]["acknowledged"])
        self.save(draft("director",DIRECTOR))
        review_thread.receipt(self.tasks,"demo",receipt,"已保存三镜")
        self.assertEqual(self.get()["scriptRequests"][0]["reply"],"已保存三镜")
        self.assertFalse(self.get()["rounds"])
        queue.side_effect=RuntimeError("未发送")
        with self.assertRaises(HTTPException) as failed:
            request(requestId="b"*32)
        self.assertEqual(failed.exception.status_code, 503)
        self.assertEqual(self.get()["scriptRequests"][-1]["state"],"failed")
        queue.side_effect = subprocess.TimeoutExpired("queue", 5)
        with self.assertRaises(HTTPException) as timeout:
            request(requestId="c"*32)
        self.assertEqual(timeout.exception.status_code, 504)
        self.assertTrue(self.get()["scriptRequests"][-1]["deliveryUncertain"])


    @patch.dict("os.environ", CODEX_THREAD_ID="12345678-1234-1234-1234-123456789abc")
    @patch.object(review_thread, "queue_message")
    def test_builtin_card_images_are_scoped_and_remain_candidates(self, queue):
        import skia
        review_thread.bind(self.tasks,"demo")
        self.save(dict(op="storyCard",card=CARD),dict(op="storyCard",
            card=dict(kind="scene",id="S1",name="车站")),draft("style","写实"))
        def send(ids,request_id="e",stage="materials"):
            body=drama_api.ScriptRequest(**self.stamp(),episode=NAME,stage=stage,
                draw=dict(cards=ids,permission="builtin-images-only"),requestId=request_id*32,
                destination=self.get()["destination"],text="测试资料卡，不要实际生图")
            return self.routes["send_drama_request"](self.local_request(),"demo",body)
        for invalid in (["C1","C1"],["unknown"]):
            with self.assertRaises(HTTPException):
                send(invalid)
        with self.assertRaises(HTTPException):
            send(["C1"],stage="outline")
        item=send(["C1","S1"])["receipt"]
        with self.assertRaises(HTTPException):
            send(["S1"],request_id="f")
        self.assertEqual(queue.call_count,1)
        self.assertIn("短剧资料卡生图",queue.call_args.args[1])
        self.assertNotIn("车站",queue.call_args.args[1])
        note=review_thread.receipt(self.tasks,"demo",item)
        jobs=note["draw"]
        self.assertEqual(jobs[0]["reference"],"ref")
        self.assertEqual(self.get()["scriptRequests"][0]["draw"],["C1","S1"])
        def run(files,key=item,dry=True):
            state=dict(self.stamp(),spec=read_spec(self.path),projectId="demo",canUndo=True,canRedo=False)
            studio=Mock(state=state,port=8775,key="demo",path=self.path)
            def call(path,data=None,**options):
                if path=="review":
                    return self.routes["get_review"]("demo")
                self.assertEqual(path,"spec/patch")
                return self.routes["edit"](server.Patch(**data),"demo")
            studio.call.side_effect=call
            return Studio.run(studio,dict(action="storyFiles",key=key,**self.stamp(),files=files,dryRun=dry))
        files=[]
        for i,job in enumerate(jobs):
            file=self.tasks/f"template-{i}.webp"
            surface=skia.Surface(64,64)
            surface.getCanvas().clear(skia.ColorCYAN if i else skia.ColorBLUE)
            file.write_bytes(bytes(surface.makeImageSnapshot().encodeToData(skia.EncodedImageFormat.kWEBP,90)))
            files.append(dict(taskId=job["taskId"],file=str(file)))
        with self.assertRaisesRegex(ValueError,"回执"):
            run(files,key="bad")
        with self.assertRaises(ValueError):
            run([files[0],files[0]])
        before=self.stamp()
        trial=run(files)
        self.assertEqual(self.stamp(),before)
        results=run(files,dry=False)["results"]
        self.assertEqual(trial["results"],results)
        doc=read_spec(self.path)
        cards=doc["drama"][0]["materials"]
        self.assertEqual([c.get("assetId") for c in cards],["ref",None])
        self.assertEqual(cards[0]["candidates"][0]["assetId"],results[0]["assetId"])
        self.assertEqual(scripts.index(doc)[0]["states"]["style"],"draft")
        self.assertEqual(len(self.get()["shots"]),3)
        before=self.stamp()
        run(files,dry=False)
        self.assertEqual(self.stamp(),before)
        with self.assertRaisesRegex(ValueError,"不能覆盖"):
            run([dict(files[0],file=files[1]["file"])])
        self.save(dict(op="storyCard",card=dict(id="C1",assetId=results[0]["assetId"])))
        doc=read_spec(self.path)
        self.assertEqual(scripts.index(doc)[0]["states"]["style"],"changed")
        self.assertIn("ref",[v["assetId"] for v in doc["drama"][0]["materials"][0]["candidates"]])
