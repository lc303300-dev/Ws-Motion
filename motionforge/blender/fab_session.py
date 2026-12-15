"""Windows-only private WebView2 profile. No desktop automation, cookie export or local server."""
import ctypes
import importlib.util
import json
from pathlib import Path
import sys
import time
from urllib.parse import urlsplit

PROFILE = Path(__file__).resolve().parents[2]/".motionforge/fab-webview"
BASE = "https://www.fab.com"


def bindings():
    if sys.platform != "win32" or not importlib.util.find_spec("webview"):
        raise ValueError("Fab 云端需要 Windows x64、Edge WebView2 和可选依赖 .[fab]")
    import clr
    lib = Path(importlib.util.find_spec("webview").origin).parent/"lib"
    ctypes.WinDLL(str(lib/"runtimes/win-x64/native/WebView2Loader.dll"))
    for name in ("System", "System.Drawing", "System.Windows.Forms"):
        clr.AddReference(name)
    for name in ("Core", "WinForms"):
        clr.AddReference(str(lib/f"Microsoft.Web.WebView2.{name}.dll"))
    from System.Windows import Forms
    from System.Threading import Thread, ThreadStart, ApartmentState
    from Microsoft.Web.WebView2 import WinForms
    return Forms, WinForms, Thread, ThreadStart, ApartmentState


class Session:
    def __init__(self, forms, edge, login):
        self.forms = forms
        self.form = form = forms.Form()
        form.Text = "Fab · 登录 Epic 并确认进入我的库后关闭此窗口"
        form.Width, form.Height = 1100, 800
        form.StartPosition = forms.FormStartPosition.CenterScreen
        self.view = edge.WebView2()
        opts = edge.CoreWebView2CreationProperties()
        opts.UserDataFolder = str(PROFILE)
        self.view.CreationProperties = opts
        self.view.Dock = forms.DockStyle.Fill
        form.Controls.Add(self.view)
        if not login:
            form.ShowInTaskbar = False
            form.Opacity = 0
            form.StartPosition = forms.FormStartPosition.Manual
            form.Left = -30000
        if login:
            form.Show()
        else:
            form.CreateControl()
            self.view.CreateControl()
        self.wait(self.view.EnsureCoreWebView2Async(None))
        self.core = self.view.CoreWebView2
        self.core.Settings.IsWebMessageEnabled = False
        self.core.Settings.AreHostObjectsAllowed = False
        self.core.Settings.AreDevToolsEnabled = False
        self.core.Settings.AreDefaultContextMenusEnabled = False
        self.core.Settings.IsPasswordAutosaveEnabled = False
        self.core.Settings.IsGeneralAutofillEnabled = False
        self.loaded = False
        self.core.NavigationCompleted += self.completed
        self.core.NewWindowRequested += self.popup
        self.core.Navigate(BASE+("/library" if login else "/"))

    def completed(self, sender, event):
        self.loaded = True

    def popup(self, sender, event):
        event.Handled = True
        url = urlsplit(event.Uri)
        if url.scheme == "https" and url.hostname in {"www.epicgames.com","accounts.epicgames.com","www.fab.com"}:
            self.core.Navigate(event.Uri)

    def wait(self, task):
        self.pump(lambda: task.IsCompleted)
        return task.GetAwaiter().GetResult()

    def pump(self, ready):
        deadline = time.monotonic()+60
        while not ready():
            self.forms.Application.DoEvents()
            if self.form.IsDisposed or time.monotonic() > deadline:
                raise ValueError("Fab 请求超时或登录窗口已关闭")
            time.sleep(.02)

    def get(self, path):
        if not path.startswith("/i/") or ".." in path or "\\" in path:
            raise ValueError("无效的 Fab 读取请求")
        self.pump(lambda: self.loaded)
        if not self.core.Source.startswith(BASE+"/"):
            raise ValueError("请先运行 blender fab login 登录")
        # Only same-origin GET. No page content, tokens or browser storage are accessed.
        request = """(async () => {
          if (location.origin !== 'https://www.fab.com') return {status:401};
          try {
            const r = await fetch(%s,{headers:{Accept:'application/json'},mode:'same-origin',
                                      redirect:'error',cache:'no-store'});
            if (!r.ok) return {status:r.status};
            return {status:r.status,body:await r.json()};
          } catch { return {status:0}; }
        })()""" % json.dumps(path)
        # ExecuteScriptAsync doesn't await promises. Poll a per-request result in this private client.
        import secrets
        key = "mf"+secrets.token_hex(16)
        self.wait(self.core.ExecuteScriptAsync(f"void ({request}.then(x=>globalThis.{key}=x))"))
        deadline = time.monotonic()+45
        while time.monotonic()<deadline:
            result = json.loads(self.wait(self.core.ExecuteScriptAsync(
                f"(()=>{{const x=globalThis.{key}; delete globalThis.{key};return x;}})()")))
            if result is not None:
                if result["status"] in (0,401,403):
                    raise ValueError(f"Fab 未授权或服务拒绝请求 ({result['status']})，请运行 blender fab login 核对登录")
                if result["status"] != 200:
                    raise ValueError(f"Fab 服务返回 {result['status']}")
                return result["body"]
            time.sleep(.12)
        raise ValueError("Fab 请求超时")


def run(callback=None):
    forms, edge, Thread, ThreadStart, ApartmentState = bindings()
    PROFILE.mkdir(parents=True,exist_ok=True)
    output, errors = [], []
    def main():
        session = None
        try:
            session = Session(forms,edge,callback is None)
            if callback is None:
                forms.Application.Run(session.form)
                output.append(dict(windowClosed=True))
            else:
                output.append(callback(session.get))
        except Exception as exc:
            errors.append(exc)
        finally:
            if session:
                session.form.Dispose()
    thread = Thread(ThreadStart(main))
    thread.SetApartmentState(ApartmentState.STA)
    thread.Start()
    while thread.IsAlive:
        time.sleep(.1)
    if errors:
        raise ValueError(str(errors[0])) from None
    return output[0]


if __name__ == "__main__":
    run()
