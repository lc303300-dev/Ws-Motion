"""Exercise Studio at its browser and disk entry points using a disposable Edge profile."""

import argparse
import contextlib
import hashlib
import json
import os
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import urlopen

from fontTools import subset
from fontTools.ttLib import TTFont
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

from motionforge.io import atomic_json
from motionforge.renderer.skia_engine import Renderer
from motionforge.schema import load_project, read_spec


BASE = Path(__file__).resolve().parents[1]


def until(check, seconds=12):
    deadline = time.perf_counter() + seconds
    last = None
    while time.perf_counter() < deadline:
        try:
            if (value := check()):
                return value
        except (OSError, RuntimeError, ValueError) as error:
            last = error
        time.sleep(.04)
    raise TimeoutError(f"Timed out waiting for {check}; last error: {last}")


def read_url(url):
    with urlopen(url, timeout=3) as response:
        return json.loads(response.read().decode("utf-8"))


class Browser:
    def __init__(self, connection):
        self.conn = connection
        self.id = 0
        self.errors = []

    def cdp(self, method, **params):
        self.id += 1
        self.conn.send(json.dumps({"id": self.id, "method": method, "params": params}))
        while True:
            event = json.loads(self.conn.recv(timeout=12))
            if event.get("method") == "Runtime.exceptionThrown":
                self.errors.append(event["params"]["exceptionDetails"].get("exception", {}).get("description", event["params"]))
            if event.get("id") == self.id:
                if "error" in event:
                    raise RuntimeError(event["error"])
                return event.get("result", {})

    def js(self, expression, wait=False):
        result = self.cdp("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=wait)
        if "exceptionDetails" in result:
            raise RuntimeError(result["exceptionDetails"].get("exception", {}).get("description", expression))
        return result.get("result", {}).get("value")

    def point(self, selector, fraction=.5):
        return self.js(f"""(() => {{let r=document.querySelector({json.dumps(selector)}).getBoundingClientRect();
            return [r.left+r.width*{fraction},r.top+r.height/2];}})()""")

    def mouse(self, point, action, *, pressed=True, count=1):
        self.cdp("Input.dispatchMouseEvent", type=action, x=point[0], y=point[1],
                 button="left" if action != "mouseMoved" else "none", buttons=int(pressed), clickCount=count)

    def click(self, point, count=1):
        self.mouse(point, "mousePressed", count=count)
        self.mouse(point, "mouseReleased", pressed=False, count=count)

    def drag(self, start, end):
        self.mouse(start, "mousePressed")
        self.mouse(end, "mouseMoved")
        self.mouse(end, "mouseReleased", pressed=False)

    def wait(self, condition, seconds=12):
        try:
            return until(lambda: self.js(condition), seconds)
        except TimeoutError as error:
            state = self.js("[document.title,document.querySelector('#save-status')?.textContent,document.querySelector('#preview')?.dataset]")
            raise RuntimeError(f"{condition}: {state}, {self.errors}") from error


def ws_metrics(url, stop):
    samples = []
    with connect(url.replace("http:", "ws:") + "/ws/viewport", max_size=15_000_000, open_timeout=5,
                 proxy=None) as client:
        for i, t in enumerate((2.3, 3.3, 4.1, .4, 1.7, 3.8, .2, 2.1, 4.5, 3.3)):
            sent = time.perf_counter()
            client.send(json.dumps({"cmd": "seek", "t": min(t, stop - .1), "scale": .5, "requestId": i}))
            frame = json.loads(client.recv(timeout=15))
            while frame.get("type") == "reload":
                frame = json.loads(client.recv(timeout=15))
            pixels = client.recv(timeout=15)
            assert frame["requestId"] == i and pixels[:2] == b"\xff\xd8", (frame, type(pixels))
            if i >= 2:
                samples.append(round((time.perf_counter() - sent) * 1000, 2))
    return {"milliseconds": samples, "medianMs": round(statistics.median(samples), 2), "maxMs": max(samples)}


def populate(source, target):
    shutil.copytree(source.parent / "assets", target.parent / "assets", ignore=shutil.ignore_patterns(".cache"))
    doc = read_spec(source)
    system_font = Path(os.environ["WINDIR"]) / "Fonts/msyhbd.ttc"
    path = target.parent / "assets/studio-subset.ttf"
    with TTFont(system_font, fontNumber=0) as font:
        reducer = subset.Subsetter()
        reducer.populate(text="长安中轴时代走廊")
        reducer.subset(font)
        font.save(path)
    doc["fonts"]["title"]["subsetFile"] = "assets/studio-subset.ttf"
    atomic_json(target, doc)


def browser_exports(browser):
    results = {}
    browser.click(browser.point("#export-link"))
    browser.wait("!!document.querySelector('#export:not(:disabled)')")
    for kind, timeout in (("mp4", 60), ("aep", 155)):
        browser.js(f"""(() => {{
            const format = document.querySelector('#format');
            format.value = {json.dumps(kind)};
            format.dispatchEvent(new Event("change"));
            if (format.value === 'aep') document.querySelector('#export-engine').value = 'legacy';
        }})()""")
        browser.click(browser.point("#export"))
        browser.wait("!document.querySelector('#export').disabled", timeout)
        summary = browser.js("document.querySelector('#export-message').textContent")
        if not summary.startswith("质检通过"):
            raise RuntimeError(f"{kind}: {summary}")
        results["ae" if kind == "aep" else kind] = summary.removeprefix("质检通过 · ")
    return results


def edit_project(browser, spec, url, *, full):
    browser.cdp("Runtime.enable")
    browser.cdp("Page.enable")
    browser.cdp("Emulation.setDeviceMetricsOverride", width=1440, height=940, deviceScaleFactor=1, mobile=False)
    browser.cdp("Page.navigate", url=url)
    browser.wait("document.querySelector('#preview')?.dataset.scale === '1'")
    doc = read_spec(spec)
    initial = next(layer for layer in doc["compositions"]["main"]["layers"] if layer["id"] == "hero")
    old_title_x = initial["transform"]["x"]
    browser.click(browser.point(".ruler .timeline-track", .52))
    browser.wait("Number(document.querySelector('#preview').dataset.frame) > 3 && document.querySelector('#preview').dataset.scale === '1'")
    pos = browser.point('#gizmo polygon[data-layer="hero"]')
    browser.click(pos)
    browser.wait("document.querySelector('#gizmo polygon.selected')?.dataset.layer === 'hero'")
    browser.click(browser.point(".stage-area", .005))
    browser.wait("""document.querySelector('#preview').dataset.selected === '' &&
        !document.querySelector('#gizmo .selected, #gizmo [data-action], #timeline .selected') &&
        document.querySelector('#clip-actions').hidden""")
    scale = browser.js("document.querySelector('#gizmo').getScreenCTM().a")
    browser.js("""window.motionCheck=[]; document.querySelector('#gizmo').addEventListener('pointermove', () => {
        const t=performance.now(); requestAnimationFrame(() => motionCheck.push(performance.now()-t));
    }, { capture:true });""")
    browser.drag(pos, (pos[0] + 20 * scale, pos[1]))

    def title_x():
        return next(layer["transform"]["x"] for layer in read_spec(spec)["compositions"]["main"]["layers"]
                    if layer["id"] == "hero")

    until(lambda: abs(title_x() - (old_title_x + 20)) < .2)
    browser.wait("document.querySelector('#preview').dataset.revision==='1' && document.querySelector('#preview').dataset.scale==='1'")
    drag_ms = browser.js("Math.max(...motionCheck)")
    width = browser.js("document.querySelector('.ruler .timeline-track').getBoundingClientRect().width")
    route_key = '.keyframe[data-layer="route"][data-key-index="1"]'
    browser.click(browser.point("#view-layers"))
    browser.js("document.querySelector('.show-keys[data-keys=route]').click()")
    browser.js(f"document.querySelector('{route_key}').scrollIntoView({{block:'center'}})")
    start = browser.point(route_key)
    browser.drag(start, (start[0] + width * .2 / doc["meta"]["duration"], start[1]))

    function = lambda: next(layer for layer in read_spec(spec)["compositions"]["main"]["layers"] if layer["id"] == "route")
    before = next(layer for layer in doc["compositions"]["main"]["layers"] if layer["id"] == "route")["trim"]["end"]["k"][1]["t"]
    until(lambda: abs(function()["trim"]["end"]["k"][1]["t"] - before - .2) < .04)
    browser.wait("document.querySelector('#preview').dataset.revision==='2' && document.querySelector('#preview').dataset.scale==='1'")
    revised = function()["trim"]["end"]["k"][1]["t"]
    report = {"movedPx": round(title_x() - old_title_x, 3), "retimedSeconds": round(revised - before, 4),
              "gizmoPaintDelayMs": round(drag_ms, 2)}
    if not full:
        report["exports"] = browser_exports(browser)
        return report
    browser.click(browser.point("#undo"))
    until(lambda: function()["trim"]["end"]["k"][1]["t"] == before)
    browser.wait("!document.querySelector('#redo').disabled")
    browser.click(browser.point("#redo"))
    until(lambda: function()["trim"]["end"]["k"][1]["t"] == revised)

    pos = browser.point('#gizmo polygon[data-layer="hero"]')
    browser.click(pos)
    pos = browser.point('#gizmo polygon[data-layer="hero"]')
    browser.click(pos, count=2)
    browser.wait("document.activeElement?.className === 'inline-editor'")
    browser.cdp("Input.insertText", text="长安中轴\n龘字走廊")
    browser.js("document.activeElement.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',ctrlKey:true,bubbles:true}))")
    browser.wait("document.querySelector('#font-notice').textContent.includes('已切换完整字体')")
    browser.wait("document.querySelector('#preview').dataset.revision==='5' && document.querySelector('#preview').dataset.scale==='1'")
    ts = browser.js("Number(document.querySelector('#preview').dataset.frame)")
    digest = browser.js("""(async()=>{ const c = document.querySelector('#preview');
        const bytes = c.getContext('2d').getImageData(0,0,c.width,c.height).data;
        return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))).map(x=>x.toString(16).padStart(2,'0')).join(''); })()""", wait=True)
    with Renderer(load_project(spec), spec.parent) as renderer:
        same = digest == hashlib.sha256(renderer.rgba(ts)).hexdigest()

    changed = read_spec(spec)
    changed["meta"]["title"] += " · 热重载"
    started = time.perf_counter()
    atomic_json(spec, changed)
    browser.wait("document.querySelector('#project-name').textContent.endsWith('热重载') && document.querySelector('#preview').dataset.revision==='6'")
    reload_ms = round((time.perf_counter() - started) * 1000, 2)
    browser.click(browser.point("#play"))
    browser.wait("document.querySelector('#ram-status').textContent === 'RAM 预览播放中'", 25)
    browser.wait(f"Number(document.querySelector('#preview').dataset.frame) > {ts + .15}"
                 " && document.querySelector('#preview').dataset.scale === '0.25'", 5)
    browser.wait("document.querySelector('.ram-cache-range')?.getBoundingClientRect().width > 0")
    browser.js("""(() => {
        const menu = document.querySelector('#preview-quality');
        menu.value = 'half';
        menu.dispatchEvent(new Event('change', {bubbles:true}));
    })()""")
    browser.wait(f"Number(document.querySelector('#preview').dataset.frame) > {ts + .15}"
                 " && document.querySelector('#preview').dataset.scale === '0.5'"
                 " && document.querySelector('.ram-cache-range')?.getBoundingClientRect().width > 0", 10)
    browser.click(browser.point("#play"))
    browser.wait("document.querySelector('#preview').dataset.scale === '1'")
    assert browser.js("Boolean(document.querySelector('.ram-cache-range'))")
    changed["meta"]["title"] += " · 清缓存"
    atomic_json(spec, changed)
    browser.wait("document.querySelector('#preview').dataset.revision === '7'")
    assert browser.js("!document.querySelector('.ram-cache-range')")
    report.update(pixelExact=same, externalReloadMs=reload_ms, rareGlyphFallback=True, undoRedo=True,
                  ramPlayback=True, previewQualityAndCacheBar=True, ws=ws_metrics(url, doc["meta"]["duration"]),
                  browserErrors=browser.errors)
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--project", default=BASE / "tasks/golden/project/spec.json", type=Path)
    cli.add_argument("--delivery", default=BASE / "tasks/golden/04-deliver/studio-verify.json", type=Path)
    cli.add_argument("--handoff", action="store_true", help="Apply the two UI edits to the supplied handoff task")
    args = cli.parse_args()
    cache = BASE / "tasks/_cache"
    cache.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        candidates = [Path(os.environ.get("ProgramFiles(x86)", "C:/Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
                      Path(os.environ["ProgramFiles"]) / "Google/Chrome/Application/chrome.exe"]
    elif sys.platform == "darwin":
        candidates = [Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
                      Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
                      Path("/Applications/Chromium.app/Contents/MacOS/Chromium")]
    else:
        candidates = [Path("/usr/bin/google-chrome"), Path("/usr/bin/chromium"), Path("/usr/bin/microsoft-edge")]
    engine = next(path for path in candidates if path.is_file())
    with tempfile.TemporaryDirectory(dir=cache, prefix="studio-", ignore_cleanup_errors=True) as td:
        directory = Path(td)
        spec = args.project.resolve(strict=True) if args.handoff else directory / "project/spec.json"
        if not args.handoff:
            populate(args.project.resolve(strict=True), spec)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        with (directory / "studio.log").open("w+", encoding="utf-8", errors="replace") as log, contextlib.ExitStack() as stack:
            studio = subprocess.Popen([sys.executable, "-m", "motionforge", "studio", str(spec), "--port", str(port)],
                                      cwd=BASE, stdout=log, stderr=log, encoding="utf-8")
            stack.callback(studio.wait, 10)
            stack.callback(studio.terminate)
            profile = directory / "edge"
            edge_options = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "encoding": "utf-8"}
            if os.name == "nt":
                edge_options["creationflags"] = subprocess.CREATE_NO_WINDOW
            edge = subprocess.Popen([str(engine), "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={profile}",
                                     "--disable-background-networking", "--no-first-run", "about:blank"],
                                    **edge_options)
            stack.callback(edge.wait, 10)
            stack.callback(edge.terminate)
            try:
                until(lambda: read_url(url + "/api/project"), 18)
                cdp_port = until(lambda: (profile / "DevToolsActivePort").read_text(encoding="utf-8").splitlines()[0])
                tabs = read_url(f"http://127.0.0.1:{cdp_port}/json/list")
                with connect(next(tab["webSocketDebuggerUrl"] for tab in tabs if tab["type"] == "page"),
                             max_size=16_000_000, proxy=None) as connection:
                    browser = Browser(connection)
                    try:
                        result = edit_project(browser, spec, url, full=not args.handoff)
                    finally:
                        with contextlib.suppress(ConnectionClosed):
                            browser.cdp("Browser.close")
                    edge.wait(timeout=10)
            except (TimeoutError, RuntimeError, AssertionError) as error:
                log.seek(0)
                raise RuntimeError(f"{error}\n{log.read()[-4500:]}") from error
    result["pass"] = (result["gizmoPaintDelayMs"] < 30 and (args.handoff or result["pixelExact"]
                      and result["externalReloadMs"] < 1000 and not result["browserErrors"]))
    atomic_json(args.delivery, result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(not result["pass"])


if __name__ == "__main__":
    raise SystemExit(main())
