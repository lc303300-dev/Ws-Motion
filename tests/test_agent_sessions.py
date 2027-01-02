"""Independent loopback Studio, simulated tabs and real stdio MCP."""
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

import uvicorn
from websockets.sync.client import connect

from motionforge.io import atomic_json
from motionforge.schema import read_spec
from motionforge.studio import cut_agent, server, sessions, mcp_server
from motionforge.versions import create_version


class AgentSessions(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=server.TASKS / "_cache")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        tasks = self.root / "tasks"
        self.spec = tasks / "cut/project/spec.json"
        self.spec.parent.mkdir(parents=True)
        doc = read_spec(server.TASKS / "_template/project/spec.json")
        doc["meta"]["fps"] = 25
        doc["fonts"] = dict(body=dict(family="Arial"))
        doc["assets"] = dict(a=dict(type="video", src="a.mp4", duration=12),
                             sound=dict(type="audio", src="music.wav"))
        doc["compositions"]["main"]["layers"] = [
            dict(id="one", type="video", assetId="a", out=2, mediaStart=3, grade=dict(inputLut="test.cube")),
            {"id":"two", "type":"video", "assetId":"a", "in":3, "out":5},
            dict(id="caption1", type="text", fontId="body", text="测试", group="字幕", out=4)]
        doc["compositions"]["main"]["layers"][0]["in"] = 0
        doc["audio"] = dict(tracks=[dict(id="bg", assetId="sound", dur=6, group="BGM")])
        with wave.open(str(self.spec.parent/"music.wav"), "wb") as audio:
            audio.setparams((1, 2, 44100, 0, "NONE", ""))
            audio.writeframes(bytes(88200))
        (self.spec.parent/"test.cube").write_text("LUT_3D_SIZE 2\n"+"0 0 0\n"*8, encoding="utf-8")
        atomic_json(self.spec, doc)
        create_version(self.spec, "副版", document=doc)
        self.alt = "cut/versions/副版"
        self.enterContext(patch.object(server, "TASKS", tasks))
        app = server.create_app(self.spec, tasks=tasks)
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        self.port = sock.getsockname()[1]
        svc = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="off", ws="websockets-sansio"))
        thread = threading.Thread(target=svc.run, kwargs={"sockets":[sock]}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(setattr, svc, "should_exit", True)
        for _ in range(200):
            if svc.started:
                break
            time.sleep(.01)
        self.assertTrue(svc.started)
        self.pool = self.enterContext(ThreadPoolExecutor(3))

    def call(self, action, project="cut", **kwargs):
        return cut_agent.execute(project, dict(action=action, **kwargs), self.port)

    def test_selected_message_begin_and_reply_real_port(self):
        import base64
        from contextlib import redirect_stdout
        from datetime import datetime, timezone
        from io import StringIO
        from types import SimpleNamespace
        from motionforge.studio import review, review_rounds, review_thread

        thread = "12345678-1234-1234-1234-123456789abc"
        state = self.call("inspect", summary=True)
        body = server.MotionMessage(text="请关闭这里的音乐", fingerprint=state["fingerprint"],
                                    kind="audio", clipId="bg", seconds=1, destination=review_thread.tag(thread),
                                    cut=server.CutContext(selected=["audio:bg"]))
        now = datetime.now(timezone.utc)
        notes, context = review_rounds.motion_note(server.ProjectStore(self.spec), "cut", body, now)
        ticket = review.Round(id="req", createdAt=now.isoformat(), fingerprint=body.fingerprint,
                              notes=notes, motion=context, state="queued", thread=body.destination)
        tasks = server.TASKS
        path = review_thread.sheet_path(tasks, "cut")
        atomic_json(path, review.Sheet(projectId="cut", rounds=[ticket]).model_dump())
        with patch.object(review_thread, "queue_message") as send:
            review_thread.queue(thread, "cut", ticket, SimpleNamespace(studio_port=self.port))
        message = send.call_args.args[1]
        self.assertIn("--begin", message)
        self.assertNotIn(body.text, message)
        self.assertNotIn("audio:bg", message)
        token = base64.urlsafe_b64encode(b"cut").decode("ascii")

        def run(action, *args, since=None):
            flags = ["--since", since] if since else []
            cmd = ["review_thread", "--begin", "--port", str(self.port), *flags, action, token, "req", *args]
            with patch.object(sys, "argv", cmd), patch.object(review_thread, "TASKS", tasks), \
                    patch.dict("os.environ", CODEX_THREAD_ID=thread), redirect_stdout(StringIO()) as buf:
                review_thread.main()
                return json.loads(buf.getvalue())

        data = run("read")
        self.assertEqual(data["text"], body.text)
        self.assertNotIn("experience", data)
        start = data["begin"]
        self.assertEqual(start["rows"][0]["key"], "audio:bg")
        self.assertEqual(start["summary"]["tracks"]["music"], 1)
        again = run("read", since=start["cursor"])
        self.assertEqual(again["text"], body.text)
        self.assertEqual(again["cut"], data["cut"])
        self.assertTrue(again["begin"]["unchanged"])
        self.assertNotIn("rows", again["begin"])
        cold = run("read", since="0" * 24)
        self.assertTrue(cold["begin"]["reset"])
        self.assertEqual(cold["begin"]["rows"], start["rows"])
        self.assertTrue(review.read_sheet(path, "cut").rounds[0].acknowledged)
        with patch("motionforge.studio.cut_brief.begin", side_effect=review_thread.HTTPException("disconnected")):
            error = run("read")
            self.assertIn("disconnected", error["beginError"])
            self.assertEqual(error["text"], body.text)
        result = self.call("revise", requestId="bg.1", since=start["cursor"], dryRun=False,
                           sets={"audio:bg":{"enabled":False}}, check=False)
        self.assertTrue(result["verified"])
        self.assertFalse(result["saved"]["audio:bg"]["enabled"])
        stale = run("read", since=start["cursor"])
        self.assertEqual(stale["text"], body.text)
        self.assertNotIn("begin", stale)
        self.assertIn("已变化", stale["beginError"])
        self.assertEqual(run("reply", "已关闭音乐"), "已回写")
        self.assertEqual(review.read_sheet(path, "cut").rounds[0].reply, "已关闭音乐")
        with patch("motionforge.studio.cut_brief.begin", side_effect=AssertionError("round closed")):
            closed = run("read")
            self.assertTrue(closed["closed"])
            self.assertNotIn("begin", closed)
            self.assertEqual(closed["text"], body.text)

    def tab(self, project="cut"):
        url = f"ws://127.0.0.1:{self.port}/ws/agent?" + urlencode(dict(project=project))
        ws = self.enterContext(connect(url, proxy=None))
        sid = json.loads(ws.recv(timeout=2))["sessionId"]
        doc = self.call("inspect", project, summary=True)
        state = dict(seq=1, revision=doc["revision"], fingerprint=doc["fingerprint"], mode="cut",
                     frame=0, fps=25, selected=["layer:one"], tool="select", panel="shot",
                     zoom=1, playing=False, focused=True, busy=False)
        ws.send(json.dumps(dict(state=state)))
        self.call("state", project, sessionId=sid)
        return ws, sid, state

    def test_story_mcp_transaction(self):
        def run(action, **params):
            return mcp_server._call_tool("wsmotion_cut", dict(
                project="cut", port=self.port, request=dict(action=action, **params)))
        state = run("inspect", summary=True)
        shots = run("story", limit=1)
        self.assertEqual(len(shots["shots"]), 1)
        self.assertIn("mode=story", shots["url"])
        changes = [dict(op="storyShot", id="e1", title="第一镜", layerId="one"),
                   dict(op="storyTake", shot="e1", take=dict(id="v1", assetId="a", prompt="取景")),
                   dict(op="storyPick", shot="e1", takeId="v1")]
        args = dict(edits=changes, revision=state["revision"], fingerprint=state["fingerprint"])
        self.assertEqual(run("edit", dryRun=True, **args)["story"][0]["selected"], "v1")
        self.assertEqual(run("story")["fingerprint"], state["fingerprint"])
        result = run("apply", **args)
        self.assertEqual(run("story", key="e1", full=True)["shots"][0]["takes"][0]["prompt"], "取景")
        self.assertTrue(run("story", ifFingerprint=result["fingerprint"])["unchanged"])

    def test_story_files_batch_mcp_transaction(self):
        import skia
        def run(action, **params):
            return mcp_server._call_tool("wsmotion_cut", dict(
                project="cut", port=self.port, request=dict(action=action, **params)))
        def stamp(state):
            return {k:state[k] for k in ("revision","fingerprint")}
        info=run("inspect",summary=True)
        shots=run("story")["shots"]
        image=self.root/"图.png"
        surface=skia.Surface(12,12)
        surface.getCanvas().clear(skia.ColorRED)
        image.write_bytes(bytes(surface.makeImageSnapshot().encodeToData()))
        sound=self.spec.parent/"music.wav"
        jobs=[dict(shot=shots[i%2]["id"],take=dict(id="v"+str(i),purpose=purpose,taskId="job"+str(i)))
              for i,purpose in enumerate(["reference","picture","audio"])]
        command=dict(op="storyBatch",batch="雨后",provider="Agent",jobs=jobs)
        run("edit",edits=[command],dryRun=True,**stamp(info))
        state=run("apply",edits=[command],**stamp(info))
        inbox=run("storyInbox",mode="jobs",limit=1)
        self.assertEqual(inbox["total"],3)
        self.assertEqual(len(inbox["items"]),1)
        self.assertNotIn("prompt",inbox["items"][0])
        self.assertEqual(run("storyInbox",key="job1",full=True)["items"][0]["shot"],shots[1]["id"])
        self.assertEqual(run("storyInbox",mode="audio")["items"][0]["assetId"],"sound")
        args=dict(files=[dict(taskId="job"+str(i),file=str(source))
                         for i,source in enumerate([image,image,sound])],**stamp(state))
        trial=run("storyFiles",**args)
        self.assertTrue(trial["dryRun"])
        results=self.spec.parent/"assets/story"
        self.assertFalse(results.exists())
        with self.assertRaises(ValueError):
            run("storyFiles",**dict(args,files=args["files"]+[dict(taskId="unknown",file=str(image))]),dryRun=False)
        self.assertFalse(results.exists())
        final=run("storyFiles",**args,dryRun=False)
        self.assertFalse(final["dryRun"])
        self.assertEqual(len(list(results.iterdir())),2)
        self.assertEqual(final["results"][0]["assetId"],final["results"][1]["assetId"])
        actual=run("story",full=True)
        self.assertEqual(actual["fingerprint"],final["fingerprint"])
        first,second=actual["shots"]
        self.assertEqual([t["kind"] for t in first["resources"]],["image","audio"])
        self.assertEqual(second["takes"][-1]["kind"],"image")
        self.assertIsNone(second["selected"])
        self.assertEqual(second["clip"]["assetId"],"a")
        self.assertEqual(run("storyInbox",mode="images")["total"],1)
        repeated=run("storyFiles",dryRun=False,files=args["files"],**stamp(final))
        self.assertEqual(repeated["revision"],final["revision"])
        with self.assertRaises(ValueError):
            run("storyFiles",dryRun=False,**args)
        run("undo",**stamp(final))
        self.assertEqual(run("story",full=True)["shots"][0]["resources"][0]["status"],"pending")

    def test_motion_mcp_transaction(self):
        def run(action, **params):
            return mcp_server._call_tool("wsmotion_cut", dict(
                project="cut", port=self.port, request=dict(action=action, **params)))

        state = run("inspect", summary=True)
        target = "layer:one"
        edits = [dict(op="animate", target=target, path="transform.x",
                      expression="base+move*smooth(u)", params={"move": 90}, end=1)]
        args = dict(edits=edits, revision=state["revision"], fingerprint=state["fingerprint"])
        probe = dict(target=target, paths=["transform.x"], times=[0, .2, 1])
        preview = run("edit", dryRun=True, **args)["motion"]
        self.assertEqual(run("motion", **probe)["motion"][0]["values"], [0,0,0])
        updated = run("edit", **args)
        readback = run("motion", **probe)["motion"][0]
        self.assertEqual(readback["keyCount"], 26)
        self.assertEqual(readback["metrics"], preview[0]["metrics"])
        self.assertAlmostEqual(readback["values"][1], 9.36)
        self.assertEqual(readback["values"][-1], 90)
        with self.assertRaises(ValueError):
            run("edit", **args)
        undo = run("undo", revision=updated["revision"])
        self.assertEqual(run("motion", **probe)["motion"][0]["keyCount"], 0)
        run("redo", revision=undo["revision"])
        self.assertEqual(run("motion", **probe)["motion"][0], readback)

    def test_read_only_motion_feedback(self):
        before = self.call("inspect", summary=True)
        audio = self.call("rhythm", target="audio:bg", start=0, end=.5)
        self.assertTrue(audio["silent"])
        self.assertIsNone(audio["regularPulseBpm"])
        edits = [dict(op="addLayer", layer=dict(id="probe", type="solid", width=40, height=40, out=1)),
                 dict(op="animate", target="layer:probe", path="transform.x",
                      expression="-100+ref(time)", reference=dict(target="audio:bg",path="pulse"),
                      dynamics=dict(frequency=4,damping=.8))]
        check = self.call("motionCheck", target="layer:probe", edits=edits, start=0, end=.4)
        self.assertTrue(check["dryRun"])
        self.assertEqual(check["spans"]["outside"], [[0,10]])
        self.assertEqual(before, self.call("inspect",summary=True))

    def test_workspace_live_views(self):
        from motionforge import workspace
        _, sid, _ = self.tab()
        args = dict(project="cut", port=self.port)
        sessions = workspace.inspect("sessions", path="sessions", **args)
        self.assertIn(sid, str(sessions["data"]))
        self.assertEqual(workspace.inspect("sessions", path="sessions", since=sessions["cursor"], **args),
                         {"unchanged": True})
        for area in ("gradeJob", "exportJob"):
            self.assertIn("data", workspace.inspect(area, **args))

    def test_selected_round_trip(self):
        before = read_spec(self.spec)
        ws, sid, snap = self.tab()
        self.tab(self.alt)
        self.tab()
        self.assertEqual(len(self.call("sessions")["sessions"]), 2)
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            self.call("state")
        with self.assertRaisesRegex(ValueError, "wrong version"):
            self.call("state", self.alt, sessionId=sid)

        def command(op, **params):
            result = self.pool.submit(self.call, "control", sessionId=sid, seq=snap["seq"],
                                      commandId=op, op=op, **params)
            message = json.loads(ws.recv(timeout=2))
            self.assertEqual(message["sessionId"], sid)
            snap["seq"] += 1
            if op == "seek":
                snap["frame"] = message["value"]
            else:
                doc = self.call("inspect", summary=True)
                snap.update(revision=doc["revision"], fingerprint=doc["fingerprint"])
            ws.send(json.dumps(dict(commandId=op, ok=True, state=snap)))
            ack = result.result(timeout=3)
            self.assertTrue(ack["ok"])
            return ack["state"]

        self.assertEqual(command("seek", value=20)["frame"], 20)
        state = self.call("state", sessionId=sid)
        args = {k:state[k] for k in ("sessionId","seq","revision","fingerprint")}
        args.update(key=state["selected"][0], frames=12)
        preview = self.call("extendSelected", **args, dryRun=True)
        self.assertEqual(preview["proposed"][0]["end"], 2.48)
        self.assertEqual(read_spec(self.spec), before)
        args.update(previewId=preview["previewId"], dryRun=False)
        with self.assertRaises(ValueError):
            self.call("extendSelected", **dict(args, frames=10))
        pending = self.pool.submit(self.call, "extendSelected", **args)
        verify = json.loads(ws.recv(timeout=2))
        self.assertEqual(verify["op"], "verify")
        snap["seq"] += 1
        ws.send(json.dumps(dict(commandId=verify["commandId"], ok=True, state=snap)))
        commit = pending.result(timeout=3)
        self.assertEqual(command("refresh")["revision"], 1)
        with self.assertRaises(ValueError):
            self.call("extendSelected", **args)
        changed = read_spec(self.spec)
        self.assertEqual(changed["compositions"]["main"]["layers"][0].pop("out"), 2.48)
        changed["compositions"]["main"]["layers"][0]["out"] = 2
        self.assertEqual(changed, before)
        self.assertEqual(self.call("inspect", self.alt, target="layer:one")["rows"][0]["end"], 2)
        self.call("undo", revision=commit["revision"], fingerprint=commit["fingerprint"])
        self.assertEqual(read_spec(self.spec), before)

    def test_extend_once_and_undo(self):
        ws, sid, snap = self.tab()
        result = self.pool.submit(self.call, "extend", frames=12)
        for op in ("verify", "refresh"):
            message = json.loads(ws.recv(timeout=4))
            self.assertEqual(message["op"], op)
            self.assertEqual(message["sessionId"], sid)
            if op == "refresh":
                current = self.call("inspect", summary=True)
                snap.update(revision=current["revision"], fingerprint=current["fingerprint"])
            snap["seq"] += 1
            ws.send(json.dumps(dict(state=snap, commandId=message["commandId"], ok=True)))
        result = result.result(timeout=4)
        self.assertTrue(result["refreshed"])
        self.assertTrue(result["undo"])
        self.assertEqual(result["revision"], 1)
        self.assertEqual(self.call("inspect", target="layer:one")["rows"][0]["end"], 2.48)
        self.assertEqual(self.call("context")["lastEdit"]["changed"], ["layer:one"])
        from motionforge.handoff import quick_handoff
        self.assertEqual(quick_handoff("cut", tasks=server.TASKS)["lastEdit"]["operation"], "extend")
        self.assertFalse(self.call("undo", revision=1)["canUndo"])

    def test_extend_disconnect_after_commit(self):
        ws, sid, snap = self.tab()
        args = dict(frames=12, sessionId=sid, requestId="extend-offline")
        result = self.pool.submit(self.call, "extend", **args)
        message = json.loads(ws.recv(timeout=4))
        snap["seq"] += 1
        ws.send(json.dumps(dict(state=snap, commandId=message["commandId"], ok=True)))
        self.assertEqual(json.loads(ws.recv(timeout=4))["op"], "refresh")
        ws.close()
        result = result.result(timeout=4)
        self.assertTrue(result["ok"])
        self.assertFalse(result["refreshed"])
        self.assertEqual(result["receipt"]["state"], "verified")
        self.assertTrue(self.call("extend", **args)["replayed"])
        self.assertTrue(self.call("receipt", requestId=args["requestId"])["matchesCurrent"])
        with self.assertRaises(ValueError):
            self.call("extend", **dict(args, frames=13))
        self.assertEqual(self.call("inspect")["revision"], 1)

    def test_context_incremental_and_apply(self):
        start = self.call("context")
        token = start["cursor"]
        self.assertTrue(self.call("context", since=token)["unchanged"])
        for bad in ("../", "f"*24):
            with self.assertRaises(ValueError):
                self.call("context", since=bad)
        with self.assertRaises(ValueError):
            self.call("context", self.alt, since=token)
        known = start["fingerprint"]
        self.assertEqual(self.call("inspect", ifFingerprint=known), {"unchanged": True, "revision": 0})
        edits = [dict(op="trim", target="layer:one", end=2.48)]
        with self.assertRaises(ValueError):
            self.call("apply", edits=edits, revision=0)
        with self.assertRaises(ValueError):
            self.call("apply", edits=edits+[dict(op="delete", target="layer:missing")],
                      revision=0, fingerprint=known)
        self.assertFalse(self.call("inspect", summary=True)["canUndo"])
        updated = self.call("apply", edits=edits, revision=0, fingerprint=known)
        self.assertEqual(updated["before"], token)
        self.assertEqual(updated["revision"], 1)
        self.assertNotIn("unchanged", self.call("inspect", ifFingerprint=known))
        self.assertTrue(self.call("inspect", ifFingerprint=updated["fingerprint"])["unchanged"])
        delta = self.call("context", since=token)
        self.assertEqual(delta["changes"], {"layer:one":"changed"})
        self.assertEqual(updated["cursor"], delta["cursor"])
        self.assertNotIn("brief", delta)
        with self.assertRaises(ValueError):
            self.call("apply", edits=edits, revision=0, fingerprint=known)
        self.call("undo", revision=1)
        self.assertTrue(self.call("context", since=token)["unchanged"])
        (self.spec.parent.parent / "00-brief.md").write_text("## 当前接手状态\n改字幕", encoding="utf-8")
        delta = self.call("context", since=token)
        self.assertIn("00-brief.md", delta["notes"])
        self.assertIn("改字幕", delta["brief"])

    def test_replaced_media_invalidates_context(self):
        from motionforge.studio.agent_context import affected_times
        token = self.call("context")["cursor"]
        with (self.spec.parent / "test.cube").open("a", encoding="utf-8") as stream:
            stream.write("# file changed\n")
        result = self.call("context", since=token)
        self.assertIn("mediaFiles", result["sections"])
        self.assertIsNone(affected_times(self.spec, read_spec(self.spec), token, 8))

    def test_quick_and_discovery(self):
        import io
        from contextlib import redirect_stdout
        from motionforge import __main__ as cli
        with patch.dict("os.environ", MOTIONFORGE_MCP_FULL="0"):
            slim = mcp_server.advertised_tools()
            self.assertLess(len(json.dumps(slim)), len(json.dumps(mcp_server.TOOLS)))
        with patch.dict("os.environ", MOTIONFORGE_MCP_FULL="1"):
            self.assertEqual(mcp_server.advertised_tools(), mcp_server.TOOLS)
        self.assertIn("extend", self.call("describe", topic="schema")["properties"]["action"]["enum"])
        with redirect_stdout(io.StringIO()) as buf:
            self.assertEqual(cli.main(["quick", "status", "--port", str(self.port)]), 0)
        self.assertTrue(json.loads(buf.getvalue())["running"])
        self.call("edit", revision=0, edits=[dict(op="trim", target="layer:one", end=2.48)])
        with redirect_stdout(io.StringIO()) as buf:
            self.assertEqual(cli.main(["quick", "undo", "cut", "--port", str(self.port)]), 0)
        self.assertTrue(json.loads(buf.getvalue())["canRedo"])

    def test_selection_changed_during_commit(self):
        ws, sid, snap = self.tab()
        args = dict(sessionId=sid, seq=1, key="layer:one", frames=12, revision=0, fingerprint=snap["fingerprint"])
        preview = self.call("extendSelected", **args, dryRun=True)
        pending = self.pool.submit(self.call, "extendSelected", **args, dryRun=False, previewId=preview["previewId"])
        verify = json.loads(ws.recv(timeout=2))
        snap.update(seq=2, selected=["layer:two"])
        ws.send(json.dumps(dict(commandId=verify["commandId"], ok=False, state=snap)))
        with self.assertRaisesRegex(ValueError, "409"):
            pending.result(timeout=3)
        self.assertFalse(self.call("inspect", summary=True)["canUndo"])

    def test_disconnect_stale_timeout(self):
        ws, sid, snap = self.tab()
        args = dict(sessionId=sid, seq=1, commandId="test", op="pause")
        with patch.object(sessions, "TIMEOUT", .05), self.assertRaisesRegex(ValueError, "504"):
            self.call("control", **args)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.call("control", **args)
        with patch.object(sessions, "TTL", 0), self.assertRaisesRegex(ValueError, "stale"):
            self.call("state")
        ws.send(json.dumps(dict(state=dict(snap, seq=2, busy=True))))
        with self.assertRaisesRegex(ValueError, "busy"):
            self.call("control", **dict(args, seq=2, commandId="other"))
        ws.close()
        self.assertNotEqual(sid, self.tab()[1])
        with self.assertRaisesRegex(ValueError, "disconnected"):
            self.call("state", sessionId=sid)

    def test_controls_and_guards(self):
        ws, sid, snap = self.tab()
        for op, value in [("select", ["layer:one"]), ("panel", "grade"), ("panel", "media"),
                          ("panel", "lut"), ("panel", "neural"), ("panel", "sound"), ("zoom", 4),
                          ("play", None), ("pause", None)]:
            command_id = f"{op}-{snap['seq']}"
            args = dict(sessionId=sid, seq=snap["seq"], commandId=command_id, op=op, value=value)
            pending = self.pool.submit(self.call, "control", **args)
            message = json.loads(ws.recv(timeout=2))
            self.assertEqual((message["op"], message["value"]), (op, value))
            with self.assertRaisesRegex(ValueError, "409"):
                self.call("control", **args)
            snap["seq"] += 1
            if op == "panel":
                snap["panel"] = value
            ws.send(json.dumps(dict(commandId=command_id, state=snap, ok=op!="play",
                                    reason="media blocked" if op=="play" else "")))
            result = pending.result(timeout=3)
            self.assertEqual(result["ok"], op!="play")
            with self.assertRaisesRegex(ValueError, "stale"):
                self.call("control", **dict(args, commandId="old"))
        with self.assertRaisesRegex(ValueError, "422"):
            self.call("control", sessionId=sid, seq=snap["seq"], commandId="bad", op="script")
        for frames in (26, 230):
            with self.assertRaises(ValueError):
                self.call("extendSelected", sessionId=sid, seq=snap["seq"], revision=0,
                          fingerprint=snap["fingerprint"], key="layer:one", dryRun=True, frames=frames)
        self.assertFalse(self.call("inspect", summary=True)["canUndo"])

    def test_offline_versions_review(self):
        self.assertEqual(self.call("sessions")["sessions"], [])
        edit = dict(revision=0, edits=[dict(op="trim", target="layer:one", end=2.48)])
        self.call("edit", self.alt, dryRun=True, **edit)
        self.call("edit", self.alt, **edit)
        self.assertEqual(self.call("inspect", self.alt, target="layer:one")["rows"][0]["end"], 2.48)
        self.call("undo", self.alt, revision=1)
        self.call("saveVersion", name="新稿", revision=0)
        self.assertIn("新稿", str(self.call("versions")))
        sheet = self.call("review")
        change = dict(action="add", id="review01", frame=12, text="测试", revision=sheet["revision"],
                      fingerprint=sheet["fingerprint"])
        self.call("reviewChange", change=change)
        self.assertEqual(self.call("review")["notes"][0]["frame"], 12)
        with self.assertRaisesRegex(ValueError, "409"):
            self.call("reviewChange", change=change)

    def test_lightweight_project_probe(self):
        from motionforge import __main__ as cli
        url = f"http://127.0.0.1:{self.port}/?project=cut"
        code, brief = cli._http_json(url.replace("/?", "/api/project?brief=1&"))
        self.assertEqual(code, 200)
        self.assertNotIn("spec", brief)
        self.assertEqual(brief["revision"], 0)
        result = dict(url=url, action="started", projectId="cut",
                      validation=dict(project=str(self.spec), valid=True), health={"pid":1})
        with patch.object(cli, "ensure_studio", return_value=result):
            self.assertTrue(mcp_server._call_tool("wsmotion_studio_start", {})["apiReady"])
            self.assertIn("health", mcp_server._call_tool("wsmotion_studio_start", {"details":True}))
        self.assertFalse(self.call("inspect", summary=True)["canUndo"])

    def test_schema_and_diagnostics(self):
        schema = mcp_server.TOOLS[0]["inputSchema"]["properties"]["request"]["properties"]
        self.assertEqual(set(schema["action"]["enum"]), set(cut_agent.ACTIONS))
        for fields in cut_agent.ACTIONS.values():
            self.assertFalse(set(fields.split()) - schema.keys())
        info = self.call("diagnostics")
        self.assertEqual(info["loadedSignature"], info["diskSignature"])
        self.assertEqual(info["studio"]["signature"], info["diskSignature"])
        for action in ("exportStatus", "cancelExport"):
            with self.assertRaisesRegex(ValueError, "404"):
                self.call(action, job="nonexistent")

    def test_mcp_update_and_lut(self):
        package = self.root/"motionforge"
        shutil.copytree(mcp_server.ROOT/"motionforge", package,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".cache"))
        proc = subprocess.Popen([sys.executable, "-X", "utf8", "-m", "motionforge.studio.mcp_server"],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=self.root,
                                encoding="utf-8")
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.wait, 10)
        self.addCleanup(proc.stdin.close)

        def rpc(request=None):
            args = dict(port=self.port, project="cut") if request else dict(port=self.port, details=True)
            if request:
                args.update(request=request)
            name = "wsmotion_cut" if request else "wsmotion_studio_status"
            msg = dict(jsonrpc="2.0", id=1, method="tools/call", params=dict(name=name, arguments=args))
            proc.stdin.write(json.dumps(msg)+"\n")
            proc.stdin.flush()
            result = json.loads(proc.stdout.readline())["result"]
            self.assertFalse(result["isError"], str(result)[:300])
            return json.loads(result["content"][0]["text"])

        cli = subprocess.run([sys.executable, "-X", "utf8", "-m", "motionforge", "cut", self.alt,
                              "--port", str(self.port), "--request", '{"action":"sessions"}'],
                             cwd=self.root, encoding="utf-8", capture_output=True, check=True, timeout=30)
        self.assertEqual(json.loads(cli.stdout), {"sessions":[]})
        def handoff(*options):
            result = subprocess.run([sys.executable, "-X", "utf8", "-m", "motionforge",
                                     "handoff", self.alt, *options], cwd=self.root, encoding="utf-8",
                                    capture_output=True, check=True, timeout=30)
            return json.loads(result.stdout)
        saved = handoff("--checkpoint")
        self.assertEqual(saved["projectId"], self.alt)
        self.assertTrue(handoff("--since", saved["cursor"])["unchanged"])
        self.assertTrue(rpc(dict(action="context", since=rpc(dict(action="context"))["cursor"]))["unchanged"])
        first = rpc()["mcp"]
        self.assertEqual(first, rpc()["mcp"])
        rpc(dict(action="inspect", summary=True))
        rpc(dict(action="edit", revision=0, dryRun=True, edits=[dict(op="trim", target="layer:one", end=2.48)]))
        self.assertTrue(Path(rpc(dict(action="listen", seconds=.2))["audio"]).is_file())
        source = package/"studio/cut_agent.py"
        code = source.read_text(encoding="utf-8")
        source.write_text(code.replace('return {"actions": ACTIONS', 'return {"updated": True, "actions": ACTIONS'),
                          encoding="utf-8")
        second = rpc()["mcp"]
        self.assertTrue(rpc(dict(action="describe", details=True))["updated"])
        self.assertNotEqual(first["pid"], second["pid"])
        self.assertEqual(second, rpc()["mcp"])
        self.assertNotEqual(first["loadedSignature"], second["loadedSignature"])
        start = rpc(dict(action="begin", target="audio:bg"))
        params = dict(action="revise", since=start["cursor"], requestId="wire",
                      sets={"audio:bg":{"gainDb":-5}}, check=False)
        draft = subprocess.run([sys.executable, "-X", "utf8", "-m", "motionforge", "cut", "cut",
                               "--port", str(self.port), "--request", json.dumps(params)],
                               cwd=self.root, encoding="utf-8", capture_output=True, check=True, timeout=30)
        trial = json.loads(draft.stdout)
        self.assertTrue(trial["dryRun"])
        result = rpc(dict(params, dryRun=False, previewId=trial["previewId"]))
        self.assertTrue(result["verified"])
        self.assertEqual(result["saved"]["audio:bg"], {"gainDb":-5})
        delta = rpc(dict(action="begin", target="audio:bg", mode="delta", since=start["cursor"]))
        self.assertTrue(delta["delta"])
        self.assertEqual(delta["rows"][0]["item"]["gainDb"], -5)
        self.assertEqual(rpc(dict(action="undo", revision=result["revision"]))["revision"], 2)
