"""Offline concurrency and model selection checks. No CLI generation, provider, or user project."""
from __future__ import annotations

import hashlib
from io import StringIO
import json
from pathlib import Path
import threading
import time
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

from fastapi import HTTPException

from motionforge.schema import read_spec
from motionforge.studio import codex_images as cli, cut_agent, drama_api, review_thread, story_api, story_workshop
from motionforge.studio import review, story_cli
from motionforge.studio.state import ProjectStore
from tests import test_story_workshop as desk

card = desk.card


def model(name, text, efforts=("medium", "low"), **fields):
    return dict(model=name, description=text, inputModalities=["text", "image"],
                supportedReasoningEfforts=[dict(reasoningEffort=k) for k in efforts], **fields)


class SelectionTests(unittest.TestCase):
    def test_follows_model_changes_without_version_pin(self):
        rows = [model("premium", "most capable", isDefault=True),
                model("legacy", "Previous generation affordable model"),
                model("new", "Fast and affordable model", ["low", "minimal"]),
                model("other", "cheapest", hidden=True),
                dict(model("text", "cheapest"), inputModalities=["text"])]
        first = cli.select_worker("codex", rows)
        self.assertEqual((first.model, first.effort), ("new", "minimal"))
        new = cli.select_worker("codex", [*rows, model("future", "lowest-cost model", ["none", "low"])])
        self.assertEqual((new.model, new.effort), ("future", "none"))
        self.assertNotIn("premium", cli.command(new, []))
        with self.assertRaises(cli.ImageError):
            cli.select_worker("codex", rows[3:])
        with self.assertRaises(cli.ImageError):
            cli.select_worker("codex", [model("--help", "cheap")])

    def test_command_restricts_side_effects_and_billing(self):
        worker = cli.Worker("codex.exe", "light", "low")
        argv = cli.command(worker, [Path("人 物.png")])
        self.assertEqual(argv[-3:], ["--image=人 物.png", "--", "-"])
        for flag in ("--ephemeral", "read-only", "--no-subagents", "--no-read-memories",
                     "--ignore-user-config", "shell_tool", "light", "low"):
            self.assertIn(flag, argv)
        self.assertIn("最高画质", cli.INSTRUCTIONS)
        with patch.dict("os.environ", OPENAI_API_KEY="ignored", CODEX_THREAD_ID="ignored", CODEX_API_KEY="ignored"):
            env = cli.environment()
            self.assertTrue({"OPENAI_API_KEY","CODEX_THREAD_ID","CODEX_API_KEY"}.isdisjoint(env))


class BatchTests(unittest.TestCase):
    stamp = desk.WorkshopTests.stamp
    local_request = staticmethod(desk.WorkshopTests.local_request)
    save = desk.WorkshopTests.save
    send = desk.WorkshopTests.send
    data = desk.WorkshopTests.data
    cards = desk.WorkshopTests.cards
    batch = desk.WorkshopTests.batch
    land = desk.WorkshopTests.land
    run_agent = desk.WorkshopTests.run_agent

    def setUp(self):
        desk.WorkshopTests.setUp(self)
        self.apps = self.tasks.parent / "apps"
        self.apps.mkdir()
        self.enterContext(patch.object(cli.local_apps, "APP_DIR", self.apps))
        (self.apps / "codex").touch()
        config = cli.Worker("codex.exe", "light", "low", cli.authorization())
        self.check = self.enterContext(patch.object(cli, "preflight", return_value=config))
        self.enterContext(patch.object(cli.local_apps, "codex_status", return_value=("已就绪", "测试账号")))
        self.generate = self.enterContext(patch.object(cli, "run", return_value=self.sample))
        self.real_run = original_run
        self.gate = threading.Event()
        self.addCleanup(self.gate.set)

    def listed(self, key, source="scriptRequests"):
        return next(r for r in self.get()[source] if r["id"] == key)

    def wait_for(self, condition):
        end = time.monotonic() + 8
        while not condition():
            if time.monotonic() > end:
                self.fail("Timed out waiting for local image batch")
            time.sleep(.025)

    def wait_result(self, key, source="scriptRequests"):
        self.wait_for(lambda: self.listed(key, source)["state"] not in ("sending", "queued"))
        return self.listed(key, source)

    def cast(self, size):
        ids = [f"role{i}" for i in range(size)]
        self.save(*[card(k, "character", f"角色{i}", description=f"第{i}款",
                         recipe=dict(template="seven") if i%2 else {}) for i,k in enumerate(ids)])
        return ids

    def agent_request(self, **params):
        headers = {"content-type":"application/json", "x-wsmotion-agent":"storyGenerate"}
        req = self.local_request()
        req.headers = headers
        state = dict(self.stamp(), spec=read_spec(self.path), projectId="demo", canUndo=True, canRedo=False)
        client = MagicMock(state=state, port=8775, key="demo", path=self.path)

        def route(path, data, project):
            self.assertEqual((path,project),("agent/story-images","demo"))
            return self.routes["generate_story_cards"](req, project, drama_api.AgentImages(**data))

        client.call.side_effect = route
        return cut_agent.Studio.run(client, dict(action="storyGenerate", **params))

    def test_chat_bulk_shares_workbench_and_avoids_resubmission(self):
        ids = self.cast(2)
        review_thread.binding_file(self.tasks, "demo").unlink()
        launch = dict(episode=desk.NAME, cards=ids, note="初冬的夹克", **self.stamp())
        preview = self.agent_request(**launch)
        self.assertTrue(preview["dryRun"])
        self.assertEqual(preview["parallel"], 2)
        self.assertEqual([r["ratio"] for r in preview["jobs"]], ["16:9","3:4"])
        self.assertIn("folder=character",preview["url"])
        self.assertFalse(self.get()["scriptRequests"])
        self.check.assert_not_called()
        self.generate.assert_not_called()
        launch.update(dryRun=False, requestId=preview["requestId"], previewId=preview["previewId"])
        with self.assertRaises(HTTPException) as missing:
            self.agent_request(**launch)
        self.assertEqual(missing.exception.status_code,422)
        launch["permission"] = cli.PERMISSION
        with self.assertRaises(HTTPException) as error:
            self.routes["generate_story_cards"](self.local_request(),"demo",drama_api.AgentImages(**launch))
        self.assertEqual(error.exception.status_code,403)
        for change in (dict(cards=list(reversed(ids))),dict(note="已修改"),dict(fingerprint="stale")):
            with self.assertRaises(HTTPException) as stale:
                self.agent_request(**(launch|change))
            self.assertEqual(stale.exception.status_code,409)
        self.assertFalse(self.get()["scriptRequests"])
        self.generate.assert_not_called()
        self.generate.side_effect = lambda *_: self.gate.wait(7) and self.sample
        queued = self.agent_request(**launch)
        self.assertTrue(queued["queued"])
        key = queued["receipt"]
        try:
            self.wait_for(lambda:self.generate.call_count==2)
            self.assertEqual(self.listed(key)["draw"],ids)
            self.assertEqual(self.batch(key)["running"],2)
            with self.assertRaises(HTTPException):
                self.agent_request(**launch)
        finally:
            self.gate.set()
            self.wait_result(key)
        self.assertEqual(self.batch(key)["returned"],2)
        self.assertEqual(self.generate.call_count,2)
        self.assertTrue(all("初冬的夹克" in call.args[1] for call in self.generate.call_args_list))
        self.queue.assert_not_called()

    def test_chat_preview_pins_reference_bytes(self):
        self.save(card("role", "character", "老高", recipe=dict(imageId="ref")),
                  card("bag", "prop", "行囊", description="牛皮背包"))
        launch = dict(episode=desk.NAME, cards=["role","bag"], **self.stamp())
        preview = self.agent_request(**launch)
        desk.Image.new("RGB", (32, 18), "blue").save(self.path.parent/"ref.webp")
        with self.assertRaises(HTTPException) as stale:
            self.agent_request(**launch, dryRun=False, permission=cli.PERMISSION,
                               requestId=preview["requestId"], previewId=preview["previewId"])
        self.assertEqual(stale.exception.status_code,409)
        self.generate.assert_not_called()
        self.assertFalse(self.get()["scriptRequests"])

    def test_mixed_templates_and_immediate_return_without_binding(self):
        ids = self.cast(3)
        review_thread.binding_file(self.tasks, "demo").unlink()
        self.assertFalse(self.get()["destination"])
        self.assertEqual(hashlib.sha256(story_workshop.SEVEN_TEMPLATE.read_bytes()).hexdigest(),
                         story_workshop.SEVEN_SHA)
        started, results = threading.Barrier(3), {}

        def sample(config, prompt, ratio, refs, folder, shutdown):
            n = int(folder.name.rsplit("-",1)[1])-1
            results[n] = prompt, ratio, refs
            started.wait(5)
            if n != 1:
                self.gate.wait(6)
            return self.sample

        self.generate.side_effect = sample
        key = self.send(draw=dict(cards=ids, permission=cli.PERMISSION, note="微风"))
        try:
            self.wait_for(lambda: self.cards()[ids[1]].get("candidates"))
            self.assertEqual(self.listed(key)["state"], "queued")
            self.assertEqual(self.listed(key)["waiting"],0)
            view = self.batch(key)
            self.assertTrue(view["handledByStudio"])
            self.assertEqual((view["returned"],view["running"],view["pending"]), (1,2,0))
            with self.assertRaisesRegex(ValueError, "逐张"):
                self.land(key,view["jobs"][:1])
            with self.assertRaises(HTTPException):
                self.send(draw=dict(cards=ids,permission=cli.PERMISSION))
            self.assertEqual(self.generate.call_count, 3)
        finally:
            self.gate.set()
            result = self.wait_result(key)
        self.assertEqual(result["state"], "received", result)
        self.assertEqual(result["drawRoute"], "codex")
        self.assertFalse(result["imageIssues"])
        self.queue.assert_not_called()
        for n, (prompt,ratio,refs) in results.items():
            seven = n == 1
            self.assertIn(f"第{n}款", prompt)
            self.assertIn("微风", prompt)
            self.assertEqual("七视图" in prompt, seven)
            self.assertEqual("template_ref" in prompt, not seven)
            self.assertEqual(ratio,"3:4" if seven else "16:9")
            self.assertEqual(refs,[story_workshop.SEVEN_TEMPLATE if seven else story_workshop.TEMPLATE])
        for row in self.cards().values():
            self.assertFalse(row.get("assetId"))
            self.assertEqual(len(row["candidates"]),1)
        self.assertEqual(read_spec(self.path)["compositions"],self.original["compositions"])

    def test_stop_leaves_running_workers_but_cancels_queue(self):
        self.assertEqual(self.get()["imageConcurrency"],20)
        ids = self.cast(cli.PARALLEL+7)
        self.generate.side_effect = lambda *_: self.gate.wait(6) and self.sample
        key = self.send(draw=dict(cards=ids,permission=cli.PERMISSION))
        try:
            self.wait_for(lambda: self.generate.call_count == cli.PARALLEL)
            self.assertEqual(len(self.listed(key)["running"]),cli.PARALLEL)
            self.assertEqual(self.listed(key)["waiting"],7)
            view = self.batch(key)
            self.assertEqual((view["running"],view["waiting"]), (cli.PARALLEL,7))
            stop = self.routes["stop_story_images"](self.local_request(),"demo",key)
            self.assertTrue(stop["stopping"])
            self.assertEqual(self.listed(key)["waiting"],0)
        finally:
            self.gate.set()
            result = self.wait_result(key)
        self.assertEqual(self.generate.call_count,cli.PARALLEL)
        self.assertEqual(len(result["imageIssues"]),7)
        self.assertEqual(sum(bool(c.get("candidates")) for c in self.cards().values()),cli.PARALLEL)
        self.assertEqual(result["state"],"received")
        self.queue.assert_not_called()

    def test_stopping_a_full_shot_batch_releases_waiters_in_one_edit_before_workers_return(self):
        from motionforge.io import atomic_json
        from motionforge.studio.cut_edits import compile_edits

        shots = [f"shot-{i}" for i in range(16)]
        doc, *_ = compile_edits(read_spec(self.path), [dict(op="storyShot", id=key, title=key) for key in shots])
        atomic_json(self.path, doc)
        self.generate.side_effect = lambda *_: self.gate.wait(12) and self.sample
        request = story_api.ImageRequest(**self.stamp(), requestId="f"*32, shots=shots, count=4,
            batch="大批次", ratio="16:9", prompt="窗外", destination="", parallel=True, send=True, dryRun=False)
        key = self.routes["request_story_images"](self.local_request(), "demo", request)["receipt"]
        try:
            self.wait_for(lambda: self.generate.call_count == cli.PARALLEL)
            rev = self.get()["revision"]
            self.routes["stop_story_images"](self.local_request(), "demo", key)
            self.assertEqual(self.get()["revision"], rev + 1)
            rows = [t for s in read_spec(self.path)["story"] if s["id"] in shots for t in s["takes"]]
            self.assertEqual(sum(t.get("status") == "failed" for t in rows), 64 - cli.PARALLEL)
            self.assertEqual(self.listed(key, "batches")["waiting"], 0)
        finally:
            self.gate.set()
            result = self.wait_result(key, "batches")
        self.assertEqual(self.generate.call_count, cli.PARALLEL)
        self.assertEqual(len(result["imageIssues"]), 64 - cli.PARALLEL)
        self.assertEqual(result["state"], "received")

    def test_preflight_no_fallback_and_no_empty_receipt(self):
        ids = self.cast(2)
        self.check.side_effect = cli.ImageError("登录失败")
        with self.assertRaises(HTTPException) as error:
            self.send(draw=dict(cards=ids,permission=cli.PERMISSION))
        self.assertEqual(error.exception.status_code,503)
        self.assertFalse(self.get()["scriptRequests"])
        self.generate.assert_not_called()
        self.queue.assert_not_called()

    def test_mj_fast_settings_switch(self):
        name = "wsmj-fast"
        control = self.routes["control_local_app"]
        with self.assertRaises(HTTPException) as denied:
            control(name, "enable", self.local_request())
        self.assertEqual(denied.exception.status_code, 403)
        for action, enabled in (("enable", True), ("disable", False)):
            request = self.local_request()
            request.headers["X-Studio-Action"] = f"{action}-{name}"
            self.assertEqual(control(name, action, request)["enabled"], enabled)
            self.assertEqual(self.routes["app_switches"]()[name], enabled)

    def switch(self, action):
        request = self.local_request()
        request.headers["X-Studio-Action"] = action + "-codex"
        return self.routes["control_local_app"]("codex", action, request)

    def test_disabled_route_cannot_spend_write_or_use_a_different_provider(self):
        ids = self.cast(2)
        before = self.get()
        self.assertTrue(before["imageBatchEnabled"])
        with self.assertRaises(HTTPException) as denied:
            self.routes["control_local_app"]("codex", "disable", self.local_request())
        self.assertEqual(denied.exception.status_code, 403)
        with self.assertRaises(HTTPException) as unknown:
            self.switch("start")
        self.assertEqual(unknown.exception.status_code, 404)
        self.assertFalse(self.switch("disable")["enabled"])
        self.assertFalse(self.get(since=before["cursor"])["imageBatchEnabled"])
        self.assertFalse(self.routes["check_local_app"]("codex")["enabled"])
        initial = self.path.read_bytes()
        with self.assertRaises(HTTPException) as error:
            self.send(draw=dict(cards=ids,permission=cli.PERMISSION))
        self.assertEqual(error.exception.status_code, 403)
        self.assertIn("AI 服务 → CLI", error.exception.detail)
        intent = dict(episode=desk.NAME,cards=ids,**self.stamp())
        preview = self.agent_request(**intent)
        self.assertEqual(preview["parallel"],0)
        self.assertFalse(preview["imageBatchEnabled"])
        with self.assertRaises(HTTPException) as rejected:
            self.agent_request(**intent, dryRun=False, requestId=preview["requestId"],
                               previewId=preview["previewId"], permission=cli.PERMISSION)
        self.assertEqual(rejected.exception.status_code, 403)
        request = story_api.ImageRequest(requestId="2"*32, shots=["door"], count=2, batch="门外",
            ratio="16:9", prompt="晨光", destination="", **self.stamp(), send=True, parallel=True)
        submit = self.routes["request_story_images"]
        self.assertFalse(submit(self.local_request(),"demo",request)["imageBatchEnabled"])
        with self.assertRaises(HTTPException) as blocked:
            submit(self.local_request(),"demo",request.model_copy(update={"dryRun":False}))
        self.assertEqual(blocked.exception.status_code, 403)
        self.assertFalse(self.get()["scriptRequests"])
        self.assertEqual(self.path.read_bytes(),initial)
        self.check.assert_not_called()
        self.generate.assert_not_called()
        self.queue.assert_not_called()
        # A draft is independent of generation authorization.
        result = submit(self.local_request(),"demo",request.model_copy(
            update={"send":False,"parallel":False,"dryRun":False}))
        self.assertFalse(result["queued"])
        self.assertEqual(len(result["taskIds"]),2)

    def test_disable_and_immediate_reenable_leave_running_images_but_drop_waiters(self):
        ids = self.cast(cli.PARALLEL+4)
        self.generate.side_effect = lambda *_: self.gate.wait(9) and self.sample
        key = self.send(draw=dict(cards=ids,permission=cli.PERMISSION))
        try:
            self.wait_for(lambda: self.generate.call_count == cli.PARALLEL)
            self.assertFalse(self.switch("disable")["enabled"])
            self.assertEqual(self.switch("enable")["status"],"已就绪")
        finally:
            self.gate.set()
        result = self.wait_result(key)
        self.assertEqual(self.generate.call_count,cli.PARALLEL)
        self.assertEqual(len(result["imageIssues"]),4)
        self.assertEqual(sum(bool(c.get("candidates")) for c in self.cards().values()),cli.PARALLEL)
        self.queue.assert_not_called()

    def test_standalone_worker_rechecks_switch_before_creating_ticket(self):
        config = self.check.return_value
        target = self.tasks.parent / "cancelled"
        self.switch("disable")
        with patch.object(cli.subprocess, "Popen") as start:
            with self.assertRaisesRegex(cli.ImageError,"AI 服务 → CLI"):
                self.real_run(config,"晨光","16:9",[],target)
            self.switch("enable")
            with self.assertRaisesRegex(cli.ImageError,"授权已变化"):
                self.real_run(config,"晨光","16:9",[],target)
            start.assert_not_called()
        self.assertFalse(target.exists())

    def test_no_wrong_attachment_after_change_during_generation(self):
        ids = self.cast(2)
        self.generate.side_effect = lambda *_: self.gate.wait(6) and self.sample
        key = self.send(draw=dict(cards=ids,permission=cli.PERMISSION))
        try:
            self.wait_for(lambda: self.generate.call_count==2)
            self.save(card(ids[0], "character", "改名", description="改成另一套衣服"))
        finally:
            self.gate.set()
            result = self.wait_result(key)
        self.assertEqual(len(result["imageIssues"]),1)
        self.assertFalse(self.cards()[ids[0]].get("candidates"))
        self.assertTrue(self.cards()[ids[1]]["candidates"])
        self.assertIn("保留", result["reply"])

    def shot_request(self, batch):
        request = story_api.ImageRequest(requestId=uuid4().hex, shots=["door"], count=2, batch=batch,
            ratio="16:9", prompt="晨光", destination="", parallel=True, send=True, dryRun=False, **self.stamp())
        return self.routes["request_story_images"](self.local_request(), "demo", request)

    def test_restart_releases_only_its_pending_shots_and_never_regenerates(self):
        with patch.object(story_cli.ImageBatches, "start") as launch:
            first = self.shot_request("早晨")
            store, path, project, item, _ = launch.call_args.args
            batch = story_cli._Batch(store, path, project, item.id, item.motion, 2, set())
            completed, missing = first["taskIds"]
            story_cli._attach(batch, completed, self.path.parent, self.sample)
            other = self.shot_request("晚上")
        owner = story_cli.ImageBatches()
        self.addCleanup(owner.close)
        reopened = ProjectStore(self.path)
        status = owner.stop(path, project, first["receipt"], reopened)
        self.assertEqual(status, dict(stopping=False, finished=1, interrupted=1))
        result = self.listed(first["receipt"], "batches")
        self.assertEqual(result["state"], "received")
        self.assertEqual(list(result["imageIssues"]), [missing])
        rows = {t["taskId"]: t for s in read_spec(self.path)["story"] for t in s["takes"] if t.get("taskId")}
        self.assertEqual(rows[completed]["status"], "ready")
        self.assertTrue(rows[completed]["assetId"])
        self.assertEqual(rows[missing]["status"], "failed")
        self.assertTrue(all(rows[k]["status"] == "pending" for k in other["taskIds"]))
        original = self.path.read_bytes()
        self.assertFalse(owner.stop(path, project, first["receipt"], reopened)["stopping"])
        self.assertEqual(self.path.read_bytes(), original)
        self.generate.assert_not_called()
        self.queue.assert_not_called()

    def test_another_server_cannot_stop_or_relabel_an_active_batch(self):
        ids = self.cast(2)
        self.generate.side_effect = lambda *_: self.gate.wait(6) and self.sample
        key = self.send(draw=dict(cards=ids, permission=cli.PERMISSION))
        remote = story_cli.ImageBatches()
        self.addCleanup(remote.close)
        try:
            self.wait_for(lambda: self.generate.call_count == 2)
            path = review.review_path(self.path, self.tasks, "demo")
            with self.assertRaises(HTTPException) as conflict:
                remote.stop(path, "demo", key, ProjectStore(self.path))
            self.assertEqual(conflict.exception.status_code, 409)
            self.assertEqual(self.listed(key)["state"], "queued")
        finally:
            self.gate.set()
        self.assertEqual(self.wait_result(key)["state"], "received")
        self.assertEqual(self.generate.call_count, 2)

    def test_unwritable_output_marks_shot_and_receipt(self):
        with patch.object(story_cli, "_output_dir", side_effect=PermissionError), self.assertRaises(HTTPException):
            self.shot_request("无法启动")
        batch = self.get()["batches"][-1]
        self.assertEqual(batch["state"], "failed")
        self.assertEqual(set(batch["imageIssues"]), set(batch["taskIds"]))
        takes = [t["status"] for s in read_spec(self.path)["story"] for t in s["takes"]
                 if t.get("taskId") in batch["taskIds"]]
        self.assertEqual(takes, ["failed", "failed"])
        self.generate.assert_not_called()

    def test_two_choices_for_one_shot_are_a_batch(self):
        params = dict(requestId="2"*32, shots=["door"], count=2, batch="门外",
                      ratio="16:9", prompt="晨光", destination=self.get()["destination"], **self.stamp())
        action = self.routes["request_story_images"]
        request = story_api.ImageRequest(**params,send=True,parallel=True)
        trial = action(self.local_request(), "demo", request)
        self.assertFalse(trial["queued"])
        self.check.assert_not_called()
        self.generate.assert_not_called()
        answer = action(self.local_request(), "demo", request.model_copy(update={"dryRun":False}))
        final = self.wait_result(answer["receipt"],"batches")
        self.assertEqual(final["state"],"received", final)
        self.assertEqual(self.generate.call_count,2)
        self.assertEqual(self.check.call_count,1)
        self.queue.assert_not_called()
        rows = self.get()["shots"][0]["resources"]
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(t["assetId"] for t in rows))
        self.assertTrue(all("沿着雨后的街道向前。" in c.args[1] and "晨光" in c.args[1]
                            for c in self.generate.call_args_list))
        self.assertEqual(read_spec(self.path)["compositions"], self.original["compositions"])

    def test_quota_stops_following_rows_and_never_retries(self):
        ids = self.cast(cli.PARALLEL+9)
        self.generate.side_effect = cli.ImageError("请核对额度")
        key = self.send(draw=dict(cards=ids, permission=cli.PERMISSION))
        r = self.wait_result(key)
        self.assertEqual(r["state"],"failed",r)
        self.assertEqual(len(r["imageIssues"]),len(ids))
        self.assertTrue(self.batch(key)["closed"])
        self.assertEqual(self.batch(key)["blocked"], len(ids))
        self.assertLessEqual(self.generate.call_count,cli.PARALLEL)
        self.queue.assert_not_called()

    def test_cli_provenance_and_replay_without_spending(self):
        home = self.tasks.parent.resolve()
        ident = str(uuid4())
        out = home / "generated_images" / ident / "out.png"
        out.parent.mkdir(parents=True)
        out.write_bytes(self.sample.read_bytes())
        events = "\n".join(json.dumps(v) for v in [
            dict(type="thread.started",thread_id=ident),
            dict(type="item.completed",item=dict(tool="image_generation")),
            dict(type="turn.completed")])
        self.assertEqual(cli.result_file(events,home),out)
        with self.assertRaises(cli.ImageError):
            cli.result_file(events+"\n"+events,home)
        with self.assertRaises(cli.ImageError):
            cli.result_file(events.replace(ident,"../escape"),home)
        process = MagicMock(returncode=0)
        process.communicate.return_value = (events,None)
        params = (self.check.return_value, "姓名 中文", "16:9", [self.sample], home/"work")
        with patch.dict("os.environ", CODEX_HOME=str(home)), patch.object(cli.subprocess,"Popen") as start:
            start.return_value.__enter__.return_value=process
            result = self.real_run(*params)
            self.assertEqual(result.read_bytes(),self.sample.read_bytes())
            self.assertIn("姓名 中文",process.communicate.call_args.args[0])
            self.assertTrue((result.parent/"result.json").is_file())
            with self.assertRaisesRegex(cli.ImageError,"重复"):
                self.real_run(*params)
            start.assert_called_once()

    def test_manifest_stops_before_start_and_does_not_replay(self):
        path = self.tasks.parent / "jobs.json"
        rows = [dict(id=f"S{n}", prompt=f"镜头{n}", inputs=[str(self.sample)], ratio="4:3")
                for n in range(25)]

        def save(plan):
            path.write_text(json.dumps(dict(jobs=plan)),encoding="utf-8")

        for bad in [dict(id="s0"),dict(id="CON"),dict(prompt=""),dict(ratio="1:0"),
                    dict(inputs="wrong"),dict(inputs=[str(self.path)]),dict(unexpected=True)]:
            save([*rows[:-1],rows[-1]|bad])
            with self.assertRaises(cli.ImageError):
                cli.plan_jobs(path)
        save(rows)
        with patch("sys.argv",["codex_images",str(path)]), patch("sys.stdout",new_callable=StringIO) as log:
            cli.main()
            self.assertTrue(json.loads(log.getvalue())["dryRun"])
            self.assertFalse(path.with_suffix("").exists())
            self.generate.assert_not_called()
        self.generate.side_effect = cli.ImageError("额度")
        with patch("sys.argv",["codex_images",str(path),"--run"]), patch("sys.stdout",new_callable=StringIO):
            with self.assertRaises(SystemExit) as failure:
                cli.main()
            self.assertEqual(failure.exception.code,1)
            self.assertLessEqual(self.generate.call_count,cli.PARALLEL)
        with self.assertRaisesRegex(cli.ImageError,"已存在"):
            cli.plan_jobs(path)


original_run = cli.run
