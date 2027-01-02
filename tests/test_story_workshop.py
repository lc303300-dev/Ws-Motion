"""Batch card plans, source bindings and receipts in an isolated local project."""
import asyncio
import hashlib
import json
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi import HTTPException
from PIL import Image
from pydantic import ValidationError

from motionforge.schema import read_spec
from motionforge.studio import drama_api, review_thread, server, story_workshop as work
from motionforge.studio.cut_agent import Studio
from tests import test_story as canvas
from tests.test_story_drama import NAME, draft
from tests import test_story_drama as script

BUILTIN = "builtin-images-only"
PAID = "wsmedia-dreamina-explicit-paid-max-100"


def card(ident, kind, title, **data):
    return dict(op="storyCard", card=dict(id=ident, kind=kind, name=title, **data))


def png(color):
    buf = BytesIO()
    Image.new("RGB", (32, 18), color).save(buf, "PNG")
    return buf.getvalue()


class WorkshopTests(unittest.TestCase):
    stamp = canvas.StoryTests.stamp
    local_request = staticmethod(canvas.StoryTests.local_request)
    save = script.EpisodeRoutes.save

    def setUp(self):
        canvas.StoryTests.setUp(self)
        Image.new("RGB", (32, 18), "red").save(self.path.parent / "ref.webp")
        self.sample = self.path.parent / "answer.png"
        self.sample.write_bytes(png("peru"))
        env = patch.dict("os.environ", CODEX_THREAD_ID="12345678-1234-1234-1234-123456789abc")
        env.start()
        self.addCleanup(env.stop)
        outbound = patch.object(review_thread, "queue_message")
        self.queue = outbound.start()
        self.addCleanup(outbound.stop)
        review_thread.bind(self.tasks, "demo")
        self.calls = 0

    def data(self):
        return self.routes["get_drama"]("demo", NAME)["episode"]

    def cards(self):
        return {c["id"]: c for c in self.data()["materials"]}

    def send(self, **opts):
        self.calls += 1
        body = drama_api.ScriptRequest(**self.stamp(), episode=NAME, stage=opts.pop("stage", "materials"),
            requestId=f"{self.calls:032x}", destination=self.get()["destination"], text="测试，不提交生成", **opts)
        return self.routes["send_drama_request"](self.local_request(), "demo", body)["receipt"]

    def run_agent(self, action, **options):
        state = dict(self.stamp(), spec=read_spec(self.path), projectId="demo", canUndo=True, canRedo=False)
        studio = Mock(state=state, port=8775, key="demo", path=self.path)

        def route(path, data=None, **opts):
            if path == "review":
                return self.routes["get_review"]("demo")
            self.assertEqual(path, "spec/patch")
            return self.routes["edit"](server.Patch(**data), "demo")
        studio.call.side_effect = route
        return Studio.run(studio, dict(action=action, **options))

    def batch(self, key, **opts):
        return self.run_agent("storyDraw", key=key, **opts)

    def land(self, key, jobs, *, dry=False):
        files = [dict(taskId=j["taskId"], file=str(self.sample)) for j in jobs]
        return self.run_agent("storyFiles", key=key, files=files, dryRun=dry, **self.stamp())

    def drop(self, kind, names, purpose="guide", card_id="", stamp=None):
        request = self.local_request()
        request.headers["content-type"] = "application/octet-stream"
        files = [(name + ".png", png(color)) for name, color in names]
        header = [dict(name=name, size=len(data)) for name, data in files]
        payload = (json.dumps(header, ensure_ascii=False) + "\n").encode() + b"".join(v for _, v in files)

        async def stream():
            for i in range(0, len(payload), 71):
                yield payload[i:i+71]
        request.stream = stream
        return asyncio.run(self.routes["import_references"](request, "demo", NAME, kind,
            **(stamp or self.stamp()), purpose=purpose, card=card_id))

    def test_plan_only_from_script_and_only_in_scope(self):
        self.save(card("x", "character", "小叶", description="已写", assetId="ref"))
        plan = dict(kinds=["character", "scene", "prop", "shot"])
        with self.assertRaises(HTTPException):
            self.send(prepare=plan)
        self.save(draft("novel", "小叶带伞来到站台。"))
        for bad in [dict(stage="novel"), dict(draw=dict(cards=["x"], permission=BUILTIN))]:
            with self.assertRaises(HTTPException):
                self.send(prepare=plan, **bad)
        with self.assertRaises(ValidationError):
            self.send(prepare=dict(kinds=["voice"]))
        key = self.send(prepare=plan)
        with self.assertRaises(HTTPException):
            self.send(prepare=dict(kinds=["shot"]))
        self.assertEqual(self.queue.call_count, 1)
        text = self.queue.call_args.args[1]
        self.assertIn("storyCardPlan", text)
        self.assertNotIn("小叶", text)
        receipt = review_thread.receipt(self.tasks, "demo", key)
        self.assertNotIn("draw", receipt)
        self.assertEqual(receipt["prepare"]["stages"], ["novel"])
        with self.assertRaisesRegex(ValueError, "回执"):
            self.batch(key)
        rows = [
            dict(id="x", name="小叶", kind="character", description="试图改动"),
            dict(id="gate", name="站台", kind="scene", description="暖色"),
            dict(id="umbrella", name="长柄伞", kind="prop"),
            dict(id="entry", name="进站", kind="shot", recipe=dict(links=["gate", "umbrella", "x"]))]
        change = dict(op="storyCardPlan", **plan, scriptHash=receipt["prepare"]["scriptHash"], cards=rows)
        self.assertEqual(self.data()["scriptHash"], change["scriptHash"])
        before = self.stamp()
        self.save(change, dry=True)
        self.assertEqual(self.stamp(), before)
        self.save(change)
        current = self.cards()
        self.assertEqual(list(current), ["x", "gate", "umbrella", "entry"])
        self.assertEqual(current["x"]["description"], "已写")
        self.assertEqual(current["x"]["assetId"], "ref")
        self.assertIsNone(current["gate"]["recipe"].get("imageId"))
        self.assertEqual(self.data()["usage"]["x"][0]["origin"], "shotCard")
        self.assertIn("站台", self.data()["inputWarnings"]["entry"])
        self.assertFalse(self.save(change)["changed"])
        self.save(draft("novel", "改稿"))
        with self.assertRaises(HTTPException):
            self.save(change)
        self.assertEqual(self.queue.call_count, 1)

    def test_plan_cannot_resurrect_select_or_replace_existing_photos(self):
        self.save(draft("novel", "小叶走过站台。"), card("x", "character", "小叶", recipe={"imageId":"ref"}),
                  card("k", "scene", "旧站台", disabled=True))
        plan = dict(op="storyCardPlan", scriptHash=self.data()["scriptHash"], kinds=["character", "scene"])
        base = dict(kind="character", name="小叶", id="x")
        for invalid in [dict(base, id="copy"), dict(base, assetId="ref"), dict(base, name="新名字"),
                        dict(base, kind="shot"), dict(kind="scene", name="旧站台", id="k"),
                        dict(base, disabled=False), dict(base, id="new", name="新", recipe=dict(imageId="a"))]:
            with self.assertRaises(HTTPException):
                self.save(dict(plan, cards=[invalid]))
        self.save(dict(plan, cards=[dict(base, description="浅色衣服", recipe=dict(imageId="missing"))]))
        self.assertEqual(self.cards()["x"]["recipe"]["imageId"], "ref")
        self.assertEqual(self.cards()["x"]["description"], "浅色衣服")
        self.assertTrue(self.cards()["k"]["disabled"])

    def test_multi_drop_matches_names_and_never_selects_a_guide(self):
        self.save(card("p", "character", "叶.正面"), card("q", "character", "雨"))
        before = self.stamp()
        answer = self.drop("character", [("雨","red"), ("叶.正面","green"), ("陈","blue")])
        self.assertEqual(answer["revision"], before["revision"]+1)
        self.assertEqual(answer["added"][:2], ["q", "p"])
        a = self.cards()
        self.assertEqual(a[answer["added"][2]]["name"], "陈")
        self.assertFalse(any(c.get("assetId") for c in a.values()))
        self.assertEqual(len({c["recipe"]["imageId"] for c in a.values()}), 3)
        self.assertEqual(self.drop("character", [("改名","blue")], card_id="p")["added"], ["p"])
        self.assertEqual(self.cards()["p"]["name"], "叶.正面")
        self.assertNotEqual(self.cards()["p"]["recipe"], a["p"]["recipe"])
        stamp = self.stamp()
        for opts in [dict(names=[("雨","green")]), dict(names=[("新","blue"),("新","red")]),
                     dict(names=[("新","blue")], card_id="ghost"), dict(names=[("新","blue")],stamp=before),
                     dict(names=[("错","red")],purpose="style")]:
            with self.assertRaises(HTTPException):
                self.drop("character", **opts)
        self.assertEqual(self.stamp(), stamp)
        self.assertEqual(read_spec(self.path)["compositions"], self.original["compositions"])

    def test_ordered_roles_ratio_and_template(self):
        self.save(card("c", "character", "小叶", assetId="ref"),
                  card("s", "scene", "门外", assetId="ref"), card("o", "prop", "伞", assetId="ref"),
                  card("text", "character", "陈", description="黑色衬衣"),
                  card("shot", "shot", "重逢", recipe=dict(links=["c", "s", "o"])),
                  dict(op="storyLook", shotRatio="3:4"))
        style = self.drop("scene",[("全局风格","yellow")],purpose="style")
        self.assertEqual(style["added"], [self.data()["sceneStyleId"]])
        self.drop("shot",[("构图","blue")],card_id="shot")
        ids = ["c", "s", "o", "shot", "text"]
        key = self.send(draw=dict(cards=ids,permission=BUILTIN,note="共同要求"))
        rows = self.batch(key)["jobs"]
        self.assertEqual([r["ratio"] for r in rows], ["16:9","16:9","1:1","3:4","16:9"])
        self.assertEqual([[v["role"] for v in r["inputs"]] for r in rows],
            [["template","portrait"], ["location","style"], ["object"],
             ["composition","character","scene","prop"], ["template"]])
        self.assertTrue(all("共同要求" in r["prompt"] for r in rows))
        self.assertIn("char_ref", rows[0]["prompt"])
        self.assertIn("黑色衬衣", rows[-1]["prompt"])
        self.assertTrue(all(Path(v["path"]).is_absolute() for r in rows for v in r["inputs"]))
        self.assertEqual(hashlib.sha256(work.TEMPLATE.read_bytes()).hexdigest(), work.TEMPLATE_SHA)
        self.assertEqual(rows[0]["inputs"][0]["sha256"], work.TEMPLATE_SHA)
        with self.assertRaisesRegex(ValueError,"内置生图"):
            self.batch(key,mode="manifest",quotedCredits=10)
        self.assertEqual(self.queue.call_count, 1)

    def test_invalid_references_and_links_never_reach_a_generator(self):
        self.save(card("p","character","人"),card("s","shot","镜头"),card("v","voice","音色"))
        for change in [dict(op="storyLook",sceneStyleId="a"),dict(op="storyLook",shotRatio="unexpected"),
                       dict(op="storyLook"),card("y","character","人2",recipe=dict(links=["p"])),
                       card("c","prop","道具",recipe=dict(imageId="a")),
                       card("z","voice","参考",recipe=dict(imageId="ref"))]:
            with self.assertRaises(HTTPException):
                self.save(change)
        for wrong in [["unknown"],["p","p"],["s"],["v"]]:
            with self.assertRaises(HTTPException):
                self.save(card("other","shot","画面",recipe=dict(links=wrong)))
        self.save(card("other","shot","画面",recipe=dict(links=["p"])))
        with self.assertRaises(HTTPException):
            self.send(draw=dict(cards=["other"],permission=BUILTIN))
        self.save(dict(op="storyCard",card=dict(id="p",assetId="ref",disabled=True)))
        self.assertIn("停用",self.data()["inputWarnings"]["other"])
        for key in ["other","v","p"]:
            with self.assertRaises(HTTPException):
                self.send(draw=dict(cards=[key],permission=BUILTIN))
        self.queue.assert_not_called()

    @patch.object(work, "available", return_value=False)
    def test_paid_service_requires_opt_in_and_actual_whole_batch_quote(self, enabled):
        self.save(card("p","character","小叶"),card("s","scene","车站",assetId="ref"))
        draw = dict(cards=["p","s"],permission=PAID)
        with self.assertRaises(HTTPException):
            self.send(draw=draw)
        self.queue.assert_not_called()
        self.assertEqual(self.routes["card_routes"](), {"wsmedia":False})
        enabled.return_value = True
        key = self.send(draw=draw)
        self.assertEqual(self.batch(key)["route"], "wsmedia")
        self.assertEqual(self.get()["scriptRequests"][-1]["drawRoute"], "wsmedia")
        self.assertIn("quotedCredits", self.queue.call_args.args[1])
        directory = self.path.parent.parent / "02-work/story-batches"
        for quote in [None, "10", True, -1, 100.01, float("nan"), float("inf")]:
            with self.assertRaises(ValueError):
                self.batch(key,mode="manifest",quotedCredits=quote)
        enabled.return_value = False
        with self.assertRaisesRegex(ValueError,"不可用"):
            self.batch(key,mode="manifest",quotedCredits=5)
        self.assertFalse(directory.exists())
        enabled.return_value = True
        before = self.stamp()
        data = self.batch(key,mode="manifest",quotedCredits=100)
        self.assertFalse(data["submitted"])
        self.assertEqual(data["manifest_path"], self.batch(key,mode="manifest",quotedCredits=100)["manifest_path"])
        self.assertEqual(len(list(directory.glob("*.json"))), 1)
        manifest = json.loads(Path(data["manifest_path"]).read_text(encoding="utf-8"))
        self.assertEqual(manifest["image_provider"],"dreamina-image")
        self.assertEqual(manifest["concurrency"],10)
        self.assertEqual([g["id"] for g in manifest["groups"]],data["taskIds"])
        self.assertEqual(manifest["groups"][0]["reference_images"],[str(work.TEMPLATE)])
        self.assertTrue(all(g["candidates"]==1 for g in manifest["groups"]))
        self.assertEqual(self.stamp(), before)
        self.land(key, self.batch(key)["jobs"][:1])
        with self.assertRaisesRegex(ValueError, "已有结果"):
            self.batch(key,mode="manifest",quotedCredits=100)
        self.assertEqual(self.queue.call_count,1)

    def test_partial_return_closed_receipt_and_stale_candidate(self):
        self.save(card("a","character","小叶"),card("b","scene","小站"))
        key = self.send(draw=dict(cards=["a","b"],permission=BUILTIN))
        with patch("motionforge.studio.story_draw.prompt", side_effect=AssertionError), \
                patch("motionforge.studio.story_draw._manifest", side_effect=AssertionError):
            status = self.batch(key,mode="status")
        self.assertEqual(status["pending"], 2)
        self.assertNotIn("jobs", status)
        jobs = self.batch(key)["jobs"]
        before = self.stamp()
        self.land(key,jobs[:1],dry=True)
        self.assertEqual(self.stamp(),before)
        self.land(key,jobs[:1])
        first = self.cards()["a"]["candidates"][0]
        self.assertFalse(self.cards()["a"].get("assetId"))
        self.assertEqual(self.batch(key)["returned"],1)
        self.assertEqual(self.batch(key)["pending"],1)
        self.save(dict(op="storyCard",card=dict(id="a",assetId=first["assetId"])))
        self.assertFalse(self.data()["earlierImages"])
        self.assertIsNone(self.cards()["a"]["recipe"].get("imageId"))
        self.save(dict(op="storyCard",card=dict(id="a",description="改为长发")))
        self.assertEqual(self.data()["earlierImages"], {"a":[first["assetId"]]})
        review_thread.receipt(self.tasks, "demo", key, "只回填了第一张")
        self.assertTrue(self.batch(key,mode="status")["closed"])
        after = self.batch(key)
        self.assertEqual([r["state"] for r in after["jobs"]],["returned","closed"])
        self.assertNotIn("prompt", after["jobs"][1])
        self.assertEqual(self.get()["scriptRequests"][-1]["state"], "received")

    def test_ordered_inputs_held_across_upload_pick_and_retry(self):
        self.save(card("c","character","原卡",assetId="ref"))
        key = self.send(draw=dict(cards=["c"],permission=BUILTIN))
        first = self.batch(key)["jobs"]
        self.land(key,first)
        result = self.cards()["c"]["candidates"][0]
        self.save(dict(op="storyCard",card=dict(id="c",assetId=result["assetId"])))
        self.assertFalse(self.data()["earlierImages"])
        review_thread.receipt(self.tasks, "demo", key, "已返回")
        retry = self.send(draw=dict(cards=["c"],permission=BUILTIN))
        self.assertEqual(self.batch(retry)["jobs"][0]["inputs"],first[0]["inputs"])

    def test_replacing_reference_mid_batch_and_file_change_are_blocked(self):
        self.save(card("x","character","小叶",assetId="ref"),
                  card("s","shot","重逢",recipe=dict(links=["x"])),card("k","scene","小站",assetId="ref"))
        key = self.send(draw=dict(cards=["s","k"],permission=BUILTIN))
        rows = self.batch(key)["jobs"]
        self.drop("scene",[("夜色","blue")],purpose="style")
        result = self.batch(key)
        self.assertEqual(result["blocked"],1)
        self.assertNotIn("inputs",result["jobs"][1])
        with self.assertRaisesRegex(ValueError, "修改"):
            self.land(key,rows)
        self.assertFalse(self.cards()["s"].get("candidates"))
        (self.path.parent / "ref.webp").write_bytes(b"changed in place")
        self.assertIn("原参考文件",self.batch(key)["jobs"][0]["message"])
        with self.assertRaisesRegex(ValueError,"原参考文件"):
            self.land(key,rows[:1])
        self.save(dict(op="storyCard",card=dict(id="x",disabled=True)))
        self.assertEqual(self.batch(key)["blocked"],2)
        self.assertIn("停用",self.batch(key)["jobs"][0]["message"])
        self.assertEqual(self.queue.call_count,1)

    def test_128_rows_paginate_and_return_in_any_order(self):
        keys = [f"char-{n:03d}" for n in range(128)]
        self.save(draft("novel","测试用的群像剧。"))
        self.save(dict(op="storyCardPlan", scriptHash=self.data()["scriptHash"], kinds=["character"],
                       cards=[dict(id=k,kind="character",name=k) for k in keys]))
        key = self.send(draw=dict(cards=keys,permission=BUILTIN))
        first = self.batch(key)
        self.assertEqual(len(first["jobs"]), 10)
        self.assertEqual(first["nextOffset"],10)
        last = self.batch(key,offset=120)
        self.assertEqual(len(last["jobs"]),8)
        self.assertIsNone(last["nextOffset"])
        jobs = self.batch(key,limit=128)["jobs"]
        self.assertEqual([r["card"] for r in jobs],keys)
        self.assertEqual(len({r["taskId"] for r in jobs}),128)
        for bad in [dict(limit=0),dict(offset=-1),dict(limit=129),dict(mode="run")]:
            with self.assertRaises(ValueError):
                self.batch(key,**bad)
        self.land(key,[jobs[-1],jobs[0],jobs[52]])
        self.assertEqual(self.batch(key)["pending"],125)
        stamp = self.stamp()
        self.land(key,[jobs[-1],jobs[0],jobs[52]])
        self.assertEqual(self.stamp(),stamp)
        self.assertEqual(self.cards()[keys[52]]["candidates"][0]["taskId"],jobs[52]["taskId"])
        self.assertEqual(self.queue.call_count,1)

    @patch.object(work, "available", return_value=True)
    def test_wsmedia_collect_matches_job_slots_not_directory_order(self, _):
        from motionforge.studio import story_draw
        self.save(*[card(k,"prop",n) for k,n in zip("abcd",["灯","笔","伞","水杯"])])
        key = self.send(draw=dict(cards=list("abcd"),permission=PAID))
        batch = self.batch(key,mode="manifest",quotedCredits=20)
        job = batch["job"]
        self.assertRegex(job,"^[a-f0-9]{24}$")
        directory = self.tasks / "_cache" / "outputs" / job
        ids = batch["taskIds"]

        def upload(which=job, dry=True, **opts):
            return self.run_agent("storyFiles",key=key,job=which,**self.stamp(),dryRun=dry,**opts)

        with patch.object(story_draw,"OUTPUT_ROOT",directory.parent):
            for wrong in [job+"..", "e"*24, False]:
                with self.assertRaises(ValueError):
                    upload(wrong)
            with self.assertRaisesRegex(ValueError,"只能选一种"):
                upload(files=[])
            self.assertEqual(upload()["waiting"],ids)
            for i in (3,1,0):
                slot = directory / ids[i]
                slot.mkdir(parents=True)
                (slot / f"{ids[i]}-01.png").write_bytes(png(("red","green","blue","yellow")[i]))
                (slot / f"{ids[i]}-02.png").write_bytes(b"wrong slot")
                (slot / "thumbnail.png").write_bytes(b"wrong file")
            self.save(dict(op="storyCard",card=dict(id="b",description="修改要求")))
            stamp = self.stamp()
            preview = upload()
            self.assertEqual(self.stamp(),stamp)
            self.assertEqual(preview["waiting"],[ids[2]])
            self.assertEqual(preview["conflicts"][0]["taskId"],ids[1])
            self.assertEqual([r["card"] for r in preview["results"]],["a","d"])
            live = upload(dry=False)
            self.assertEqual(self.stamp()["revision"],stamp["revision"]+1)
            self.assertEqual(live["results"],preview["results"])
            self.assertFalse(upload(dry=False)["results"])
            self.assertEqual(upload()["alreadyReturned"],[ids[0],ids[-1]])
            self.assertFalse(self.cards()["b"].get("candidates"))
            self.assertFalse(self.cards()["c"].get("candidates"))
            self.assertEqual(self.batch(key)["returned"],2)
            (directory / ids[2]).mkdir()
            (directory / ids[2] / f"{ids[2]}-01.png").write_bytes(png("blue"))
            self.assertEqual(upload(dry=False)["results"][0]["card"],"c")
            self.assertEqual(self.batch(key)["returned"],3)
        self.assertEqual(self.queue.call_count, 1)

    def test_closed_receipt_rejects_late_candidates(self):
        self.save(card("p","prop","伞"))
        key = self.send(draw=dict(cards=["p"],permission=BUILTIN))
        jobs = self.batch(key)["jobs"]
        review_thread.receipt(self.tasks, "demo", key, "本轮停止")
        with self.assertRaisesRegex(ValueError, "已结束"):
            self.land(key,jobs)
        with self.assertRaisesRegex(ValueError, "WsMedia"):
            self.run_agent("storyFiles",key=key,job="a"*24,**self.stamp(),dryRun=False)
        self.assertFalse(self.cards()["p"].get("candidates"))
