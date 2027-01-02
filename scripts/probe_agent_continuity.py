"""Opt-in cold read of a fictional sequence using the signed-in ChatGPT CLI.

Run from the repo root with python -m scripts.probe_agent_continuity --run.
No customer inputs. Without --run this only checks local fixture preparation.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import wave
from unittest.mock import patch
from uuid import uuid4

from motionforge import delegation, workspace
from motionforge.io import atomic_json
from motionforge.studio import cut_agent, server
from motionforge.studio.review import fingerprint
from tests.test_workbench import coast


def write_sources(spec):
    """Generate a small local video and two silent audio files for the coast fixture."""
    import av
    import numpy as np
    with av.open(str(spec.parent/"wave.mp4"), "w") as out:
        stream = out.add_stream("libx264", rate=24)
        stream.width, stream.height = 96, 54
        stream.pix_fmt = "yuv420p"
        for index in range(24*24):
            rgb = np.zeros((54,96,3), dtype=np.uint8)
            rgb[:,:,2] = index % 256
            out.mux(stream.encode(av.VideoFrame.from_ndarray(rgb, format="rgb24")))
        out.mux(stream.encode())
    for name in ("voice.wav","fx.wav"):
        with wave.open(str(spec.parent/name),"wb") as sound:
            sound.setparams((1,2,24000,0,"NONE",""))
            sound.writeframes(bytes(12*2*24000))


def fixture(tasks):
    doc = coast()
    spec = tasks / "coast/project/spec.json"
    atomic_json(spec, doc)
    write_sources(spec)
    with patch.object(server, "TASKS", tasks):
        cut_agent.execute("coast", dict(action="remember", requestId="D1", fingerprint=fingerprint(doc),
                          options=dict(kind="decision", text="采用第二处，标题与这处画面一起。声音和总长不变。",
                                       targets=["layer:b","layer:title"], focus="layer:b",
                                       keep=["duration","audio:voice","audio:sfx","layer:caption1"])))
        doc = deepcopy(doc)
        doc["compositions"]["main"]["layers"][3]["transform"]["x"] = 106
        atomic_json(spec, doc)
        return workspace.inspect("sequence", "coast", fields=["key","name","startFrame","endFrame",
                                                           "assetId","text","transform","handles"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="Use the ChatGPT CLI for fictional text checks")
    args = parser.parse_args()
    cache = server.TASKS / "_cache"
    cache.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=cache) as temp:
        snapshot = fixture(Path(temp).resolve())
    if not args.run:
        print(json.dumps(dict(rows=snapshot["total"], facts=len(snapshot["facts"]))))
        return
    specs = [
        ("接着改刚才那镜，把标题改成《潮起》，保留我手调的部分。"
         "给出实际画面 key、文字层 key、当前手调的 x 数值和新文案。", "layer:b|layer:title|106|潮起"),
        ("将两段画面的原切点向后移 8 帧，声音不动。给出新切点、前段长度、后段长度、总长，均为帧。", "152|152|136|288")]
    batch = uuid4().hex[:10]

    def check(indexes):
        objective = ("只根据当前工程和用户原话定位对象、试算预期结果。未执行修改。"
                     "按题序，每题只给 observations 一项。每项仅将所问的四个值用 | 连接，不要标签或额外空格。")
        payload = dict(base="coast", objective=objective+"\n"+"\n".join(specs[i][0] for i in indexes),
                       facts=snapshot)
        key = "probe-"+batch+"-"+"".join(map(str, indexes))
        record = delegation.receipt("run", key, payload)
        replay = delegation.receipt("run", key, payload)
        assert replay["replayed"] and replay["input"] == record["input"]
        answer = record.get("result", {}).get("observations", [])
        return dict(id=key, state=record["state"], answer=answer, correct=answer == [specs[i][1] for i in indexes],
                    model=record["model"], effort=record["effort"], usage=record.get("usage"))

    for groups in ([[0,1]], [[0],[1]]):
        start = time.monotonic()
        with ThreadPoolExecutor(len(groups)) as pool:
            results = list(pool.map(check, groups))
        print(json.dumps(dict(seconds=round(time.monotonic()-start,3), results=results), ensure_ascii=False))
        if not all(r["correct"] for r in results):
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
