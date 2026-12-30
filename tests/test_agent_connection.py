import json
import os
from pathlib import Path
import queue
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi import HTTPException
from pydantic import ValidationError

from motionforge.studio import codex_queue, review_rounds, review_thread, server
from motionforge.studio.agent_connection import Connections, Search, Select


class AgentConnectionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tasks = Path(temporary.name).resolve() / "tasks"
        self.main = self.tasks / "demo/project/spec.json"
        self.main.parent.mkdir(parents=True)
        source = (server.TASKS / "_template/project/spec.json").read_bytes()
        for name in ("spec.json", "spec.v-a.json", "spec.v-b.json"):
            self.main.with_name(name).write_bytes(source)
        self.connection = Connections(self.tasks)
        self.chats = [str(uuid4()) for _ in range(2)]
        self.bridge = Mock()
        self.bridge.thread_page.return_value = [dict(thread=key, title="工作对话", updated=5) for key in self.chats], None

    def pick(self, version="demo", index=0, shared=False):
        options = self.connection.options(version, self.bridge)
        selection = Select(token=options["choices"][index]["token"], shared=shared)
        return self.connection.select(version, self.bridge, selection)

    def test_scoped_short_lived_one_use_choices_and_no_guessed_targets(self):
        result = self.connection.options("demo", self.bridge)
        self.assertFalse(result["connected"])
        for key in self.chats:
            self.assertNotIn(key, json.dumps(result))
        self.assertIsNone(review_thread.bound_thread(self.tasks, "demo"))
        choice = result["choices"][0]["token"]
        with self.assertRaises(HTTPException):
            self.connection.select("demo/versions/a", self.bridge, Select(token=choice))
        with self.assertRaises(HTTPException):
            self.connection.select("demo", self.bridge, Select(token=self.chats[1]))
        with self.assertRaises(ValidationError):
            Select(token=choice, thread=self.chats[1])
        stale = result["choices"][1]["token"]
        self.pick()
        with self.assertRaises(HTTPException):
            self.connection.select("demo", self.bridge, Select(token=stale))
        token = self.connection.options("demo", self.bridge)["choices"][0]["token"]
        with patch("motionforge.studio.agent_connection.monotonic", return_value=1e15), self.assertRaises(HTTPException):
            self.connection.select("demo", self.bridge, Select(token=token))
        self.assertEqual(review_thread.bound_thread(self.tasks, "demo"), self.chats[0])
        self.bridge.submit.assert_not_called()

    def test_old_conversation_page_tokens_are_opaque_and_scoped(self):
        self.bridge.thread_page.return_value = [], "private-cursor"
        response = self.connection.options("demo", self.bridge, "测试")
        page = response["nextPage"]
        self.assertTrue(page)
        self.assertNotIn("private-cursor", str(response))
        for key, search in (("demo", "其他"), ("demo/versions/b", "测试")):
            with self.assertRaises(HTTPException):
                self.connection.options(key, self.bridge, search, page)
        self.connection.options("demo", self.bridge, "测试", page)
        self.assertEqual(self.bridge.thread_page.call_args.kwargs["cursor"], "private-cursor")
        review_thread.set_binding(self.tasks, "demo", self.chats[0])
        with self.assertRaises(HTTPException):
            self.connection.options("demo", self.bridge, "测试", page)
        self.bridge.submit.assert_not_called()

    def test_project_default_and_manual_version_isolation(self):
        a, b = "demo/versions/a", "demo/versions/b"
        self.pick(a, index=1)
        self.pick(shared=True)
        self.assertEqual(review_thread.bound_thread(self.tasks, a), self.chats[1])
        self.assertEqual(review_thread.bound_thread(self.tasks, b), self.chats[0])
        state = self.connection.options(b, self.bridge)
        self.assertTrue(state["inherited"])
        self.assertTrue(state["healthy"])
        self.connection.select(b, self.bridge, Select(token=state["disconnect"]))
        self.assertIsNone(review_thread.bound_thread(self.tasks, b))
        self.assertEqual(review_thread.bound_thread(self.tasks, "demo"), self.chats[0])
        self.bridge.check_thread.side_effect = RuntimeError("offline")
        with self.assertRaises(RuntimeError):
            self.pick(index=1)
        self.assertEqual(review_thread.bound_thread(self.tasks, "demo"), self.chats[0])

    def test_endpoints_require_same_origin_and_loopback(self):
        app = server.create_app(self.main, tasks=self.tasks)
        routes = {r.endpoint.__name__: r.endpoint for r in app.routes if hasattr(r, "endpoint")}
        request = Mock(base_url="http://localhost:8765/", headers={
            "origin": "http://localhost:8765", "sec-fetch-site": "cross-site"})
        request.client.host = request.url.hostname = "127.0.0.1"
        with self.assertRaises(HTTPException) as error:
            routes["agent_health"](request, "demo")
        self.assertEqual(error.exception.status_code, 403)
        for name, body in (("agent_conversations", Search()), ("agent_connection", Select(token="t"*32))):
            with self.assertRaises(HTTPException) as error:
                routes[name](request, "demo", body)
            self.assertEqual(error.exception.status_code, 403)

    def test_motion_and_cut_leave_tool_choice_to_the_agent(self):
        with patch.object(review_thread, "queue_message") as submit:
            for motion in ({"kind": "canvas"}, {"cut": {}}):
                with self.subTest(motion=motion):
                    item = Mock(id="ticket", motion=motion)
                    review_thread.queue(self.chats[0], "demo", item)
                    message = submit.call_args.args[1]
                    self.assertIn("自主选择工具和执行方式", message)
                    for hint in ("Three.js", "render-3d", "Cinema", "settings --path apps",
                                 "授权 CLI", "workspace continuity"):
                        self.assertNotIn(hint, message)
                    self.assertIn("微信改稿仍先确认，测试不改片", message)
                    self.assertIn("read ZGVtbw ticket", message)
                    self.assertIn("reply", message)

    def test_agent_instructions_target_the_sending_studio_not_the_default_port(self):
        item = Mock(id="ticket", motion={"cut": {}, "port": "9000"})
        with patch.object(review_thread, "queue_message") as submit:
            for port in (8765, 8766):
                bridge = codex_queue.CodexQueue(studio_port=port)
                review_thread.queue(self.chats[0], "demo", item, bridge)
                message = submit.call_args.args[1]
                self.assertNotIn("9000", message)
                self.assertEqual("--port 8766" in message, port == 8766)
                self.assertEqual("port=8766" in message, port == 8766)

    def test_health_is_read_only_and_workspace_scoped_and_launcher_is_not_auto_bound(self):
        self.assertFalse(self.connection.health("demo", self.bridge)["healthy"])
        self.bridge.check_thread.assert_not_called()
        with patch.dict(os.environ, CODEX_THREAD_ID=self.chats[1]):
            listing = self.connection.options("demo", self.bridge)
        self.assertTrue(listing["choices"][0]["launcher"])
        self.assertFalse(listing["connected"])
        self.assertNotIn(self.chats[1], str(listing))
        self.pick()
        self.bridge.check_thread.return_value = dict(cwd=str(self.tasks.parent), name="接收对话", id=self.chats[0])
        state = self.connection.health("demo", self.bridge)
        self.assertTrue(state["healthy"])
        self.assertEqual(state["title"], "接收对话")
        self.assertNotIn(self.chats[0], str(state))
        self.bridge.check_thread.return_value = dict(cwd=str(self.tasks), name="不相关的对话")
        self.assertEqual(self.connection.health("demo", self.bridge)["title"], "")
        self.bridge.check_thread.side_effect = OSError("offline")
        self.assertFalse(self.connection.health("demo", self.bridge)["healthy"])
        self.bridge.submit.assert_not_called()

    def test_offline_disconnect_and_invalid_binding_never_fall_through(self):
        self.pick(shared=True)
        version = "demo/versions/b"
        file = review_thread.binding_file(self.tasks, version)
        for value in ("{", "null", '["old"]', '{"project":"demo","thread":null}'):
            file.write_text(value, encoding="utf-8")
            self.assertIsNone(review_thread.bound_thread(self.tasks, version))
        self.pick(version, index=1)
        self.bridge.thread_page.side_effect = OSError("offline")
        state = self.connection.options(version, self.bridge)
        self.assertFalse(state["healthy"])
        self.assertEqual(state["problem"], "offline")
        self.connection.select(version, self.bridge, Select(token=state["disconnect"]))
        self.assertIsNone(review_thread.bound_thread(self.tasks, version))
        self.assertEqual(review_thread.bound_thread(self.tasks, "demo"), self.chats[0])
        self.bridge.submit.assert_not_called()

    def test_review_rejects_offline_or_changed_receiver_before_reserving(self):
        self.pick()
        store = server.ProjectStore(self.main)
        body = review_rounds.Submission(revision=0, fingerprint=store.digest(), ids=["review01"],
                                        destination=review_thread.tag(self.chats[0]))

        def disconnect(thread):
            review_thread.set_binding(self.tasks, "demo", None)

        for failure, status in [(OSError("offline"), 503), (disconnect, 409)]:
            self.bridge.check_thread.reset_mock()
            self.bridge.check_thread.side_effect = failure
            with self.assertRaises(HTTPException) as err:
                review_rounds.reserve(store, self.tasks, "demo", body, bridge=self.bridge)
            self.assertEqual(err.exception.status_code, status)
            self.assertIn("接收对话", err.exception.detail)
            self.bridge.check_thread.assert_called_once_with(self.chats[0])
            self.assertFalse(review_thread.sheet_path(self.tasks, "demo").exists())
        self.bridge.submit.assert_not_called()

    def test_wake_failure_is_queued_not_retried(self):
        bridge = Mock(resume_cli="codex")
        with patch.object(codex_queue, "executable", return_value="codex"), \
                patch("subprocess.run", return_value=Mock(
                    returncode=0, stderr="warning: failed to resume, private diagnostic")) as runner:
            result = review_thread.queue_message(self.chats[0], "offline", bridge)
            self.assertIn("已入队", result)
            self.assertNotIn("private", result)
            runner.assert_called_once()
            bridge.submit.assert_not_called()

    def test_only_local_interactive_titles_leave_the_bridge(self):
        good = dict(id=self.chats[0], cwd=str(self.tasks.parent), name="接收\n对话",
                    source="vscode", preview="private", turns=["secret"])
        rows = [good, {**good, "source": "subAgent"}, {**good, "cwd": str(self.tasks)},
                {**good, "archived": True}, {**good, "id": "bad"}, {**good, "ephemeral": True}]
        bridge = codex_queue.CodexQueue()
        with patch.object(bridge, "_read_only", return_value=dict(data=rows)) as call:
            self.assertEqual(bridge.thread_page(self.tasks.parent, search="词")[0],
                             [dict(thread=self.chats[0], title="接收 对话", updated=0)])
            self.assertTrue(call.call_args.args[1]["currentAccountOnly"])
            self.assertEqual(call.call_args.args[1]["searchTerm"], "词")

    def test_read_reconnects_once_and_queue_never_replays(self):
        bridge = codex_queue.CodexQueue()
        with patch.object(bridge, "_connect", return_value=True), patch.object(bridge, "_request") as request:
            request.side_effect = [BrokenPipeError(), {"result": {"data": []}}]
            self.assertEqual(bridge.thread_page(), ([], None))
            self.assertEqual(request.call_count, 2)
            request.reset_mock()
            request.side_effect = queue.Empty()
            with self.assertRaises(subprocess.TimeoutExpired):
                bridge.submit(self.chats[0], "test")
            self.assertEqual(request.call_count, 1)
        replies = queue.Queue()
        codex_queue._read(Mock(stdout=["loading\n", "{}\n", '{"id":"ok"}\n']), replies)
        self.assertEqual(replies.get_nowait()["id"], "ok")
        self.assertIsNone(replies.get_nowait())

    def test_unconfirmed_write_only_recovers_from_exact_queued_message(self):
        thread = self.chats[0]
        bridge = codex_queue.CodexQueue()
        value = "项目 含中文 read demo 12345 读取本轮。"
        for entries, accepted in (([], False), ([value + "extra"], False), (["other", value], True)):
            rows = [dict(input=[dict(type="text", text=text)]) for text in entries]
            with patch.object(bridge, "submit", side_effect=subprocess.TimeoutExpired("queue", 20)) as write, \
                    patch.object(bridge, "_read_only", return_value=dict(data=rows)) as read:
                if accepted:
                    self.assertIn("已在接收队列中核实", review_thread.queue_message(thread, value, bridge))
                else:
                    with self.assertRaises(subprocess.TimeoutExpired):
                        review_thread.queue_message(thread, value, bridge)
                read.assert_called_once_with("thread/queue/list", dict(threadId=thread, limit=32))
                write.assert_called_once_with(thread, value)

    def test_stale_executable_and_explicit_wake(self):
        bridge = codex_queue.CodexQueue()
        bridge.resume_cli = "codex.exe"
        with patch.dict(os.environ, CODEX_APP_RUNTIME_CLI_PATH=str(self.tasks / "old/codex.exe")), \
                patch("shutil.which", return_value="codex.exe"), \
                patch("subprocess.run", return_value=Mock(returncode=0)) as run, \
                patch.object(bridge, "submit") as submit:
            review_thread.queue_message(self.chats[0], "test", bridge)
            self.assertEqual(run.call_args.args[0], ["codex.exe", "queue", "--thread", self.chats[0],
                                                    "--resume", "--message", "test"])
            run.assert_called_once()
            submit.assert_not_called()

    def test_opening_send_before_warmup_wakes_once_without_a_second_queue_write(self):
        bridge = codex_queue.CodexQueue()

        def ready():
            bridge.resume_cli = "codex"
            return True

        with patch.object(codex_queue, "executable", return_value="codex"), \
                patch.object(bridge, "_connect", side_effect=ready), patch.object(bridge, "_request") as add, \
                patch("subprocess.run", return_value=Mock(returncode=0, stderr="")) as run:
            review_thread.queue_message(self.chats[0], "初次发送", bridge)
            add.assert_not_called()
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0][-3:], ["--resume", "--message", "初次发送"])

    @unittest.skipUnless(os.name == "nt", "Windows desktop package")
    def test_current_user_lookup_when_windowsapps_cannot_be_listed(self):
        paths = [self.tasks / f"OpenAI.Codex_{n}_x64__2p2nqsd0c76g0" for n in (1, 2)]
        binaries = [path / "app/resources/codex.exe" for path in paths]
        for path in binaries:
            path.parent.mkdir(parents=True)
            path.touch()
        codex_queue._registered_cli.cache_clear()
        self.addCleanup(codex_queue._registered_cli.cache_clear)
        results = [Mock(stdout=str(self.tasks)), *(Mock(stdout=str(path)) for path in paths)]
        with patch.dict(os.environ, CODEX_APP_RUNTIME_CLI_PATH="stale/codex.exe"), \
                patch("shutil.which", return_value=None), patch.object(Path, "glob", side_effect=PermissionError), \
                patch("subprocess.run", side_effect=results) as run:
            self.assertIsNone(codex_queue.executable())
            self.assertEqual(codex_queue.executable(), str(binaries[0]))
            self.assertEqual(codex_queue.executable(), str(binaries[0]))
            binaries[0].unlink()
            self.assertEqual(codex_queue.executable(), str(binaries[1]))
            self.assertEqual(run.call_count, 3)
            self.assertIn("Get-AppxPackage", run.call_args.args[0][-1])

    def test_desktop_update_keeps_resume_without_replaying_queue(self):
        bridge = Mock(resume_cli="old/codex")
        with patch.object(codex_queue, "executable", return_value="new/codex"), \
                patch.object(codex_queue, "supports_resume", return_value=True), \
                patch("subprocess.run", return_value=Mock(returncode=0)) as run:
            review_thread.queue_message(self.chats[0], "test", bridge)
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0], ["new/codex", "queue", "--thread", self.chats[0],
                                                    "--resume", "--message", "test"])
            bridge.submit.assert_not_called()
