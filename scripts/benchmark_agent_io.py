"""Compare local Agent tool calls and JSON sizes on synthetic edits.

Run python -m scripts.benchmark_agent_io at the repository root. No model,
external service, customer content or account log is needed.
"""
import json
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from motionforge.agent_output import compact
from motionforge.handoff import quick_handoff
from motionforge.io import atomic_json, read_spec
from motionforge.shot_plan import review_plan
from motionforge.studio import review, review_rounds, review_thread, server
from motionforge.studio.cut_brief import review_page
from motionforge.studio.mcp_server import _call_tool
from motionforge.studio.review import fingerprint
from motionforge.workspace import guide
from scripts.probe_agent_continuity import write_sources
from tests.test_shot_plan import ShotPlanTests
from tests.test_workbench import Workbench

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def workbench():
    test = Workbench()
    try:
        test.setUp()
        yield test
    finally:
        test.doCleanups()


def measure(edit, flow):
    with workbench() as test:
        operations = []

        def call(action, **params):
            request = dict(action=action, **params)
            result = test.cut(**request)
            operations.append((action, len(compact(request)), len(compact(result))))
            return result

        focus = dict(target=edit["target"], fields=list(edit.get("values", {})) or ["assetId"])
        separate = flow in ("separate", "existing_apply")
        trial = flow in ("separate", "new_split")
        if separate:
            handoff = quick_handoff("coast", tasks=test.tasks)
            operations.append(("handoff", len("handoff coast"), len(compact(handoff))))
            state = call("inspect", summary=True)
            call("inspect", **focus)
        else:
            state = call("begin", **focus)
        patch = dict(revision=state["revision"], fingerprint=state["fingerprint"],
                     edits=[edit], requestId="probe01")
        if trial:
            call("edit", dryRun=True, **patch)
            assert read_spec(test.spec) == test.doc
        action = "edit" if trial else "apply"
        if separate:
            commit = call(action, **patch)
            assert commit["receipt"]["state"] == "verified"
            ack = call("inspect", **focus)
        else:
            ack = call(action, verify=True, **patch)
            assert ack["verified"] and ack["state"] == "verified"
        saved = read_spec(test.spec)
        assert ack["revision"] == 1 and fingerprint(saved) == ack["fingerprint"]
        assert ack["rows"][0]["key"] == focus["target"]
        if edit["op"] == "set":
            assert ack["rows"][0]["item"] == edit["values"]
        else:
            assert ack["rows"][0]["end"] == edit["end"]
        assert test.cut("undo", revision=1)["revision"] == 2
        assert read_spec(test.spec) == test.doc
        return dict(calls=len(operations), requests=sum(i for _, i, _ in operations),
                    responses=sum(o for _, _, o in operations), steps=operations), saved


def verify_window():
    """Use real synthetic sources and an installed font for the render check."""
    with workbench() as test:
        for layer in test.doc["compositions"]["main"]["layers"]:
            if layer.get("type") == "text":
                layer["text"] = "Coast"
        atomic_json(test.spec, test.doc)
        write_sources(test.spec)
        test.reopen()
        state = test.cut("begin", target="layer:caption1", fields=["text"])
        edit = dict(op="set", target="layer:caption1", values={"text": "High tide"})
        ack = test.cut("apply", verify=True, edits=[edit], requestId="preview",
                       fingerprint=state["fingerprint"], revision=state["revision"])
        assert ack["verified"]
        result = _call_tool("wsmotion_project_contact_sheet",
                            dict(project="coast", validate=True, since=ack["before"], maxEdge=640))
        assert result["validation"]["valid"] and result["scope"] == "changed", result
        assert result["times"] and all(6 <= t < 12 for t in result["times"])
        assert Path(result["output"]).is_file()
        test.cut("undo", revision=ack["revision"])
        assert read_spec(test.spec) == test.doc
        return dict(valid=True, scope=result["scope"], times=result["times"])


def stage_message(test, key, text):
    """Stage a selected clip in a temporary review sheet without any queue or network."""
    message = server.MotionMessage(
        text=text, kind="audio", clipId="sfx", seconds=1,
        cut=server.CutContext(selected=["audio:sfx"]), destination=review_thread.tag("synthetic"),
        fingerprint=fingerprint(read_spec(test.spec)))
    now = datetime.now(timezone.utc)
    notes, context = review_rounds.motion_note(server.ProjectStore(test.spec), "coast", message, now)
    item = review.Round(id=key, createdAt=now.isoformat(), fingerprint=message.fingerprint,
                        notes=notes, motion=context, state="queued", thread=message.destination)
    path = review_thread.sheet_path(test.tasks, "coast")
    sheet = review.read_sheet(path, "coast")
    sheet.rounds.append(item)
    sheet.revision += 1
    atomic_json(path, sheet.model_dump())
    return path


def entry_sizes():
    """Same target, operation and user intent. Count the local read/reply protocol too."""
    selected = ["audio:sfx"]
    reference = None
    results = {}
    for route in ("direct", "studioSeparate", "studioSelected"):
        received = {}
        with workbench() as test, patch.object(review_thread, "current_thread", return_value="synthetic"):
            if route != "direct":
                text = "请关闭选中的音效轨"
                path = stage_message(test, "ticket", text)
                port = 8765 if route == "studioSelected" else None
                received["read"] = review_thread.receipt(test.tasks, "coast", "ticket", begin_port=port)
                assert received["read"]["text"] == text
            if route == "studioSelected":
                state = received["read"]["begin"]
            else:
                state = received["begin"] = test.cut("begin", target=selected)
            assert state["rows"][0]["key"] == selected[0]
            edit = dict(op="set", target=selected[0], values={"enabled": False})
            ack = received["apply"] = test.cut("apply", edits=[edit], requestId="entry-1", verify=True,
                                               revision=state["revision"], fingerprint=state["fingerprint"])
            assert ack["verified"] and ack["rows"][0]["item"]["enabled"] is False
            if route != "direct":
                received["reply"] = review_thread.receipt(test.tasks, "coast", "ticket", "已关闭音效轨")
                assert review.read_sheet(path, "coast").rounds[0].state == "received"
            saved = read_spec(test.spec)
            assert reference is None or saved == reference
            reference = saved
            test.cut("undo", revision=ack["revision"])
            assert read_spec(test.spec) == test.doc
            steps = {k: len(compact(v)) for k, v in received.items()}
            results[route] = dict(calls=len(steps), responses=sum(steps.values()), steps=steps)
    return results


def review_sizes():
    rounds = [dict(id=f"{i:032x}", state="received", acknowledged=True,
                   notes=[dict(text="第3秒开始的字幕不要改，背景音乐降3分贝。")],
                   motion=dict(kind="audio", project="demo", seconds=3.0, id="bg"),
                   reply="已完成，字幕保留。") for i in range(80)]
    sheet = dict(projectId="demo", revision=42, fingerprint="a"*64, notes=[{"text":"验收"}], rounds=rounds)
    page = review_page(sheet, {})
    delta = review_page(sheet, dict(since=page["cursor"]))
    assert page["notes"] == sheet["notes"] and delta == {"unchanged": True}
    return dict(old=len(compact(sheet)), first_page=len(compact(page)), repeat=len(compact(delta)))


def plan_sizes():
    with tempfile.TemporaryDirectory(dir=ROOT / "tasks/_cache") as tmp:
        path = Path(tmp) / "plan.json"
        shot = ShotPlanTests.shot
        rows = [dict(shot, id=f"s{i}", proposed="dreamina") for i in range(80)]
        rows += [shot, dict(shot, id="p03", override="用户要求手绘效果")]
        path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        full = review_plan(path)
        short = review_plan(path, summary=True)
        selected = review_plan(path, selected=["p03"])
        repeat = review_plan(path, since=short["cursor"])
        assert repeat["unchanged"]
        for result in short, selected, repeat:
            assert result["needsReview"] == ["p02"] and result["overridden"] == ["p03"]
        return dict(total=short["total"], groups=len(short["groups"]), full=len(compact(full)),
                    summary=len(compact(short)), selected=len(compact(selected)), repeat=len(compact(repeat)))


def compare():
    sizes = {}
    for name, edit in [
        ("audio", dict(op="set", target="audio:sfx", values={"enabled": False})),
        ("caption", dict(op="set", target="layer:caption1", values={"text": "海风来了"})),
        ("trim", dict(op="trim", target="layer:b", end=11.5)),
    ]:
        sizes[name] = {}
        reference = None
        for flow in ("separate", "existing_apply", "new_split", "new_apply"):
            sizes[name][flow], saved = measure(edit, flow)
            if reference is not None:
                assert reference == saved
            reference = saved
    sizes["review"] = review_sizes()
    sizes["core"] = len(guide("core"))
    sizes["shotPlan"] = plan_sizes()
    sizes["validation"] = verify_window()
    sizes["entry"] = entry_sizes()
    return sizes


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O so all checks are active")
    print(compact(compare()))
