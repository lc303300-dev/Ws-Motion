"""Offline end-to-end measurements for successive and batched timeline changes.

Run python -m scripts.benchmark_agent_batch. All assets, decisions, undo
histories and previews live in independent temporary coast fixtures.
"""
import hashlib
from unittest.mock import patch

from motionforge import __main__ as cli
from motionforge.agent_output import compact
from motionforge.handoff import handoff
from motionforge.io import atomic_json, read_spec
from motionforge.studio import review, review_thread
from motionforge.studio.mcp_server import _call_tool
from scripts.benchmark_agent_io import stage_message, workbench
from scripts.probe_agent_continuity import write_sources


def media(test):
    doc = test.doc
    for row in doc["compositions"]["main"]["layers"]:
        if row["type"] == "text":
            row["text"] = "Coast"
    atomic_json(test.spec, doc)
    write_sources(test.spec)
    test.reopen()


def delta_sizes():
    with workbench() as test:
        media(test)
        brief = test.spec.parent.parent / "00-brief.md"
        brief.write_text("海岸宣传片，画面和对白已确认。音效随审阅意见调整，保留全部原始素材、项目时长和标题位置。", encoding="utf-8")
        test.remember(target="layer:a", targets=["layer:a"], keep=["duration","audio:voice"],
                      text="保留旁白、字幕和总时长。只需要调整指定音效，不改变同期声。")
        select = dict(target="audio:sfx", fields=["gainDb"])
        current = test.cut("begin", **select)
        previous = current["cursor"]
        full, incremental = [], []
        for i in range(1, 6):
            ack = test.cut("revise", since=previous, requestId=f"gain-{i}", dryRun=False,
                           sets={"audio:sfx":{"gainDb": -i}})
            assert ack["verified"] and ack["check"]["valid"] and ack["check"]["listen"]
            page = test.cut("begin", **select)
            changes = test.cut("begin", mode="delta", since=previous, **select)
            assert changes["delta"] and changes["rows"] == page["rows"]
            assert changes["cursor"] == page["cursor"] and changes["revision"] == i
            for k in changes.get("clearedHandoff", []):
                current["handoff"].pop(k)
            current["handoff"].update(changes.get("handoff", {}))
            assert page["handoff"] == current["handoff"]
            assert page["summary"] == current["summary"]
            full.append(len(compact(page)))
            incremental.append(len(compact(changes)))
            previous = page["cursor"]
        for revision in range(5, 10):
            test.cut("undo", revision=revision)
        assert read_spec(test.spec) == test.doc
        return dict(rounds=len(full), full=sum(full), incremental=sum(incremental), steps=list(zip(full, incremental)))


def message_sizes():
    """Five rounds on the same selection. Include each read, acknowledgement and reply."""
    totals, reference = {}, None
    for route in ("direct", "studio", "studioDelta"):
        with workbench() as test, patch.object(review_thread, "current_thread", return_value="synthetic"):
            media(test)
            test.remember(target="layer:a", targets=["layer:a"], keep=["duration", "audio:voice"],
                          text="保留旁白和总时长，不要改动对白。")
            prior, steps, results = None, [], []
            for i in range(1, 6):
                key = f"gain-{i}"
                message = f"请把选中音效调到 -{i} dB，保留旁白。"
                if route == "direct":
                    options = dict(since=prior, mode="delta") if prior else {}
                    page = received = test.cut("begin", target=["audio:sfx"], **options)
                else:
                    path = stage_message(test, key, message)
                    received = review_thread.receipt(test.tasks, "coast", key, begin_port=8765,
                                                     since=prior if route == "studioDelta" else None)
                    assert received["text"] == message and received["cut"]["selected"] == ["audio:sfx"]
                    page = received["begin"]
                assert bool(page.get("delta")) == (i > 1 and route != "studio")
                assert page["rows"][0]["key"] == "audio:sfx"
                prior = page["cursor"]
                ack = test.cut("revise", since=prior, requestId=key, dryRun=False,
                               sets={"audio:sfx": {"gainDb": -i}})
                assert ack["verified"] and ack["check"]["valid"] and ack["check"]["listen"]
                assert ack["saved"]["audio:sfx"]["gainDb"] == -i and ack["revision"] == i
                steps.extend([len(compact(received)), len(compact(ack))])
                results.append(read_spec(test.spec))
                if route != "direct":
                    reply = review_thread.receipt(test.tasks, "coast", key, f"已调至 -{i} dB。")
                    steps.append(len(compact(reply)))
                    latest = review.read_sheet(path, "coast").rounds[-1]
                    assert latest.id == key and latest.acknowledged and latest.state == "received"
            assert reference is None or results == reference
            reference = results
            for revision in range(5, 10):
                test.cut("undo", revision=revision)
            assert read_spec(test.spec) == test.doc
            totals[route] = dict(calls=len(steps), responses=sum(steps), steps=steps)
    return totals


def history_sizes():
    with workbench() as test:
        for index in range(30):
            test.remember(rid=f"D{index:02d}", target="layer:b", targets=["layer:b"], keep=[],
                          text=f"镜头二第{index+1}轮的构图意见，仅适用于这处画面。")
        test.remember(rid="voice", target="audio:voice", targets=["audio:voice"],
                      keep=["audio:voice"], text="此处对白已确认，保持原音量。", focus=None)
        test.remember(rid="theme", targets=[], keep=[], focus=None, text="全片使用同一组品牌字。")
        all_history = handoff("coast", tasks=test.tasks, compact=True)["continuity"]["facts"]
        page = test.cut("begin", target="audio:voice")
        focused = page["handoff"]["facts"]
        assert [f["requestId"] for f in focused] == ["voice", "theme"]
        assert page["handoff"]["otherFacts"] == 30 and "needsReview" not in page["handoff"]
        assert test.cut("facts", key="D00")["facts"] == [all_history[0]]
        return dict(active=len(all_history), related=len(focused), full=len(compact(all_history)),
                    selected=len(compact(focused)), entireBegin=len(compact(page)))


def review_edits(flow):
    from motionforge.renderer.skia_engine import Renderer
    tiles, pixels = {}, {}
    render = cli.render_contact_sheet
    rgba = Renderer.rgba

    def capture_pixels(renderer, t, **options):
        data = rgba(renderer, t, **options)
        pixels[t] = hashlib.sha256(data).digest()
        return data

    def capture(*args, **kw):
        result = render(*args, **kw)
        for timestamp in result.get("times", []):
            tiles[timestamp] = [result["tileSize"][k] for k in ("width", "height")]
        return result

    with (workbench() as test, patch.object(cli, "render_contact_sheet", capture),
          patch.object(Renderer, "rgba", capture_pixels)):
        layers = test.doc["compositions"]["main"]["layers"]
        sets = {}
        for i in range(4):
            layers.append(dict(id=f"sub{i}", type="text", fontId="body", text=f"Line {i}",
                               **{"in": i*2, "out": i*2+1}))
            sets[f"layer:sub{i}"] = {"text":f"Scene {i+1}"}
        sets.update({"audio:voice":{"gainDb":-2}, "audio:sfx":{"enabled":False}})
        media(test)
        steps, frames = [], []
        versions = 0

        def call(action, **params):
            if action == "sheet":
                req = dict(project="coast", **params)
                result = _call_tool("wsmotion_project_contact_sheet", req)
            else:
                req = dict(action=action, **params)
                result = test.cut(**req)
            steps.append((action, len(compact(req)), len(compact(result))))
            return result

        for group in ([{key:v} for key,v in sets.items()] if flow == "individual" else [sets]):
            fields = sorted({k for values in group.values() for k in values})
            start = call("begin", target=list(group), fields=fields)
            rid = f"batch-{versions}"
            if flow == "revise":
                saved = call("revise", since=start["cursor"], requestId=rid, dryRun=False, sets=group)
                assert saved["verified"] and saved["check"]["valid"] and saved["check"]["listen"]
                assert saved["saved"] == group
                sheet = saved["check"]
            else:
                edits = [dict(op="set", target=k, values=v) for k,v in group.items()]
                saved = call("apply", revision=start["revision"], fingerprint=start["fingerprint"],
                             edits=edits, requestId=rid, verify=True)
                assert saved["verified"]
                sheet = call("sheet", validate=True, since=saved["before"], fingerprint=saved["fingerprint"])
                assert sheet["validation"]["valid"]
            versions += 1
            assert saved["revision"] == versions
            while True:
                frames.extend(sheet.get("times", []))
                offset = sheet.get("coverage", {}).get("nextOffset")
                if offset is None:
                    break
                sheet = call("sheet", since=saved["before"], offset=offset, fingerprint=saved["fingerprint"])
        document = read_spec(test.spec)
        assert len(frames) == 12 and len(set(frames)) == 12
        for i in range(versions):
            test.cut("undo", revision=versions + i)
        assert read_spec(test.spec) == test.doc
        metrics = dict(calls=len(steps), requests=sum(t[1] for t in steps),
                       responses=sum(t[2] for t in steps), revisions=versions, frames=len(frames), steps=steps)
        assert set(tiles) == set(frames) == set(pixels)
        metrics["minTile"] = min(tiles.values())
        return metrics, document, tiles, pixels


def compare():
    results = {"successive":delta_sizes(), "history":history_sizes(), "messages":message_sizes()}
    baseline = None
    for flow in ("individual", "batchedApply", "revise"):
        metrics, doc, tiles, pixels = review_edits(flow)
        if baseline is not None:
            assert doc == baseline[0] and tiles.keys() == baseline[1].keys()
            if flow == "revise":
                for t, (w, h) in baseline[1].items():
                    assert tiles[t][0] >= w and tiles[t][1] >= h, (t, tiles[t], w, h)
                assert pixels == baseline[2]
                metrics["identicalFrames"] = len(pixels)
        else:
            baseline = doc, tiles, pixels
        results[flow] = metrics
    return results


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O so all checks are active")
    print(compact(compare()))
