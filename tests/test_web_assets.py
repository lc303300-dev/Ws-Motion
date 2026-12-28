"""Browser module paths, reload consistency and the private snapshot cache."""
from pathlib import Path
import re
import tempfile
import unittest

from motionforge.studio.server import WEB
from motionforge.studio.web_assets import WebAssets


class WebAssetsTests(unittest.TestCase):
    def test_editor_and_all_other_pages_have_pinned_imports(self):
        ui = WebAssets(WEB)
        for name in ("index", "story", "projects", "settings", "grade", "export", "three", "references"):
            response = ui.page(name + ".html")
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            html = response.body.decode("utf-8")
            self.assertNotIn("/static/", html)
            self.assertNotIn("?v=", html)
            self.assertNotIn("/cut-effects.js", html)
            paths = re.findall(r'(?:src|href)="/_studio/([^/]+)/([^"]+)"',html)
            self.assertTrue(paths, name)
            for version, path in paths:
                data = ui.asset(version, path)
                self.assertEqual(data.status_code, 200, path)
                self.assertIn("immutable", data.headers["Cache-Control"])
                self.assertEqual(data.body, (WEB/path).read_bytes())
        html = ui.page("index.html", cut=True).body
        self.assertIn(b"/js/cut-effects.js",html)
        self.assertIn(b"/js/source-bin.js",html)
        self.assertIn(b"/js/initial-project.js",html)
        for path in (WEB/"js").glob("*.js"):
            if path.name == "three-run.js":
                continue  # Separate render server injects the scene as source.js.
            code = path.read_text(encoding="utf-8")
            self.assertNotRegex(code, r"\.js\?v=",path.name)
            for dependency in re.findall(r'''["']\./([^'"]+\.(?:js|json))["']''',code):
                data = ui.asset(ui.version, "js/" + dependency)
                self.assertEqual(data.status_code,200, (path.name, dependency))
        self.assertEqual(ui.asset(ui.version, "js/cut-presets.json").media_type, "application/json")

    def test_versions_do_not_mix_during_live_edits_or_read_from_user_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"page.html").write_bytes(b'<script src="/static/main.js"></script>')
            module = root/"main.js"
            module.write_bytes(b'export const value = 1;')
            extra = root/"private.bin"
            extra.write_bytes(b"hidden")
            ui = WebAssets(root)
            original = ui.page("page.html").body
            first = ui.version
            self.assertIn(first.encode("ascii"),original)
            self.assertEqual(original,ui.page("page.html").body)
            module.write_bytes(b'export const value = 22;')
            self.assertNotEqual(original,ui.page("page.html").body)
            second = ui.version
            self.assertEqual(ui.asset(first, "main.js").body,b'export const value = 1;')
            self.assertEqual(ui.asset(second, "main.js").body,module.read_bytes())
            for name in ("private.bin", "page.html", "../main.js", "/main.js", str(extra)):
                self.assertEqual(ui.asset(second, name).status_code,404)
            (root/"data.json").write_bytes(b"{}")
            ui.page("page.html")
            self.assertEqual(ui.asset(first, "main.js").status_code,404)
            self.assertEqual(ui.asset(second, "main.js").body,module.read_bytes())
            self.assertEqual(ui.asset(ui.version, "data.json").body,b"{}")
