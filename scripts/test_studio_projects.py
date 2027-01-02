"""Library, version filter and recycle bin through an isolated Studio instance."""

from motionforge.io import atomic_json
from motionforge.versions import create_version
from scripts.test_three_studio import StudioBrowser


class ComparisonBrowser(StudioBrowser):
    def fixture(self):
        size = dict(width=320, height=180)
        layer = dict(id="bar", type="solid", name="片头底色", **size)
        doc = dict(schemaVersion="1.0", meta=dict(title="版本对比", designCanvas=size, renderCanvas=size,
                   fps=8, duration=8), compositions=dict(main=dict(**size, duration=8, layers=[layer])))
        layer["in"] = 3.375
        atomic_json(self.spec, doc)
        doc["meta"]["fps"] = 24
        layer["in"] = 1.25
        create_version(self.spec, "修订前", document=doc)

    def test_compare_and_jump_on_both_clocks(self):
        self.call("Page.navigate", url=self.address+"/?project=demo")
        self.wait(lambda:self.js("document.querySelector('#versions-link')?.disabled===false"))
        self.js("window.q=s=>document.querySelector(s)")
        for side in ("after", "before"):
            self.js("q('#versions-link').click()")
            self.wait(lambda:self.js("!!q('.version-compare')"))
            self.js("q('.version-compare').click()")
            self.wait(lambda:self.js("!!q('.version-change') || q('#changes-summary').dataset.error==='true'"))
            self.assertIn("修改 1", self.js("q('#changes-summary').textContent"))
            self.assertIn("时段", self.js("q('.version-change').textContent"))
            self.assertIn("30–191", self.js("q('[data-side=before]').title"))
            self.assertIn("27–63", self.js("q('[data-side=after]').title"))
            self.call("Emulation.setDeviceMetricsOverride", width=360, height=720, deviceScaleFactor=1, mobile=False)
            self.assertTrue(self.js("q('#changes-rows').scrollWidth <= q('#changes-rows').clientWidth"))
            self.js(f"q('[data-side={side}]').click()")
            if side == "after":
                self.wait(lambda:self.js("!q('#versions').open && q('#time').textContent.includes('03.375')"))
                self.assertEqual(self.js("new URLSearchParams(location.search).get('project')"), "demo")
        self.wait(lambda:self.js("document.querySelector('#time')?.textContent.includes('01.250')"))
        self.assertEqual(self.js("new URLSearchParams(location.search).get('project')"), "demo/versions/修订前")


class ProjectBrowser(StudioBrowser):
    def fixture(self):
        super().fixture()
        create_version(self.spec, "定稿")
        self.movie = self.spec.parents[1] / "04-deliver/sample.mp4"
        self.movie.parent.mkdir()
        self.movie.write_bytes(b"original movie")

    def until(self, condition):
        def check():
            error = self.js("document.querySelector('#confirm-error:not([hidden])')?.textContent")
            if error:
                self.fail(error)
            return self.js(condition)
        self.wait(check)

    def click(self, selector):
        self.js(f"document.querySelector('{selector}').click()")

    def test_legacy_purge_requires_confirmation_and_preserves_active_project(self):
        old = self.root / ("_deleting-" + "1"*32) / "legacy"
        (old / "project").mkdir(parents=True)
        (old / "project/spec.json").write_bytes(self.spec.read_bytes())
        self.call("Page.navigate", url=self.address + "/projects?project=demo")
        self.until("!!document.querySelector('.project-card select')")
        self.click("#trash")
        self.until("!!document.querySelector('.recycled .purge')")
        self.call("Emulation.setDeviceMetricsOverride", width=360, height=780, deviceScaleFactor=1, mobile=True)
        self.click(".purge")
        self.assertTrue(self.js("document.documentElement.scrollWidth<=innerWidth"))
        message = self.js("document.getElementById('confirm-message').textContent")
        for text in ("旧版", "无法撤销", "tasks/legacy"):
            self.assertIn(text, message)
        self.click("#confirm-cancel")
        self.assertTrue(old.exists())
        self.click(".purge")
        self.click("#confirm-ok")
        self.until("document.getElementById('library').textContent.includes('回收站为空')")
        self.assertFalse(old.exists())
        self.assertEqual(self.movie.read_bytes(), b"original movie")

    def test_project_library_search_recycle_restore(self):
        self.call("Page.navigate", url=self.address + "/projects?project=demo")
        self.until("document.querySelector('.project-card select')?.options.length===2")
        self.assertEqual(self.js("""(() => {
          const tile=document.querySelector('.project-card'), q=document.getElementById('search');
          const search=t=>{q.value=t;q.dispatchEvent(new Event('input'))};
          search('定稿');
          const selected=tile.querySelector('select').value;
          search('定');search('');
          return [tile.isConnected,selected,tile.querySelectorAll('option:enabled').length];
        })()"""), [True, "demo/versions/定稿", 2])
        self.click(".delete")
        self.assertIn("移入回收站",self.js("document.getElementById('confirm-ok').textContent"))
        self.click("#confirm-ok")
        self.until("!document.getElementById('confirm-dialog').open && !document.querySelector('.project-card')")
        self.assertFalse(self.movie.exists())
        self.click("#trash")
        self.until("!!document.querySelector('.recycled .purge')")
        self.click(".purge")
        self.assertIn("无法撤销", self.js("document.getElementById('confirm-message').textContent"))
        self.click("#confirm-cancel")
        self.call("Emulation.setDeviceMetricsOverride", width=360, height=780, deviceScaleFactor=1, mobile=True)
        self.assertTrue(self.js("document.documentElement.scrollWidth<=innerWidth"))
        self.click(".recycled .primary")
        self.assertIn("确认恢复", self.js("document.getElementById('confirm-ok').textContent"))
        self.click("#confirm-ok")
        self.until("!document.getElementById('confirm-dialog').open && document.querySelector('.project-card select')?.options.length===2")
        self.assertEqual(self.movie.read_bytes(), b"original movie")
        self.click("#trash")
        self.until("document.getElementById('library').textContent.includes('回收站为空')")
        self.click("#active")
        self.until("!!document.querySelector('.project-card .delete')")
        self.click(".delete")
        self.click("#confirm-ok")
        self.until("!document.getElementById('confirm-dialog').open && !document.querySelector('.project-card')")
        self.click("#trash")
        self.until("!!document.querySelector('.recycled .purge')")
        self.click(".purge")
        self.click("#confirm-ok")
        self.until("document.getElementById('library').textContent.includes('回收站为空')")
        self.assertFalse(list((self.root / "_trash/projects").iterdir()))
