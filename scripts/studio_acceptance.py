"""Exercise Studio at its browser and disk entry points using a disposable Edge profile."""

import argparse
import contextlib
import hashlib
import json
import os
import random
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
            state = self.js("""[document.title,document.querySelector('#save-status')?.textContent,
                              {...document.querySelector('#preview')?.dataset},
                              document.querySelector('#preview-engine')?.value,
                              document.querySelector('#preview-quality')?.value]""")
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
    """Submit each actual form and check the resulting files, not a previous status."""
    from py_aep import parse

    browser.click(browser.point("#export-link"))
    browser.wait("!!document.querySelector('#export:not(:disabled)')")
    latest = browser.js("location.origin + '/api/export/latest' + location.search")

    def submit(selector, kind, field, timeout):
        previous = (read_url(latest)["job"] or {}).get("jobId")
        browser.click(browser.point(selector))
        browser.wait("!document.querySelector('#export').disabled", timeout)
        job = read_url(latest)["job"]
        if (not job or job["jobId"] == previous or job["format"] != kind or job["status"] != "done"
                or not job["verification"]["pass"]):
            raise RuntimeError(f"{kind}: " + browser.js("document.querySelector('#export-message').textContent"))
        output = Path(job["render"][field])
        if output.suffix.lower() != "." + kind or not output.is_file() or not output.stat().st_size:
            raise RuntimeError(f"Missing {kind} output: {output}")
        return job

    movie = submit("#export", "mp4", "output", 60)
    info = movie["verification"]["video"]
    if not info["shortGop"] or not info["fastStart"]:
        raise RuntimeError("MP4 is missing short keyframe intervals or the front index")
    browser.click(browser.point("#export-aep"))
    browser.wait("document.querySelector('#bundle-dialog').open && !document.querySelector('#bundle-ok').disabled")
    if not browser.js("document.querySelector('#bundle-format').value === 'aep' && "
                      "document.querySelector('#export-engine').value === 'direct'"):
        raise RuntimeError("Editable AEP is not the default")
    ae = submit("#bundle-ok", "aep", "aep", 155)["render"]
    actual = parse(Path(ae["aep"])).project.compositions
    retained = sum(ae["layers"].values()) - len(ae["bakedLayers"])
    if (ae["engine"] != "direct" or not ae["editable"] or not actual
            or sum(len(comp.layers) for comp in actual) < retained):
        raise RuntimeError("AEP did not retain the editable layers")
    return {"mp4": movie["render"]["output"], "ae": ae["aep"], "nativeLayers": retained,
            "bakedLayers": ae["bakedLayers"], "keyframes": info["keyframes"]}


def local_player(browser, movie):
    """Use the exported file on disk, independent of Studio's preview and Range server."""
    import av

    with av.open(movie) as media:
        stream = media.streams.video[0]
        frames, fps = stream.frames, float(stream.average_rate)
    # Use only the disposable full acceptance project for this local page.
    page = movie.parent / "player.html"
    page.write_text('<!doctype html><body><video width="480" muted preload="auto"></video>', encoding="utf-8")
    browser.cdp("Page.navigate", url=page.as_uri())
    browser.wait("location.protocol === 'file:' && !!document.querySelector('video')")
    browser.js("window.v=document.querySelector('video'); v.src=" + json.dumps(movie.as_uri()))
    browser.wait("v.readyState >= 2 || !!v.error")
    if browser.js("!!v.error"):
        raise RuntimeError(browser.js("v.error.message"))
    positions = [frames - 1, 0, *random.Random(405).sample(range(1, frames - 1), min(22, frames - 2))]
    browser.js("""window.seekFrame = (index, fps) => new Promise((resolve, reject) => {
      const start = performance.now();
      let ready, shown;
      const timer = setTimeout(() => reject(Error('Missing seek or display at frame ' + index)), 8000);
      function complete() {
        if (ready == null || shown == null) return;
        clearTimeout(timer);
        resolve([ready, shown]);
      }
      function display(_, frame) {
        if (Math.round(frame.mediaTime * fps) !== index) return v.requestVideoFrameCallback(display);
        shown = performance.now() - start;
        complete();
      }
      v.onseeked = () => { ready = performance.now() - start; complete(); };
      v.requestVideoFrameCallback(display);
      v.currentTime = (index + .2) / fps;
    })""")
    values = [browser.js(f"seekFrame({index},{fps})", wait=True) for index in positions]
    ready, shown = zip(*values)
    return {"seeks": len(values), "seekMedianMs": round(statistics.median(ready), 2),
            "seekMaxMs": round(max(ready), 2), "displayMedianMs": round(statistics.median(shown), 2),
            "displayMaxMs": round(max(shown), 2)}


@contextlib.contextmanager
def controls_server(spec, port):
    """Limit the test instance to temporary projects, independent of the user's Studio."""
    import asyncio
    from threading import Thread

    import uvicorn
    from motionforge.studio.server import create_app

    app = create_app(spec, tasks=spec.parents[2])
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error",
                                         ws="websockets-sansio", ws_per_message_deflate=False))
    def serve():
        # On Windows, a browser switching pages can reset the Proactor transport during shutdown.
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop if os.name == "nt" else None) as runner:
            runner.run(server.serve())

    thread = Thread(target=serve, daemon=True)
    thread.start()
    try:
        until(lambda: server.started)
        yield
    finally:
        server.should_exit = True
        thread.join(10)


def check_workspace_header(browser, width):
    """Top-level workspaces keep the project library inside the brand menu."""
    assert browser.js("""(()=>{
        const buttons=[...document.querySelectorAll('.toolbar .workspace-left button,'+
            '.workspace-switch button,.workspace-actions button')]
            .filter(b=>b.offsetWidth && getComputedStyle(b).visibility!=='hidden');
        const rects=buttons.map(b=>b.getBoundingClientRect());
        const center=q('.workspace-switch').getBoundingClientRect();
        return buttons[0]===q('#studio-menu-button') && !q('#workspace-back') &&
            !q('.toolbar').innerText.includes('项目库') && !q('#library-link').offsetWidth &&
            q('#studio-menu #library-link').pathname==='/projects' &&
            rects[0].x<=24 && rects[0].y>=0 && rects[0].y<20 && rects[0].height>=30 &&
            Math.abs(center.left+center.right-innerWidth)<=2 &&
            rects.every((r,i)=>r.left>=0 && r.right<=innerWidth+1 &&
                buttons[i].contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2)) &&
                rects.slice(i+1).every(t=>t.left>=r.right-.5 || t.right<=r.left+.5 ||
                    t.top>=r.bottom-.5 || t.bottom<=r.top+.5));
    })()"""), (width, browser.js("""[...document.querySelectorAll('.toolbar button')].filter(b=>b.offsetWidth)
       .map(b=>[b.id||b.getAttribute('aria-label'),b.offsetLeft,b.offsetTop,b.offsetWidth,b.offsetHeight])"""))


def check_creation(browser, url, resize):
    """Exercise draft isolation, the board return path and grouped ads using only temporary projects."""
    def enter(path, condition):
        browser.cdp("Page.navigate", url=url + "/?mode=story&" + path)
        browser.wait(condition)
        browser.js("""window.q=s=>document.querySelector(s);
            window.hit=e=>{
                const r=e.getBoundingClientRect();
                return r.width>0 && e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
            };
            window.typeDraft=v=>{
                const t=q('.drama-text');
                t.value=v;
                t.dispatchEvent(new Event('input',{bubbles:true}));
            }""")

    def click(selector):
        browser.wait(f"q('{selector}') && hit(q('{selector}'))")
        browser.click(browser.point(selector))

    def back(label):
        browser.wait(f"q('#workspace-back')?.ariaLabel==='返回{label}'")
        assert browser.js("""(()=>{
            const b=q('#workspace-back'), r=b.getBoundingClientRect();
            return hit(b) && r.x>=0 && r.x<=24 && r.y>=0 && r.y<20 && r.height>=30 &&
                b===q('.workspace-left').firstElementChild;
        })()"""), label
        click("#workspace-back")

    enter("project=controls", """document.querySelector('#drama-mode')?.ariaPressed==='true'
        && document.querySelector('.drama-text') && !document.querySelector('dialog[open]')""")
    assert browser.js("document.querySelectorAll('.d-tile').length===5")
    browser.js("typeDraft('本集草稿')")
    click("#ad-mode")
    browser.wait("q('#ad-mode').ariaPressed==='true' && q('.drama-text')?.ariaLabel==='创意脚本'")
    assert browser.js("!q('.d-shelf') && !q('.drama-text').value && !hit(q('#production'))")
    assert browser.js("[...document.querySelectorAll('.d-edition [data-stage]')].map(b=>b.textContent)") == [
        "创意脚本", "镜头卡", "即梦 AI 脚本"]
    browser.js("typeDraft('广告片草稿')")
    widths = [1280, 820, 681, 680, 621, 620, 546, 545, 391, 390, 320]
    for width in widths:
        resize(width)
        check_workspace_header(browser, width)
        assert browser.js("""(()=>{
            const r=q('#creation-switch').getBoundingClientRect();
            return Math.abs(r.left+r.right-innerWidth)<=2 && ['#drama-mode','#ad-mode','#board-mode',
                '.ad-assets','.d-import','.d-save','.d-next'].every(s=>hit(q(s)));
        })()"""), width
    click("#board-mode")
    browser.wait("q('#drama').hidden && hit(q('#production')) && !hit(q('#creation-switch'))")
    assert browser.js("q('#empty').textContent.includes('广告片 01')")
    click("#production")
    browser.wait("q('.production[open]') && !q('.production .finish')")
    back("分镜画布")
    back("广告片创作")
    browser.wait("q('.drama-text')?.value==='广告片草稿'")
    click("#drama-mode")
    browser.wait("q('.drama-text')?.value==='本集草稿' && !!q('.d-tile[data-kind=voice]')")
    resize(1100)
    enter("project=ad-controls&production=ad&stage=execution", "document.querySelectorAll('.ad-tile').length===2")
    assert browser.js("[...document.querySelectorAll('.ad-tile')].map(b=>b.dataset.code)") == ["02", "13A"]
    click(".ad-tile")
    assert browser.js("q('.ad-info').innerText.includes('镜 04') && !!q('.ad-edit')")
    click("[data-view=prompt]")
    browser.wait("q('.ad-save')?.textContent==='已核对'")
    # Select a different reference without navigating away from the group's prompt.
    browser.js("""window.previewIs=id=>q('.ad-hero img')?.src.includes('/media/'+id+'?');
        window.promptField=q('.ad-prompt');
        window.originalPrompt=promptField.value;
        window.editPrompt=text=>{
            const field=q('.ad-prompt');
            field.value=text;
            field.dispatchEvent(new Event('input',{bubbles:true}));
        };
        editPrompt('未保存的提示词')""")
    assert browser.js("previewIs('window') && document.querySelectorAll('.ad-version').length===1")
    click(".ad-chip + .ad-chip")
    assert browser.js("""previewIs('door') && q('.ad-chip + .ad-chip').ariaPressed==='true' &&
        q('.ad-prompt')===promptField && !document.querySelector('dialog[open]')""")
    resize(390, 844)
    click(".ad-version + .ad-version")
    assert browser.js("""previewIs('earlier') && q('.ad-version[data-picked]').ariaPressed==='false' &&
        hit(q('.ad-accept')) && q('.ad-prompt')===promptField""")
    click(".ad-accept")
    browser.wait("previewIs('earlier') && q('.ad-accept')?.hidden && q('#drama').ariaBusy==='false'")
    assert browser.js("q('.ad-prompt').value==='未保存的提示词' && q('.ad-chip + .ad-chip').ariaPressed==='true'")
    assert browser.js("""fetch('/api/story/drama?project=ad-controls&episode='+encodeURIComponent('测试样片'))
        .then(r=>r.json()).then(({episode})=>episode.ad.prompts['02']===originalPrompt &&
            episode.materials.map(c=>c.assetId))""", wait=True) == ["window", "earlier"]
    browser.js("editPrompt(originalPrompt)")
    resize(1100)
    click(".ad-chip")
    assert browser.js("previewIs('window') && document.querySelectorAll('.ad-version').length===1")
    click("#board-mode")
    back("广告片创作")
    browser.wait("q('.ad-prompt') && q('.ad-save')?.textContent==='已核对'")
    click(".ad-deliver")
    browser.wait("!!q('.ad-checklist')")
    assert browser.js("[...document.querySelectorAll('.ad-checklist input:enabled')].map(c=>c.value)") == ["13A"]
    click(".drama-pop .d-dismiss")
    assert browser.js("q('.ad-save').textContent==='已核对'")
    back("镜头卡")
    click(".ad-script")
    click(".ad-line-image")
    back("文字稿")
    assert browser.js("document.querySelectorAll('.ad-copy').length===3")
    # A second editor changes the plan while this tab has a draft, including a deleted bridge.
    browser.js("""(async()=>{
        const fields=document.querySelectorAll('.ad-copy');
        for (const [i,text] of ['手向前推开窗','保留这个动作'].entries()){
            fields[i].value=text;
            fields[i].dispatchEvent(new Event('input',{bubbles:true}));
        }
        const api='/api/story/drama?project=ad-controls';
        window.adPlan=async()=> (await fetch(api+'&episode='+encodeURIComponent('测试样片'))).json();
        const {episode,revision,fingerprint}=await adPlan(), [first,,last]=episode.ad.rows;
        const rows=[{...first,camera:'缓推',action:'打开窗户'}, {...last,action:'海浪拍岸'}];
        for(const dryRun of [true,false]){
            const body={episode:'测试样片',production:'ad',revision,fingerprint,dryRun,edits:[{op:'storyAd',rows}]};
            const result=await fetch(api,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
            if(!result.ok)throw Error(await result.text());
        }
    })()""", wait=True)
    browser.wait("q('.drama-warning')?.textContent.includes('保留这个动作')")
    assert browser.js("q('.ad-copy').readOnly && q('.drama-warning').textContent.includes('打开窗户')")
    click(".drama-warning button:last-child")
    click(".d-save")
    browser.wait("!q('.drama-warning') && q('.d-save')?.hidden && q('#drama').ariaBusy!=='true'")
    assert browser.js("adPlan().then(r=>r.episode.ad.rows.map(v=>[v.code,v.action,v.camera||'']))", wait=True) == [
        ["02", "手向前推开窗", "缓推"], ["13A", "海浪拍岸", ""]]
    back("镜头卡")
    click(".ad-assets")
    browser.wait("q('dialog[open] .ad-folders')?.value==='all'")
    click(".d-folder-bar > button")
    browser.wait("q('.d-folder-back')?.ariaLabel==='返回素材'")
    resize(375, 280)
    assert browser.js("""(()=>{
        const pop=q('.drama-pop'), back=q('.d-folder-back');
        pop.scrollTop=pop.scrollHeight;
        const p=pop.getBoundingClientRect(), r=back.getBoundingClientRect();
        return pop.scrollTop>0 && hit(back) && r.x>=p.x && r.x-p.x<32 && r.y>=p.y && r.y-p.y<32;
    })()""")
    click(".d-folder-back")
    resize(1100)
    browser.wait("q('dialog[open] .ad-folders')?.value==='all'")
    click(".drama-pop .d-dismiss")
    back("创意脚本")
    browser.wait("q('.drama-text')?.ariaLabel==='创意脚本'")
    browser.js("typeDraft('从审阅返回时保留此草稿')")
    click("#review-link")
    browser.wait("document.body.classList.contains('reviewing') && document.querySelector('#review-back')?.ariaLabel==='返回剧情'")
    browser.click(browser.point("#review-back"))
    browser.wait("document.querySelector('.drama-text')?.value==='从审阅返回时保留此草稿'")
    # Opening the same project card preserves the editor, without a separate resume shortcut.
    browser.click(browser.point("#studio-menu-button"))
    browser.wait("document.querySelector('#studio-menu:popover-open #library-link')?.offsetWidth>0")
    browser.click(browser.point("#library-link"))
    browser.wait("document.querySelector('.project-card.editing .project-link')?.offsetWidth>0")
    assert browser.js("""!document.querySelector('#back, #nav-editor, .toolbar a') &&
        !document.body.innerText.includes('继续编辑') &&
        document.querySelector('.toolbar').firstElementChild.id==='studio-menu-button'""")
    browser.click(browser.point(".project-card.editing .project-link"))
    browser.wait("document.querySelector('.drama-text')?.value==='从审阅返回时保留此草稿'")
    return widths


def check_controls(browser, url):
    """Exercise the real toolbar, cut bin and audio picker without editing or exporting."""
    browser.cdp("Runtime.enable")
    browser.cdp("Page.enable")

    def resize(width, height=720):
        browser.cdp("Emulation.setDeviceMetricsOverride", width=width, height=height,
                    deviceScaleFactor=1, mobile=False)
        browser.js("new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(()=>done(true))))", wait=True)

    browser.cdp("Page.navigate", url=url + "/?mode=cut")
    browser.wait("document.querySelector('#cut-mode')?.getAttribute('aria-pressed')==='true'")
    browser.js("""window.q=s=>document.querySelector(s);
        window.inView=e=>{
            const r=e.getBoundingClientRect();
            return r.width>0 && e.contains(document.elementFromPoint(r.x+r.width/2,r.y+r.height/2));
        }""")
    widths = [941, 940, 691, 690, 621, 620, 546, 545, 391, 390, 375, 320]
    for width in widths:
        resize(width)
        check_workspace_header(browser, width)
        assert browser.js("""['review-link','export-link'].every(id=>{
            const el=document.getElementById(id),range=document.createRange();
            range.selectNodeContents(el);
            const r=el.getBoundingClientRect(),t=range.getBoundingClientRect();
            return inView(el) && !el.dataset.icon && t.width>=22 &&
                Math.abs(t.left+t.right-r.left-r.right)<2 && Math.abs(t.top+t.bottom-r.top-r.bottom)<=4;
        })"""), width
        if width > 940:
            assert browser.js("inView(q('#bin-import')) && !inView(q('#cut-side-toggle'))"), width
            continue
        assert browser.js("inView(q('#cut-side-toggle')) && !q('#cut-side').offsetWidth"), width
        browser.click(browser.point("#cut-side-toggle"))
        browser.wait("q('#cut-side-toggle').ariaExpanded==='true' && inView(q('#bin-import'))")
        assert browser.js("""q('#workspace-back').ariaLabel==='返回剪辑' && inView(q('#workspace-back')) &&
            !inView(q('#cut-side-toggle')) &&
            q('#cut-side').getBoundingClientRect().bottom <= q('.sequence').getBoundingClientRect().top"""), width
        if width % 2:
            for event in ("keyDown", "keyUp"):
                browser.cdp("Input.dispatchKeyEvent", type=event, key="Escape", code="Escape", windowsVirtualKeyCode=27)
        else:
            browser.click(browser.point("#workspace-back"))
        browser.wait("q('#cut-side-toggle').ariaExpanded==='false' && inView(q('.viewer'))")
        check_workspace_header(browser, width)
    resize(1100)
    browser.wait("inView(q('#bin-import')) && inView(q('.cut-panel'))")
    browser.cdp("Page.navigate", url=url + "/?mode=story&production=drama&stage=outline")
    browser.wait("!!document.querySelector('.d-tile[data-kind=voice]')")
    browser.click(browser.point(".d-tile[data-kind=voice]"))
    browser.wait("!!document.querySelector('dialog[open] .d-upload')")
    contrast = {}
    for width in (1100, 320):
        resize(width)
        ratio = browser.js("""(()=>{
            const el=document.querySelector('dialog[open] .d-upload'),s=getComputedStyle(el);
            if(parseFloat(s.fontSize)<12 || getComputedStyle(el,'::before').backgroundColor!==s.color) return 0;
            const lum=c=>c.match(/[0-9.]+/g).slice(0,3).map(x=>x/255)
                .map(x=>x<=.04045?x/12.92:((x+.055)/1.055)**2.4)
                .reduce((sum,x,i)=>sum+x*[.2126,.7152,.0722][i],.05);
            const a=lum(s.color),b=lum(s.backgroundColor);
            return Math.max(a,b)/Math.min(a,b);
        })()""")
        assert ratio >= 4.5, (width, ratio)
        contrast[width] = round(ratio, 2)
    story_widths = check_creation(browser, url, resize)
    return dict(cutWidths=widths, audioContrast=contrast, storyWidths=story_widths, browserErrors=browser.errors)


def check_versions(browser, spec):
    """Exercise version search and switch at the same playhead on a disposable project."""
    from motionforge.versions import create_version

    for name in ("交付 01", "交付 02", "配音调整", "竖版", "音乐调整"):
        create_version(spec, name)
    frame = browser.js("Number(document.querySelector('#preview').dataset.frame)")
    browser.click(browser.point("#versions-link"))
    browser.wait("document.querySelectorAll('#version-list .version-open').length === 6")
    browser.js("""(() => {
        const order = document.querySelector("#version-sort");
        order.value = 'recent'; order.dispatchEvent(new Event("change"));
    })()""")
    assert browser.js("""Array.from(document.querySelectorAll('#version-list time'), t=>t.dateTime)
        .every((t,i,all)=> !i || t <= all[i-1])""")
    browser.click(browser.point("#version-filter"))
    browser.cdp("Input.insertText", text="交付 02")
    browser.wait("document.querySelectorAll('#version-list .version-open').length===1")
    assert browser.js("document.querySelector('#version-list .version-open').title.startsWith('交付 02')")
    browser.cdp("Input.dispatchKeyEvent", type="keyDown", key="Enter", code="Enter", windowsVirtualKeyCode=13)
    browser.cdp("Input.dispatchKeyEvent", type="keyUp", key="Enter", code="Enter", windowsVirtualKeyCode=13)
    browser.wait("document.querySelector('#current-version')?.textContent === '交付 02' && "
                 f"Number(document.querySelector('#preview')?.dataset.frame) === {frame}")
    assert browser.js("new URLSearchParams(location.search).get('project').endsWith('/versions/交付 02')")


def edit_project(browser, spec, url, *, full):
    browser.cdp("Runtime.enable")
    browser.cdp("Page.enable")
    # A high-DPI preview requests the complete 1920px canvas. Explicitly select
    # Skia for the pixel and RAM checks regardless of the default GPU preference.
    browser.cdp("Emulation.setDeviceMetricsOverride", width=1440, height=940, deviceScaleFactor=3, mobile=False)
    browser.cdp("Page.addScriptToEvaluateOnNewDocument", source="""
        localStorage.setItem('motionforge.previewEngine','skia');
        localStorage.setItem('motionforge.previewQuality','sharp');
    """)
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
    browser.wait("document.title.includes('热重载') && document.querySelector('#preview').dataset.revision==='6'")
    reload_ms = round((time.perf_counter() - started) * 1000, 2)
    browser.js("""(() => {
        const menu = document.querySelector('#preview-quality');
        menu.value = 'quarter';
        menu.dispatchEvent(new Event('change', {bubbles:true}));
    })()""")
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
    browser.wait("document.querySelector('#play').dataset.icon === 'play' && document.querySelector('#preview').dataset.scale === '0.5'")
    assert browser.js("Boolean(document.querySelector('.ram-cache-range'))")
    changed["meta"]["title"] += " · 清缓存"
    atomic_json(spec, changed)
    browser.wait("document.querySelector('#preview').dataset.revision === '7'")
    assert browser.js("!document.querySelector('.ram-cache-range')")
    check_versions(browser, spec)
    report["versionSwitch"] = True
    exports = browser_exports(browser)
    report["localPlayer"] = local_player(browser, Path(exports["mp4"]))
    report["exports"] = {k: v for k, v in exports.items() if k not in {"mp4", "ae"}}
    report.update(pixelExact=same, externalReloadMs=reload_ms, rareGlyphFallback=True, undoRedo=True,
                  ramPlayback=True, previewQualityAndCacheBar=True, ws=ws_metrics(url, doc["meta"]["duration"]),
                  browserErrors=browser.errors)
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--project", default=BASE / "tasks/golden/project/spec.json", type=Path)
    cli.add_argument("--delivery", default=BASE / "tasks/golden/04-deliver/studio-verify.json", type=Path)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--handoff", action="store_true", help="Apply the two UI edits to the supplied handoff task")
    mode.add_argument("--controls", action="store_true", help="Check responsive controls and creation views on disposable projects")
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
        spec = args.project.resolve(strict=True) if args.handoff else directory / "tasks/acceptance/project/spec.json"
        if args.controls:
            from PIL import Image
            from motionforge.studio.cut_edits import compile_edits
            spec = directory / "tasks/controls/project/spec.json"
            blank = read_spec(BASE / "tasks/_template/project/spec.json")
            atomic_json(spec, blank)
            ad_spec = directory / "tasks/ad-controls/project/spec.json"
            ad_spec.parent.mkdir(parents=True)
            for asset, color in [("window", "blue"), ("door", "red"), ("earlier", "green")]:
                Image.new("RGB", (64, 36), color).save(ad_spec.parent / f"{asset}.png")
                blank.setdefault("assets", {})[asset] = dict(type="image", src=f"{asset}.png")
            rows = [dict(code="02",title="开窗",frames=75,refs=["first","second"]),dict(code="04",title="手部",frames=50,mode="bridge"),
                    dict(code="13A",title="海面",frames=100)]
            spot = dict(op="storyAd",episode="测试样片")
            ad, *_ = compile_edits(blank, [spot,
                                           dict(spot,op="storyCard",card=dict(id="first",kind="shot",name="窗",assetId="window")),
                                           dict(spot,op="storyCard",card=dict(id="second",kind="shot",name="门",assetId="door",
                                               candidates=[dict(taskId="old",assetId="earlier")])),
                                           dict(spot,rows=rows,prompts={"02":"先开窗，再切到手。","13A":"看向海面。"}),
                                           dict(spot,rows=[dict(rows[0],camera="平移"),*rows[1:]])])
            atomic_json(ad_spec, ad)
        elif not args.handoff:
            populate(args.project.resolve(strict=True), spec)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        with (directory / "studio.log").open("w+", encoding="utf-8", errors="replace") as log, contextlib.ExitStack() as stack:
            # Use an ephemeral app on a separate port. The Studio CLI is a
            # user-facing process and intentionally requires a visible terminal.
            stack.enter_context(controls_server(spec, port))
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
                        if args.controls:
                            result = check_controls(browser, url)
                        else:
                            result = edit_project(browser, spec, url, full=not args.handoff)
                    finally:
                        with contextlib.suppress(ConnectionClosed):
                            browser.cdp("Browser.close")
                # Disconnect DevTools before waiting for Chromium to release
                # its private test profile. The stack owns only this child.
                edge.wait(timeout=30)
            except (TimeoutError, RuntimeError, AssertionError) as error:
                log.seek(0)
                raise RuntimeError(f"{error}\n{log.read()[-4500:]}") from error
    if args.controls:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return int(bool(result["browserErrors"]))
    result["pass"] = (result["gizmoPaintDelayMs"] < 30 and (args.handoff or result["pixelExact"]
                      and result["externalReloadMs"] < 1000 and not result["browserErrors"]))
    atomic_json(args.delivery, result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(not result["pass"])


if __name__ == "__main__":
    raise SystemExit(main())
