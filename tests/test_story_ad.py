"""Advertising is script-led. A reference picture, a cut, and a generation unit are independent."""
import asyncio
import json
import unittest
from copy import deepcopy

from fastapi import HTTPException

from motionforge.schema import Project
from motionforge.studio import drama_api, review_thread, server, story, story_ad, story_ad_import, story_episode as scripts
from motionforge.studio.cut_edits import compile_edits
from motionforge.workspace import project_data
from tests import test_story as canvas
from tests import test_story_drama as drama
from tests import test_story_workshop as workshop

NAME = "夏日样片"
PERMISSION = "generate-this-episode-with-quoted-total-at-most-100"


def row(code, title="窗边", frames=45, refs=(), mode="video", **fields):
    return dict(code=code, title=title, frames=frames, refs=list(refs), mode=mode, **fields)


def plan(**values):
    return dict(op="storyAd", **values)


def card(key, kind, label, **fields):
    return dict(op="storyCard", card=dict(id=key, kind=kind, name=label, **fields))


def apply(doc, *edits):
    return compile_edits(doc, [dict(edit, episode=NAME) for edit in edits])[0]


def package():
    return dict(fps=60, frames=240, width=1440, height=1920, notes=["片尾字后加"], rows=[
        dict(n="02", t="推门", start=0, end=63, refs=["图/窗.jpg"], actor="角色/演员.jpg", prompt="广角转中景"),
        dict(n="04", t="侧面", start=63, end=122, refs=["图/窗.jpg"], kind="衔接动作", prompt="切手部"),
        dict(n="13A", t="水滴", start=122, end=200, kind="图生视频", prompt="跟随水滴"),
        dict(n="18B", t="局部", start=200, end=225, kind="局部剪辑", refs=["图/窗.jpg"]),
        dict(n="20", t="片尾", start=225, end=240, kind="后期黑场")])


class AdScripts(unittest.TestCase):
    def setUp(self):
        self.doc = canvas.example()
        self.doc["assets"].update(
            other=dict(type="image", src="other.png"), glass=dict(type="image", src="glass.jpeg"))
        self.doc["compositions"]["main"]["layers"] = []
        self.doc = apply(self.doc, plan(fps=60, shotRatio="3:4"),
                         drama.draft("brief", "先由门把手切到窗外。"),
                         card("source", "reference", "原图", assetId="ref"),
                         card("glass", "prop", "杯子", assetId="glass"),
                         card("actor", "character", "演员", assetId="other"))

    def test_one_image_can_guide_many_shots_and_multiple_groups(self):
        rows = [row("02", refs=["guide"]), row("04", mode="bridge"), row("13A", mode="bridge"),
                row("18B", refs=["guide"]), row("20", refs=["source","actor"])]
        d = apply(self.doc, card("guide", "shot", "窗前", recipe=dict(links=["source","actor"]), assetId="glass"),
                  plan(rows=rows, prompts={"02":"按远、中、近切换。", "18B":"转身","20":"@原图 的自然光，@演员 转身。"}), drama.PUBLISH)
        ep = scripts.find_episode(d, NAME)
        view = story_ad.preview(ep)
        self.assertEqual((view["shots"], view["videos"], view["frames"]), (5,3,225))
        self.assertEqual([g["unit"] for g in view["groups"]], ["02","18B","20"])
        self.assertEqual(view["groups"][0]["cards"], ["guide"])
        job = story_ad.generation(ep, ["02","18B"], ["glass"])
        self.assertEqual([item["refs"] for item in job["shots"]], [["glass"],["glass"]])
        self.assertEqual([s["id"] for s in d["story"][0]["takes"][0]["segments"]], ["02","04","13A"])
        self.assertEqual(story_ad.generation(ep, ["20"], ["ref","other"])["shots"][0]["code"], "20")
        self.assertRaises(ValueError, story_ad.generation, ep, ["04"], [])
        self.assertRaises(ValueError, story_ad.generation, ep, ["20"], ["other","ref"])
        self.assertRaises(ValueError, story_ad.generation, ep, ["02"], ["glass","other"])
        self.assertEqual(len(d["compositions"]["main"]["layers"]),0)
        self.assertTrue(scripts.index(d)[0]["current"])

    def test_choosing_to_make_one_card_is_scoped_and_preserves_the_recipe(self):
        rows = [row("01", refs=["source"], action="透过杯子看海"), row("02", refs=["glass","actor"], mode="bridge"),
                row("03", refs=["actor","source"])]
        d = apply(self.doc, plan(rows=rows), plan(createShots=["01"]))
        ep = scripts.find_episode(d, NAME)
        c = ep["materials"][-1]
        self.assertEqual((c["kind"],c["description"]),("shot","透过杯子看海"))
        self.assertEqual(c["recipe"]["links"],["source","glass","actor"])
        self.assertEqual([r["refs"] for r in ep["ad"]["rows"]], [[c["id"]],[],["actor","source"]])
        self.assertEqual(len(apply(d,plan(createShots=["01"]))["drama"][0]["materials"]),4)
        self.assertRaises(ValueError, apply, d, plan(createShots=["02"]))
        self.assertRaises(ValueError, apply, d, plan(createShots=True))

    def test_reorder_keeps_codes_and_does_not_reuse_a_finished_take(self):
        rows = [row("02", refs=["source"]),row("04", refs=["glass"])]
        d = apply(self.doc, plan(rows=rows, prompts={"02":"推近", "04":"拉出"}), drama.PUBLISH)
        task = d["story"][0]["takes"][0]
        task.update(assetId="a",status="ready",submitId="order-2")
        d["story"][0]["selected"] = task["id"]
        d = apply(d,plan(rows=rows[::-1]),drama.PUBLISH)
        self.assertEqual([s["unit"] for s in d["story"]],["04","02"])
        self.assertEqual(d["story"][1]["selected"],"初稿")
        self.assertEqual(d["story"][1]["takes"][0]["prompt"],"推近")
        self.assertRaises(ValueError, apply, d, plan(rows=rows[1:]),drama.PUBLISH)
        self.assertRaises(ValueError, apply, d, plan(prompts={"02":"改成逆光"}), drama.PUBLISH)
        d = apply(d,plan(prompts={"02":"改成逆光"}), dict(op="storyPublish",batch="第二轮"))
        self.assertEqual([t["prompt"] for t in d["story"][1]["takes"]],["推近","改成逆光"])

    def test_preflight_requires_explicit_image_mentions(self):
        for prompt in ("图一靠近图二", "@原图 靠近镜头", "@原图 @演员 @错图"):
            d = apply(self.doc,plan(rows=[row("A",refs=["source","actor"])],prompts={"A":prompt}))
            with self.assertRaisesRegex(ValueError, "@"):
                story_ad.generation(scripts.find_episode(d, NAME), ["A"], ["ref","other"])

    def test_unusable_references_and_stale_links(self):
        d = apply(self.doc,plan(rows=[row("A"),row("B",refs=["source"])],
                                prompts={"A":"@杯子 @原图 @演员 @杯子","B":"沿海面"}))
        ep = scripts.find_episode(d, NAME)
        self.assertEqual(story_ad.preview(ep)["groups"][0]["cards"],["glass","source","actor"])
        d = apply(d, dict(op="storyCard",card=dict(id="source",assetId="other")))
        self.assertTrue(all(g["stale"] for g in story_ad.preview(scripts.find_episode(d,NAME))["groups"]))
        d = apply(d,plan(prompts={"B":"沿海面"}))
        ep = scripts.find_episode(d,NAME)
        self.assertRaises(ValueError, story_ad.generation, ep, ["A"],["glass","other"])
        self.assertEqual(story_ad.generation(ep,["B"],["other"])["assets"],["other"])
        d = apply(d,dict(op="storyCard",card=dict(id="source",disabled=True)))
        self.assertTrue(story_ad.preview(scripts.find_episode(d,NAME))["groups"][1]["missing"])
        self.assertRaises(ValueError,apply,d,drama.PUBLISH)
        self.assertRaises(ValueError,apply,d,dict(op="storyRemoveCard",id="source"))

    def test_reference_video_is_only_for_analysis(self):
        d=apply(self.doc,card("sample","reference","参考片",assetId="a",medium="video"),
                drama.draft("brief","看 @参考片 的速度"),plan(rows=[row("02")],prompts={"02":"@参考片 "}))
        self.assertRaises(ValueError,apply,d,plan(rows=[row("02",refs=["sample"])]))
        self.assertRaises(ValueError,apply,d,drama.PUBLISH)
        self.assertRaises(ValueError,apply,d,card("k","shot","封面",recipe=dict(links=["sample"])))
        self.assertRaises(ValueError,apply,d,card("q","voice","台词"))

    def test_invalid_order_does_not_change_the_project(self):
        before=deepcopy(self.doc)
        for rows in ([row("x",mode="bridge")],[row("A"),row("a")],
                     [row("1",mode="black"),row("2",mode="bridge")],
                     [row("1",frames=0)], [row("1",refs=["gone"])],
                     [row("1"),*[row(str(n),mode="bridge") for n in range(2,7)]]):
            with self.subTest(rows=rows):self.assertRaises(ValueError,apply,self.doc,plan(rows=rows))
        self.assertEqual(before,self.doc)

    def test_post_segments_assemble_to_exact_cumulative_time(self):
        rows = [row("01", frames=41,refs=["source"],mode="edit"),row("02",frames=41,mode="black"),
                row("04",frames=41,refs=["glass"],mode="edit")]
        d=apply(self.doc,plan(rows=rows),drama.PUBLISH)
        self.assertEqual(d["story"][1]["takes"],[])
        for i in (0,2):
            s=d["story"][i]
            s["selected"]=s["takes"][0]["id"]
        self.assertTrue(story.can_assemble(d))
        assembled=compile_edits(d,[dict(op="storyEpisodeCut",episode=NAME)])[0]
        layers=assembled["compositions"]["main"]["layers"]
        self.assertEqual([v["type"] for v in layers],["image","solid","image"])
        self.assertEqual([round(v["out"]*25) for v in layers],[17,34,51])
        self.assertEqual(layers[1]["fill"],"#000000")
        self.assertEqual(assembled["meta"]["duration"],51/25)
        self.assertFalse(story.can_assemble(assembled))
        Project.model_validate(assembled)

    def test_video_trim_overrides_planned_length_and_short_video_needs_attention(self):
        d=apply(self.doc,plan(rows=[row("1",frames=240)]),drama.PUBLISH)
        s=d["story"][0]
        s["takes"][0].update(status="ready",assetId="a",segments=[])
        s["selected"]="初稿"
        self.assertRaises(ValueError,compile_edits,d,[dict(op="storyAssemble")])
        s["takes"][0]["trim"]=dict(start=.2,end=1.8)
        d=compile_edits(d,[dict(op="storyAssemble")])[0]
        self.assertEqual(d["meta"]["duration"],1.6)
        self.assertEqual(d["compositions"]["main"]["layers"][0]["mediaStart"],.2)


class PackageTests(unittest.TestCase):
    def test_import_real_formats_and_no_path_access(self):
        parsed=story_ad_import.parse(json.dumps(package()),25)
        self.assertEqual((parsed["frames"],parsed["plan"]["shotRatio"],parsed["plan"]["fps"]),(240,"3:4",60))
        self.assertEqual(parsed["plan"]["prompts"]["02"],"广角转中景\n切手部")
        self.assertEqual([c["kind"] for c in parsed["files"]],["shot","character"])
        d=canvas.example()
        story_ad_import.attach(d,NAME,parsed,{})
        ep=scripts.find_episode(d,NAME)
        self.assertEqual(len(story_ad.preview(ep)["groups"]),4)
        self.assertEqual(len(story_ad.preview(ep)["groups"][0]["missing"]),2)
        self.assertRaises(ValueError,story_ad_import.attach,d,NAME,parsed,{})
        for path in ("../图.png","%2e%2e/图.png","D:\\图.png","/图.png","https://host/图.png","\\\\host\\图.png","隐藏.txt"):
            data=package()
            data["rows"][0]["refs"]=[path]
            self.assertRaises(ValueError,story_ad_import.parse,json.dumps(data),25)
        data=package()
        data["rows"][2]["start"]+=1
        self.assertRaises(ValueError,story_ad_import.parse,json.dumps(data),25)

    def test_director_markdown_and_csv(self):
        text="\ufeff## 顺01 · 镜 02 风 00:00.00–00:02.00\n**运镜与表演调度** 向前\n## 顺02 · 镜 13A 云 00:02.00–00:03.60"
        md=story_ad_import.parse(text,30)
        self.assertEqual([r["code"] for r in md["plan"]["rows"]],["02","13A"])
        self.assertEqual(md["frames"],108)
        self.assertEqual(md["plan"]["rows"][0]["camera"],"向前")
        table="镜号,名称,类型,入帧,出帧（不含）,帧数,素材一,素材二,衔接\n02,风,图生视频,0,42,42,风.jpg,,\n13A,云,衔接动作,42,66,24,,,顺切"
        csv=story_ad_import.parse(table,60)
        self.assertEqual(csv["plan"]["rows"][1]["mode"],"bridge")
        self.assertEqual(csv["frames"],66)


class AdRoutes(unittest.TestCase):
    setUp=workshop.WorkshopTests.setUp
    local_request=staticmethod(canvas.StoryTests.local_request)
    stamp=canvas.StoryTests.stamp
    run_agent=workshop.WorkshopTests.run_agent

    def edit(self,*edits,episode=NAME,dry=False,kind="ad",stamp=None):
        opts=drama_api.ScriptChange(**(stamp or self.stamp()),episode=episode,
            production=kind,edits=list(edits),dryRun=dry)
        return self.routes["change_drama"](self.local_request(),"demo",opts)

    def episode(self):
        return self.routes["get_drama"]("demo",NAME)["episode"]

    def send(self,stage,**values):
        self.calls+=1
        body=drama_api.ScriptRequest(**self.stamp(),episode=NAME,stage=stage,
            requestId=f"{self.calls:032x}",destination=self.get()["destination"],text="隔离测试，不投递",**values)
        return self.routes["send_drama_request"](self.local_request(),"demo",body)["receipt"]

    def upload(self,kind,files,purpose="library",envelope=None):
        request=self.local_request()
        request.headers["content-type"]="application/octet-stream"
        header=[dict(name=f,size=len(data),**({"slot":slot} if slot else {})) for f,data,slot in files]
        line=dict(files=header,**envelope) if envelope else header
        data=(json.dumps(line,ensure_ascii=False)+"\n").encode()+b"".join(v for _,v,_ in files)

        async def stream():
            for i in range(0,len(data),89):
                yield data[i:i+89]
        request.stream=stream
        return asyncio.run(self.routes["import_references"](request,"demo",NAME,kind,
            **self.stamp(),purpose=purpose,production="ad"))

    def test_card_plan_agent_handoff_and_mode_separation(self):
        self.edit(drama.draft("novel","昨夜下了雨。"),kind="drama",episode=drama.NAME)
        self.edit(drama.draft("brief","由泳池推近杯口。"))
        self.assertRaises(HTTPException,self.edit,drama.draft("novel","不属于广告"))
        self.assertRaises(HTTPException,self.edit,plan(),episode=drama.NAME)
        self.assertRaises(HTTPException,self.edit,drama.draft("novel","冲突"),kind="drama")
        self.assertRaises(HTTPException,self.send,"novel")
        self.assertRaises(HTTPException,self.send,"execution",prepare={"kinds":["shot"]})
        self.send("execution")
        called=self.queue.call_args[0][1]
        self.assertIn("knowledge/guides/ad.md",called)
        self.assertIn("storyCardPlan",called)
        source=self.episode()
        edit=dict(op="storyCardPlan",kinds=["reference","scene","prop","shot"],
            scriptHash=source["scriptHash"],cards=[
                dict(kind="reference",name="大堂",id="A"),
                dict(kind="prop",name="杯子",id="B"),
                dict(kind="shot",name="靠近",id="C",recipe=dict(links=["A","B"]))])
        before=self.stamp()
        self.edit(edit,plan(rows=[row("13A",refs=["C"])]),dry=True)
        self.assertEqual(before,self.stamp())
        self.edit(edit,plan(rows=[row("13A",refs=["C"])]))
        self.assertRaises(HTTPException,self.edit,edit)
        self.assertEqual(self.episode()["usage"]["A"][0]["card"],"C")
        self.assertEqual([r["name"] for r in self.run_agent("ad")["episodes"]],[NAME])
        self.assertEqual([r["name"] for r in self.run_agent("drama")["episodes"]],[drama.NAME])
        inspect=self.run_agent("ad",episode=NAME,stage="groups",full=True)
        self.assertEqual(inspect["plan"]["groups"][0]["unit"],"13A")
        self.assertIn("production=ad",inspect["url"])
        for kind,expected in (("drama",drama.NAME),("ad",NAME)):
            self.assertEqual(list(project_data(kind,self.path,"demo",self.tasks)),[expected])

    def test_agent_rechecks_materials_and_preserves_selections(self):
        self.edit(card("view","shot","海边",assetId="ref"),card("unused","prop","手包",disabled=True),
                  card("need","scene","窗前"),card("other","shot","望海",recipe=dict(links=["need"])),
                  plan(rows=[row("13A",refs=["view"])],prompts={"13A":"望向海面"}),drama.PUBLISH)
        key = self.send("materials",draw=dict(cards=["view"],permission=workshop.BUILTIN))
        jobs = self.run_agent("storyDraw",key=key)["jobs"]
        workshop.WorkshopTests.land(self,key,jobs)
        review_thread.receipt(self.tasks,"demo",key,"已收图")
        self.assertEqual(self.episode()["materials"][0]["assetId"],"ref")
        candidate = self.episode()["materials"][0]["candidates"][0]["assetId"]
        self.edit(dict(op="storyCard",card=dict(id="view",assetId=candidate,description="换机位")))
        actual = self.episode()
        report = self.run_agent("ad",episode=NAME,stage="materials",full=True)["episode"]
        self.assertEqual(report["disabledIds"],["unused"])
        self.assertNotIn("unused",[c["id"] for c in report["materials"]])
        self.assertEqual(report["earlierImages"],actual["earlierImages"])
        self.assertIn(candidate,report["earlierImages"]["view"])
        self.assertIn("窗前",report["inputWarnings"]["other"])
        self.assertEqual(report["replacedUses"]["view"][0]["assetId"],"ref")
        self.assertEqual(report["replacedUses"]["view"][0]["shot"],NAME+"/13A")
        self.assertTrue(self.run_agent("ad",episode=NAME,stage="groups",full=True)["plan"]["groups"][0]["stale"])

    def test_agent_from_brief_to_checked_video_groups(self):
        def change(*edits):
            state = self.run_agent("inspect",summary=True)
            stamp = {k:state[k] for k in ("revision","fingerprint")}
            edits = [dict(e,episode=NAME) for e in edits]
            preview = self.run_agent("edit",edits=edits,dryRun=True,**stamp)
            self.assertEqual(stamp,self.stamp())
            self.assertEqual(preview["drama"][0]["production"],"ad")
            final = self.run_agent("edit",edits=edits,dryRun=False,**stamp)
            self.assertEqual(self.stamp()["fingerprint"],final["fingerprint"])

        change(plan(fps=25),drama.draft("brief","同一扇窗，景别从远景切到手部。"),
               card("room","reference","窗边原图",assetId="ref"))
        key = self.send("execution")
        receipt = review_thread.receipt(self.tasks,"demo",key)
        self.assertEqual(receipt["production"],"ad")
        self.assertEqual(receipt["experience"]["id"], "av/use/board")
        source = self.run_agent("ad",episode=NAME,stage="materials",full=True)["episode"]
        self.assertEqual(receipt["planning"]["scriptHash"],source["scriptHash"])
        change(dict(op="storyCardPlan",scriptHash=source["scriptHash"],kinds=["shot"],
                    cards=[dict(id="look",kind="shot",name="局部特写",recipe=dict(links=["room"]))]),
               plan(rows=[row("02",refs=["room"]),row("04",mode="bridge"),
                          row("13A",refs=["look"]),row("18B",mode="black")]))
        review_thread.receipt(self.tasks,"demo",key,"已分组")
        self.assertEqual(self.run_agent("ad",episode=NAME,stage="execution",full=True)["episode"]["ad"]["rows"][1]["code"],"04")
        change(plan(prompts={"02":"先远景，后切到手。","13A":"手部特写。"}))
        change(plan(prompts={"02":"先向前走，再抬手。"}))
        groups = self.run_agent("ad",episode=NAME,stage="groups",full=True)["plan"]["groups"]
        self.assertEqual([g["codes"] for g in groups],[["02","04"],["13A"],["18B"]])
        self.assertEqual(groups[1]["prompt"],"手部特写。")
        self.assertEqual(groups[1]["missing"],["局部特写（缺图）"])
        self.assertEqual(groups[1]["refs"],[])
        change(drama.PUBLISH)
        key = self.send("prompts",generate=dict(permission=PERMISSION,units=["02"],assets=["ref"]))
        approved = review_thread.receipt(self.tasks,"demo",key)["generate"]
        self.assertEqual(approved["units"],["02"])
        self.assertEqual(approved["shots"][0]["taskId"],NAME+"/02/初稿")
        self.assertEqual(approved["shots"][0]["refs"],["ref"])
        self.assertFalse(approved["autoPick"])
        self.assertFalse(any(s["selected"] for s in self.get()["shots"] if s["episode"]==NAME))

    def test_cut_package_files_match_slots_and_undo_together(self):
        data=json.dumps(package(),ensure_ascii=False)
        before=self.stamp()
        preview=self.routes["read_ad"](self.local_request(),drama_api.AdDocument(text=data,fps=25))
        self.assertEqual(before,self.stamp())
        envelope=dict(text=data,fps=25)
        key=preview["files"][0]["id"]
        self.assertRaises(HTTPException,self.upload,"reference",
             [("别的.jpg",workshop.png("blue"),key)],"pack",envelope)
        added=self.upload("reference",[("窗.jpg",workshop.png("red"),key)],"pack",envelope)
        self.assertEqual(added["added"],[key])
        data=self.episode()
        self.assertEqual(data["plan"]["frames"],240)
        self.assertEqual(data["plan"]["groups"][0]["missing"],["演员（缺图）"])
        self.assertRaises(HTTPException,self.upload,"reference",[],"pack",envelope)
        self.routes["undo"](server.Revision(**self.stamp()),"demo")
        self.assertEqual(self.stamp()["fingerprint"],before["fingerprint"])

    def test_script_only_and_wall_upload_match_by_name(self):
        self.upload("reference",[],"pack",dict(text=json.dumps(package()),fps=30))
        self.upload("shot",[("窗.jpg",workshop.png("cyan"),None)],"wall")
        self.upload("character",[("演员.jpg",workshop.png("orange"),None)])
        d=self.episode()
        self.assertEqual(len(d["materials"]),2)
        self.assertEqual(len(d["ad"]["rows"]),5)
        self.assertFalse(d["plan"]["groups"][0]["missing"])
        self.assertTrue(d["plan"]["groups"][0]["stale"])
        self.upload("shot",[("19A-逆光.png",workshop.png("red"),None)],"wall")
        self.assertEqual(self.episode()["ad"]["rows"][-1]["code"],"19A")

    def test_combined_materials_fill_different_folders_and_undo_in_one_step(self):
        self.upload("reference",[],"pack",dict(text=json.dumps(package()),fps=30))
        initial = self.episode()
        keys = {c["name"]:c["id"] for c in initial["materials"]}
        before = self.stamp()
        result = self.upload("reference", [("演员.jpg",workshop.png("red"),None),
                                           ("原始效果图.png",workshop.png("blue"),None),
                                           ("窗.png",workshop.png("cyan"),None)], "materials")
        self.assertEqual(result["filled"], 2)
        updated = self.episode()
        cards = {c["id"]:c for c in updated["materials"]}
        self.assertEqual(cards[keys["演员"]]["kind"],"character")
        self.assertEqual(cards[keys["窗"]]["kind"],"shot")
        self.assertEqual(cards[result["added"][1]]["kind"],"reference")
        self.assertEqual(initial["ad"]["rows"], updated["ad"]["rows"])
        self.assertTrue(updated["plan"]["groups"][0]["stale"])
        self.assertFalse(updated["plan"]["groups"][0]["missing"])
        self.routes["undo"](server.Revision(**self.stamp()),"demo")
        self.assertEqual(before["fingerprint"],self.stamp()["fingerprint"])

    def test_combined_materials_do_not_guess_or_replace_selected_or_disabled_cards(self):
        self.edit(card("a","scene","同名"),card("b","prop","同名"),
                  card("c","shot","已选",assetId="ref"),card("d","scene","停用",disabled=True),
                  card("e","character","双份"))
        before = self.episode()["materials"]
        files = [(name,workshop.png("red"),None) for name in ["同名.png","已选.png","停用.png","双份.jpg","双份.png"]]
        self.assertRaises(HTTPException,self.upload,"shot",files,"materials")
        self.assertEqual(self.upload("reference",files,"materials")["filled"],0)
        saved = self.episode()["materials"]
        self.assertEqual(saved[:len(before)],before)
        self.assertEqual([c["kind"] for c in saved[len(before):]],["reference"]*len(files))

    def test_reference_video_and_drama_cannot_enter_each_others_folder(self):
        self.edit(drama.draft("brief","海风"))
        self.assertRaises(HTTPException,self.edit,card("x","voice","对白"))
        self.assertRaises(HTTPException,self.edit,card("x","reference","样片"),kind="drama",episode="短剧")
        self.assertRaises(HTTPException,self.edit,drama.draft("brief","错栏"),kind="drama",episode="短剧")

    def test_request_is_limited_to_confirmed_images_and_video_groups(self):
        self.edit(card("x","shot","海边",assetId="ref"),
                  plan(rows=[row("01",refs=["x"]),row("02",mode="bridge"),row("03",mode="black")],
                       prompts={"01":"广角、近景共用一张图"}))
        consent=dict(permission=PERMISSION,assets=["ref"],units=["01"])
        self.assertRaises(HTTPException,self.send,"prompts",generate=consent)
        self.edit(drama.PUBLISH)
        self.assertRaises(HTTPException,self.send,"prompts",generate=dict(consent,assets=[]))
        self.assertRaises(HTTPException,self.send,"prompts",generate=dict(consent,units=["03"]))
        self.send("prompts",generate=consent)
        self.assertEqual(self.queue.call_count,1)
        self.assertIn("generate.shots",self.queue.call_args[0][1])
        self.assertRaises(HTTPException,self.send,"prompts",generate=consent)
        self.assertEqual(self.queue.call_count,1)
        self.assertEqual(self.get()["episodes"][0]["production"],"ad")

    def test_drama_plan_can_assign_one_card_to_a_group_of_three(self):
        self.edit(drama.draft("execution",drama.EXECUTION),kind="drama",episode=drama.NAME)
        spec=self.routes["get_drama"]("demo",drama.NAME)["episode"]
        cmd=dict(op="storyCardPlan",scriptHash=spec["scriptHash"],kinds=["shot"],
                 cards=[dict(kind="shot",id="S",name="开门",tasks=["T01"])])
        self.edit(cmd,kind="drama",episode=drama.NAME)
        self.edit(dict(op="storyCard",card=dict(id="S",assetId="ref")),drama.PUBLISH,kind="drama",episode=drama.NAME)
        shot=next(s for s in self.get()["shots"] if s.get("episode")==drama.NAME)
        self.assertEqual(len(shot["beats"]),3)
        self.assertEqual([v["assetId"] for v in shot["takes"][0]["refs"]],["ref"])
