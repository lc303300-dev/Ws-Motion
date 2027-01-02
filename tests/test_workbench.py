"""Fictional 12 second, 24 fps project. Never reads or writes a production edit."""
from copy import deepcopy
from itertools import permutations
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor

from fastapi import HTTPException

from motionforge import workspace
from motionforge.handoff import quick_handoff
from motionforge.io import atomic_json, read_spec
from motionforge.studio import server, cut_agent, native_log, mcp_server
from motionforge.studio.cut_edits import compile_edits
from motionforge.studio.review import fingerprint
from motionforge.studio.state import ProjectStore, Conflict
from motionforge.versions import create_version


def coast():
    doc = read_spec(server.TASKS / "_template/project/spec.json")
    doc["meta"].update(duration=12, fps=24)
    doc["fonts"] = dict(body=dict(family="Arial"))
    doc["assets"] = dict(wave=dict(type="video", src="wave.mp4", duration=24, fps=24),
                         voice=dict(type="audio", src="voice.wav"), sfx=dict(type="audio", src="fx.wav"))
    doc["compositions"]["main"].update(duration=12, layers=[
        {"id":"a","type":"video","name":"海岸","assetId":"wave","in":0,"out":6,"mediaStart":2},
        {"id":"b","type":"video","name":"海岸","assetId":"wave","in":6,"out":12,"mediaStart":12},
        {"id":"other","type":"text","name":"标题","text":"岸","fontId":"body","in":0,"out":6},
        {"id":"title","type":"text","name":"标题","text":"岸","fontId":"body","in":6,"out":12,
         "transform":{"x":100}},
        {"id":"caption1","type":"text","text":"风来了","fontId":"body","in":6,"out":12,"group":"字幕"}])
    doc["audio"] = dict(tracks=[dict(id=k, assetId=k, group="SFX", start=0, dur=12)
                                for k in ("voice", "sfx")])
    doc["story"] = [dict(id="S2", title="海岸", layerId="b"), dict(id="S3", title="未入轨")]
    return doc


class Workbench(TestCase):
    def setUp(self):
        cache = server.TASKS / "_cache"
        cache.mkdir(exist_ok=True)
        self.tasks = Path(self.enterContext(TemporaryDirectory(dir=cache))).resolve()
        self.spec = self.tasks / "coast/project/spec.json"
        self.doc = coast()
        atomic_json(self.spec, self.doc)
        self.alt = create_version(self.spec, "副版")
        self.enterContext(patch.object(server, "TASKS", self.tasks))
        self.enterContext(patch("motionforge.__main__._port_open", return_value=True))
        self.reopen()

        def call(client, route, data=None, **query):
            if data is None:
                return self.routes["/api/"+route](project=client.key, **query)
            model = server.Patch if route == "spec/patch" else server.Transaction
            return self.routes["/api/"+route](model(**data), project=client.key)
        self.enterContext(patch.object(cut_agent.Studio, "call", call))

    def reopen(self):
        self.routes = {r.path:r.endpoint for r in server.create_app(self.spec, tasks=self.tasks).routes
                       if hasattr(r, "endpoint")}

    def cut(self, action, **request):
        return mcp_server._call_tool("wsmotion_cut", dict(project="coast", request=dict(action=action, **request)))

    def state(self):
        state = self.cut("inspect", summary=True)
        return {k:state[k] for k in ("revision", "fingerprint")}

    def remember(self, rid="D1", target="layer:b", **kwargs):
        data = dict(kind="decision", targets=[target, "layer:title"], focus=target, text="第二处，保留对白、字幕与声音",
                    evidence="brief-01", keep=["audio:voice","audio:sfx","layer:caption1","duration"])
        return self.cut("remember", requestId=rid, fingerprint=self.state()["fingerprint"], options={**data, **kwargs})

    def set_title(self, **params):
        return dict(self.state(), edits=[dict(op="set", target="layer:title", values=dict(text="潮起"))], **params)

    def test_begin_handoff_summary_target_and_delta(self):
        self.remember()
        query = dict(target="layer:title", fields=["text"])
        start = self.cut("begin", **query)
        self.assertEqual(start["handoff"]["focus"], ["layer:b"])
        self.assertEqual(start["handoff"]["facts"][0]["keep"][-1], "duration")
        self.assertEqual(start["summary"]["tracks"]["video"], 2)
        self.assertEqual(start["rows"][0]["item"], {"text": "岸"})
        self.assertEqual(start["fingerprint"], fingerprint(self.doc))
        replay = self.cut("begin", since=start["cursor"], **query)
        self.assertTrue(replay["unchanged"])
        self.assertEqual(replay["revision"], 0)
        self.assertNotIn("rows", replay)
        alt = cut_agent.execute("coast/versions/副版", dict(action="begin", since=start["cursor"], **query))
        self.assertNotIn("unchanged", alt)
        self.assertNotIn("facts", alt["handoff"])
        self.assertIn("rows", self.cut("begin", since=start["cursor"], target="layer:b"))
        (self.spec.parent.parent/"00-brief.md").write_text("只改片头", encoding="utf-8")
        updated = self.cut("begin", since=start["cursor"], **query)
        self.assertEqual(updated["handoff"]["brief"], "只改片头")
        self.assertNotIn("rows", self.cut("begin"))
        with self.assertRaises(ValueError):
            cut_agent.execute("coa", dict(action="begin"))
        with self.assertRaises(ValueError):
            self.cut("begin", target="layer:missing")
        with self.assertRaises(ValueError):
            self.cut("begin", fields=["text"])

    def test_begin_fails_closed_on_stale_or_disconnected_selection(self):
        from motionforge.studio.cut_brief import begin
        with patch("motionforge.__main__._port_open", return_value=False), \
                patch("motionforge.__main__.ensure_studio") as launch:
            with self.assertRaisesRegex(ValueError, "已变化"):
                begin("coast", {}, 8765, expected="stale")
            with self.assertRaisesRegex(ValueError, "disconnected"):
                begin("coast", {}, 8765, expected=fingerprint(self.doc))
            launch.assert_not_called()
        with patch("motionforge.studio.cut_brief.quick_handoff",
                   return_value=dict(projectId="coast", fingerprint="stale")):
            with self.assertRaisesRegex(ValueError, "不一致"):
                self.cut("begin")
        self.assertEqual(self.state()["revision"], 0)

    def test_large_journal_requires_review_and_invalidate_cursor(self):
        from motionforge.handoff import handoff
        from motionforge.agent_output import compact
        for i in range(7):
            self.remember(rid="D"+str(i),text="保留对白"*120)
        quick = quick_handoff("coast", tasks=self.tasks)
        self.assertLess(len(compact(quick)), 2400)
        self.assertIn("warning", quick)
        self.assertEqual(quick["needsReview"]["facts"],7)
        start = self.cut("begin", target="layer:b")
        self.assertEqual(start["handoff"]["needsReview"]["facts"],7)
        self.assertLess(len(compact(start)), 2400)
        self.remember(rid="D7",text="继续保留")
        changed = self.cut("begin", target="layer:b", since=start["cursor"])
        self.assertEqual(changed["handoff"]["needsReview"]["facts"],8)
        full = handoff("coast", self.tasks, compact=True)
        self.assertEqual(len(full["continuity"]["facts"]),8)

    def test_long_values_bounded_and_flagged(self):
        text = "长字幕"*200
        edit = dict(op="set", target="layer:caption1", values=dict(text=text))
        result = self.cut("apply", edits=[edit], verify=True, requestId="long", **self.state())
        self.assertTrue(result["verified"])
        self.assertIn("text", result["rows"][0]["omittedFields"])
        page = self.cut("begin",target={"track":"caption"})
        self.assertIn("text", page["rows"][0]["omittedFields"])
        self.assertEqual(self.cut("inspect",target="layer:caption1")["rows"][0]["item"]["text"],text)
        self.assertEqual(self.cut("begin",target={"track":"sound"}, limit=1)["nextOffset"], 1)

    def test_verified_apply_and_replay(self):
        start = self.cut("begin", target="layer:title")
        edit = self.set_title(requestId="title-1", verify=True, protect=["audio:sfx", "duration"])
        commit = self.cut("apply", **edit)
        self.assertTrue(commit["verified"])
        self.assertEqual(commit["rows"][0]["item"], dict(text="潮起"))
        self.assertEqual(commit["revision"], start["revision"] + 1)
        self.assertEqual(commit["fingerprint"], fingerprint(read_spec(self.spec)))
        with patch.object(cut_agent.Studio, "call", side_effect=AssertionError("no replay")):
            replay = self.cut("apply", **edit)
            self.assertTrue(replay["replayed"] and replay["verified"])
            self.assertTrue(self.cut("apply", **dict(edit, verify=False))["replayed"])
            with self.assertRaisesRegex(ValueError, "其他内容"):
                self.cut("apply", **dict(edit, edits=[]))
        self.cut("undo", revision=1)
        reverted = self.cut("apply", **edit)
        self.assertFalse(reverted["verified"])
        self.assertIn("勿重复提交", reverted["warning"])
        self.assertEqual(self.state()["revision"], 2)
        self.assertEqual(read_spec(self.spec), self.doc)

    def test_small_edit_budget_and_redundant_request(self):
        from motionforge.agent_output import compact
        start = self.cut("begin", target="audio:sfx", fields=["enabled"])
        edit = dict(op="set", target="audio:sfx", values=dict(enabled=False))
        result = self.cut("apply", verify=True, requestId="mute", edits=[edit],
                          revision=start["revision"], fingerprint=start["fingerprint"])
        self.assertTrue(result["verified"])
        self.assertLess(len(compact(start)) + len(compact(result)), 1100)
        self.assertFalse(result["rows"][0]["item"]["enabled"])
        self.assertIn("before", result)
        same = self.cut("apply", verify=True, requestId="mute-again", edits=[edit], **self.state())
        self.assertTrue(same["verified"])
        self.assertEqual(same["revision"], result["revision"])
        self.assertEqual(same["rows"], [])
        self.assertNotIn("before", same)
        self.cut("undo", revision=1)
        self.assertEqual(read_spec(self.spec), self.doc)

    def test_verified_batch_lists_omissions_and_full_receipt(self):
        layers = self.doc["compositions"]["main"]["layers"]
        keys = [f"layer:fill{i}" for i in range(32)]
        layers.extend(dict(id=k.split(":")[1], type="solid", fill="#112233", width=20,
                           height=20, group="背景", **{"in":0, "out":4}) for k in keys)
        atomic_json(self.spec, self.doc)
        self.reopen()
        page = self.cut("begin", target={"group":"背景"}, limit=100)
        self.assertEqual(page["nextOffset"], 12)
        edit = dict(op="set", target=keys, values={"fill":"#123456"})
        args = dict(revision=page["revision"], fingerprint=page["fingerprint"], edits=[edit], requestId="fills")
        trial = self.cut("edit", dryRun=True, **args)
        result = self.cut("edit", verify=True, **args)
        self.assertTrue(result["verified"])
        self.assertIn("before", result)
        self.assertIn("cursor", result)
        self.assertEqual(result["totalRows"], 32)
        self.assertEqual(len(result["rows"]) + result["omittedRows"], 32)
        self.assertNotIn("nextOffset", result)
        expected = [{k:v for k,v in row.items() if k != "index"} for row in trial["proposed"]]
        self.assertEqual(result["rows"], expected[:len(result["rows"])])
        self.assertEqual(set(self.cut("receipt", requestId="fills")["changes"]), set(keys))

    def test_verify_guard_and_pending_receipt(self):
        edit = self.set_title(requestId="title-2")
        for bad in (dict(dryRun=True, verify=True), dict(verify=1), dict(verify=True, requestId=None),
                    dict(verify=True, fingerprint=None)):
            with self.assertRaises(ValueError):
                self.cut("edit", **dict(edit, **bad))
        trial = self.cut("edit", dryRun=True, **edit)
        self.assertEqual(self.state()["revision"], 0)
        with patch.object(native_log, "finish", side_effect=OSError("simulated interruption")):
            result = self.cut("edit", verify=True, guard=trial["guard"], **edit)
        self.assertEqual(result["state"], "pending")
        self.assertFalse(result["verified"])
        self.assertIn("勿重复提交", result["warning"])
        self.assertTrue(self.cut("edit", verify=True, guard=trial["guard"], **edit)["replayed"])
        self.assertEqual(self.cut("recover", requestId="title-2")["state"], "verified")
        self.assertEqual(self.state()["revision"], 1)

    def test_cold_handoff_and_pending_verification(self):
        self.remember()
        self.assertTrue(self.remember()["replayed"])
        before = deepcopy(self.doc)
        before["compositions"]["main"]["layers"][3]["transform"]["x"] = 106
        atomic_json(self.spec, before)
        self.reopen()
        state = quick_handoff("coast", tasks=self.tasks)["continuity"]
        self.assertEqual(state["focus"], ["layer:b"])
        scope = workspace.inspect("continuity", "coast", fields=["key","handles","neighbors","shotIds"])
        self.assertEqual(scope["data"][0]["key"], "layer:b")
        self.assertEqual(scope["data"][0]["shotIds"], ["S2"])
        self.assertEqual(scope["facts"][0]["differences"]["layer:title"]["fields"]["transform"]["current"],
                         {"value":{"x":106}})
        args = self.set_title(requestId="title-1", protect=scope["facts"][0]["keep"])
        self.cut("edit", dryRun=True, **args)
        self.assertIsNone(native_log.lookup(self.spec, "title-1"))
        with patch.object(native_log, "finish", side_effect=OSError("simulated crash")):
            update = self.cut("edit", dryRun=False, **args)
        self.assertEqual(update["receipt"]["state"], "pending")
        self.reopen()
        self.assertEqual(self.cut("receipt", requestId="title-1")["state"], "pending")
        self.assertEqual(self.cut("recover", requestId="title-1")["state"], "verified")
        self.assertTrue(self.cut("edit", dryRun=False, **args)["replayed"])
        before["compositions"]["main"]["layers"][3]["text"] = "潮起"
        self.assertEqual(read_spec(self.spec), before)
        self.assertEqual(read_spec(self.alt), self.doc)
        with self.assertRaises(ValueError):
            self.cut("edit", **dict(args, edits=[]))
        self.assertEqual(workspace.inspect("continuity","coast/versions/副版")["facts"], [])
        self.assertEqual(workspace.inspect("continuity","coast/versions/副版")["origin"]["source"], "spec.json")

    def test_cut_restore_does_not_revert_other_edits(self):
        args = dict(**self.state(), edits=[dict(op="roll", target="layer:a", at=152/24)],
                    requestId="roll8", protect=["audio:sfx","duration"])
        self.cut("edit", dryRun=True, **args)
        result = self.cut("edit", **args)
        self.assertTrue(result["receipt"]["reversible"])
        self.assertTrue(self.cut("edit", **args)["replayed"])
        fields = ["key","startFrame","endFrame","handles"]
        view = workspace.inspect("sequence", "coast", query="asset:wave", fields=fields)
        self.assertEqual([r[1:3] for r in view["data"]], [[0,152],[152,288]])
        self.assertEqual(view["timebase"]["durationFrames"], 288)
        self.assertEqual(view["data"][1][3][0], 296)
        self.cut("edit", **self.set_title())
        self.reopen()
        trial = self.cut("restoreEdit", key="roll8", **self.state())
        self.assertTrue(trial["dryRun"])
        self.cut("restoreEdit", key="roll8", requestId="undo8", dryRun=False, **self.state())
        expected = deepcopy(self.doc)
        expected["compositions"]["main"]["layers"][3]["text"] = "潮起"
        self.assertEqual(read_spec(self.spec), expected)
        with self.assertRaises(ValueError):
            self.cut("restoreEdit", key="roll8", **self.state())

    def test_offline_guard_preserves_other_changes_and_rejects_wrong_copy(self):
        import json
        from types import SimpleNamespace
        from motionforge import __main__ as cli
        def run(path, payload, trial=False):
            args = SimpleNamespace(project=str(path), file=None, request=json.dumps(payload),
                                   dry_run=trial, full=False)
            with patch.object(cli, "report") as report:
                cli.edit_command(args)
            return report.call_args.args[0]
        payload = dict(edits=[dict(op="set",target="layer:title",values=dict(text="潮起"))],
                       requestId="off-1", protect=["duration","audio:voice"])
        with self.assertRaises(ValueError):
            run(self.spec, dict(payload, protect=["layer:title"]))
        preview = run(self.spec, payload, True)
        payload.update(fingerprint=preview["fingerprint"], guard=preview["guard"])
        with self.assertRaises(ValueError):
            run(self.alt, payload)
        self.doc["compositions"]["main"]["layers"][2]["text"] = "手调"
        atomic_json(self.spec, self.doc)
        self.assertEqual(run(self.spec, payload)["receipt"]["state"], "verified")
        self.assertTrue(run(self.spec, payload)["replayed"])
        layers = read_spec(self.spec)["compositions"]["main"]["layers"]
        self.assertEqual([x["text"] for x in layers[2:4]], ["手调","潮起"])
        with self.assertRaises(ValueError):
            run(self.spec, dict(payload, requestId="other"))

    def test_scoped_guard_protection_and_collision(self):
        args = self.set_title(requestId="from-first")
        token = self.cut("edit", dryRun=True, **args)["guard"]
        with self.assertRaises(ValueError):
            self.cut("edit", dryRun=True, protect=["layer:title"], **args)
        self.cut("edit", edits=[dict(op="set",target="layer:a",values=dict(name="改名"))], **self.state())
        self.cut("edit", guard=token, **args)
        self.assertEqual(read_spec(self.spec)["compositions"]["main"]["layers"][0]["name"], "改名")
        with self.assertRaises(ValueError):
            self.cut("edit", guard=token, **dict(args, requestId="old-preview"))
        undo = self.cut("undo", requestId="undo-title", **self.state())
        self.assertEqual(undo["receipt"]["operation"], "undo")
        self.assertEqual(self.cut("redo", requestId="redo-title", **self.state())["receipt"]["operation"], "redo")
        self.assertEqual(self.cut("receipt", requestId="undo-title")["state"], "verified")

    def test_two_stores_and_replaced_clip(self):
        self.remember()
        def commit(store, name):
            try:
                store.edit([dict(op="replace", path="/meta/title", value=name)], 0, request_id=name)
            except Conflict:
                return False
            return True
        stores = [ProjectStore(self.spec) for _ in range(2)]
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(commit, stores, ["left","right"])), 1)
        doc = read_spec(self.spec)
        doc["assets"]["wave"]["src"] = "replaced.mp4"
        atomic_json(self.spec, doc)
        self.assertEqual(workspace.inspect("continuity", "coast")["resolution"], "identityChanged")
        doc["compositions"]["main"]["layers"].pop(1)
        atomic_json(self.spec, doc)
        self.assertEqual(workspace.inspect("continuity", "coast")["resolution"], "removed")

    def test_ambiguous_suggestion_and_supersession(self):
        self.remember()
        self.remember("D2", "layer:a")
        self.assertEqual(workspace.inspect("continuity","coast")["resolution"], "ambiguous")
        self.cut("remember", requestId="D3", fingerprint=self.state()["fingerprint"],
                 options=dict(kind="withdraw", supersedes="D2", text="保留第二处"))
        self.assertEqual(workspace.inspect("continuity","coast")["resolution"], "unique")
        with self.assertRaises(ValueError):
            self.remember("D4", text="apiKey=private")
        with self.assertRaises(ValueError):
            self.remember("D5", kind="suggestion")
        with self.assertRaises(ValueError):
            self.remember("D6", supersedes="D2")

    def test_long_table_no_truncation_cursor_or_missing_tail(self):
        doc = deepcopy(self.doc)
        doc["story"] = []
        doc["audio"]["tracks"] = []
        doc["compositions"]["main"]["layers"] = [
            {"id":f"clip-{i}", "type":"video", "assetId":"wave", "in":i/24, "out":(i+1)/24}
            for i in range(240)]
        atomic_json(self.spec, doc)
        request = dict(area="sequence",project="coast",fields=["key","startFrame","endFrame"])
        with patch("subprocess.run", side_effect=AssertionError):
            table = mcp_server._call_tool("wsmotion_workspace", request)
            self.assertEqual(table["total"],240)
            self.assertEqual(table["data"][-1], ["layer:clip-239",239,240])
            self.assertEqual(table["issues"][-1]["key"], "layer:clip-239")
            old = table["cursor"]
            self.assertTrue(workspace.inspect(**request,since=old)["unchanged"])
            for change in (dict(fields=["key"]),dict(query="layer:clip-239"),dict(project="coast/versions/副版")):
                self.assertIn("data",workspace.inspect(**{**request, **change}, since=old))
            self.assertIn("data",workspace.inspect(**request,since="lost"))
            (self.spec.parent/"wave.mp4").write_bytes(b"fixture")
            self.assertEqual(workspace.inspect(**request,since=old)["issues"],[])
        with self.assertRaises(ValueError):
            workspace.inspect("sequence","coast",fields=["secret"])
        with self.assertRaises(ValueError):
            workspace.inspect("sequence","coast",offset=10)

    def test_concurrent_save_retries_and_keeps_review_rounds_scoped(self):
        from motionforge.studio import continuity
        from motionforge.studio.review import review_path
        changed = deepcopy(self.doc)
        changed["compositions"]["main"]["layers"][3]["text"] = "已更新"
        def note(i, frame):
            return dict(id=i, frame=frame, seconds=frame/24, duration=12, fps=24,
                        fingerprint=fingerprint(changed), text=i, status="pending",
                        createdAt="now", updatedAt="now")
        notes = [note("early", 0), note("late", 144)]
        rounds = [dict(id=k, state=k, createdAt="now", fingerprint=fingerprint(changed), notes=notes)
                  for k in ("failed", "received")]
        atomic_json(review_path(self.spec,self.tasks,"coast"), dict(projectId="coast",notes=notes, rounds=rounds))
        def racing_read(path):
            doc = read_spec(path)
            if doc != changed:
                atomic_json(path, changed)
            return doc
        with patch.object(continuity,"read_spec",side_effect=racing_read) as read:
            view = workspace.inspect("continuity","coast",query="layer:title")
        self.assertEqual(read.call_count, 2)
        self.assertEqual(view["data"][0]["text"], "已更新")
        self.assertEqual([n["id"] for n in view["review"]], ["late"])
        self.assertEqual([r["delivery"] for r in view["review"][0]["rounds"]], ["failed", "received"])
        with patch.object(continuity, "_stamp", side_effect=range(4)), self.assertRaises(ValueError):
            workspace.inspect("sequence","coast")

    def test_all_six_orders_and_real_dependency(self):
        independent = [dict(op="storyShot",id="S1",title="序",layerId="a"),
                       dict(op="animate",target="layer:title",path="transform.x",expression="base+20*u",start=6,end=8),
                       dict(op="trim",target="layer:b",end=11)]
        hashes = {fingerprint(compile_edits(self.doc, list(order))[0]) for order in permutations(independent)}
        self.assertEqual(len(hashes), 1)
        with self.assertRaises(ValueError):
            compile_edits(self.doc,[dict(op="delete",target="layer:title"), independent[1]])
        self.assertEqual(self.doc,read_spec(self.spec))

    def test_finishing_http_and_offline_share_state(self):
        from starlette.requests import Request
        def request(action):
            return Request(dict(type="http",scheme="http",server=("127.0.0.1",8765),client=("127.0.0.1",1111),
                                path="/api/finishing",query_string=b"",headers=[
                                (b"host",b"127.0.0.1:8765"), (b"sec-fetch-site",b"same-origin"),
                                (b"origin",b"http://127.0.0.1:8765"),(b"x-studio-action",action)]))
        endpoint = self.routes["/api/finishing"]
        with self.assertRaises(HTTPException):
            endpoint(request(b"x"),"coast",dict(action="list"))
        with self.assertRaises(HTTPException):
            endpoint(request(b"finishing"),"coast",dict(action="observe"))
        data = endpoint(request(b"finishing"),"coast",dict(action="list"))
        options = dict(action="bind", app="ae", projectId="AE1", targetId="G5", useId="b",
                       label="单镜", keep=["scale"], revision=data["revision"])
        linked = self.cut("finishing",options=options)
        self.assertEqual(linked["links"],endpoint(request(b"finishing"),"coast",dict(action="list"))["links"])
        self.remember()
        self.assertEqual(workspace.inspect("continuity","coast", fields=["external"])["data"][0]["external"],
                         [linked["id"]])
        self.assertFalse(workspace.inspect("continuity","coast/versions/副版")["links"])

    def test_restoring_a_trim_cannot_cover_new_footage(self):
        self.cut("edit", **self.state(), requestId="trim", edits=[dict(op="trim",target="layer:a",end=5)])
        self.cut("edit", **self.state(), edits=[dict(op="addLayer", layer={
            "id":"fill","type":"video","assetId":"wave","in":5,"out":6,"mediaStart":5})])
        before = self.spec.read_bytes()
        with self.assertRaisesRegex(ValueError, "重叠"):
            self.cut("restoreEdit", key="trim", **self.state())
        self.assertEqual(self.spec.read_bytes(), before)

    def test_guard_rechecked_in_commit_and_protects_sources(self):
        with self.assertRaisesRegex(ValueError, "保护"):
            self.cut("edit",dryRun=True, **self.state(), protect=["audio:voice"], edits=[
                dict(op="patch",operations=[dict(op="replace",path="/assets/voice/src",value="fx.wav")])])
        args = self.set_title(requestId="preview")
        token = self.cut("edit", dryRun=True, **args)["guard"]
        original = self.routes["/api/spec/patch"]
        def user_decides(body, project):
            self.remember()
            return original(body, project)
        self.routes["/api/spec/patch"] = user_decides
        with self.assertRaises(HTTPException) as conflict:
            self.cut("edit", guard=token, **args)
        self.assertEqual(conflict.exception.status_code,409)
        self.assertEqual(read_spec(self.spec),self.doc)

    def test_media_replacement_and_multiple_rows_for_one_shot(self):
        file = self.spec.parent/"wave.mp4"
        file.write_bytes(b"original")
        self.remember(shot="S2")
        scope = workspace.inspect("sequence","coast",query="shot:S2",fields=["key"])
        self.assertEqual(scope["data"], [["layer:b"], ["layer:title"]])
        self.assertEqual(scope["matches"],"multiple")
        file.write_bytes(b"another take")
        self.assertEqual(workspace.inspect("continuity","coast")["resolution"], "identityChanged")

    def test_cross_version_id_and_cache_free_focus(self):
        info = self.cut("context")
        self.remember()
        self.assertIn("decisions",self.cut("context",since=info["cursor"])["notes"])
        key = "coast/versions/副版"
        def remember(rid):
            return cut_agent.execute(key,dict(action="remember",requestId=rid,fingerprint=fingerprint(self.doc),
                options=dict(kind="decision",targets=["layer:a"],focus="layer:a",text="另一版改第一处")))
        with self.assertRaisesRegex(ValueError, "另一版本"):
            remember("D1")
        remember("D2")
        for item in (self.spec.parent/".cache/agent-context").glob("*/*.json"):
            item.unlink()
        focused = quick_handoff("coast",tasks=self.tasks)["versionFocus"]
        self.assertEqual({m["projectId"] for m in focused}, {"coast",key})
        self.assertEqual(workspace.inspect("continuity", key)["focus"], ["layer:a"])

    def test_proven_write_failure_reuses_request(self):
        args = self.set_title(requestId="write1")
        with patch("motionforge.studio.state.atomic_json", side_effect=PermissionError()):
            with self.assertRaises(PermissionError):
                self.cut("edit", **args)
        self.assertEqual(self.cut("receipt", requestId="write1")["state"], "notApplied")
        self.cut("edit", **args)
        result = self.cut("receipt", requestId="write1")
        self.assertEqual((result["attempt"],result["state"]), (2,"verified"))

    def test_finishing_agent_prompt_is_read_only(self):
        from datetime import datetime, timezone
        from types import SimpleNamespace
        from motionforge.studio import review_rounds, review_thread
        body = server.MotionMessage(text="只读", destination="agent", seconds=6, kind="canvas",
                                    fingerprint=fingerprint(self.doc),finishing=True)
        _, context = review_rounds.motion_note(ProjectStore(self.spec), "coast", body, datetime.now(timezone.utc))
        with patch.object(review_thread, "queue_message") as enqueue:
            review_thread.queue("thread", "coast", SimpleNamespace(id="round", motion=context))
        text = enqueue.call_args.args[1]
        self.assertIn("外部只读",text)
        self.assertNotIn("直接执行",text)
