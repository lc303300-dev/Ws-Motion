using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Net.NetworkInformation;
using System.Threading;
using System.Windows.Forms;
using Timer = System.Windows.Forms.Timer;

internal sealed class Tray : ApplicationContext
{
    private const string Name = @"Local\WsMotion.WsMJ.Tray.9222";
    private readonly Browser browser = new Browser();
    private readonly CloseButton closeButton;
    private IntPtr mainWindow;
    private readonly NotifyIcon icon = new NotifyIcon();
    private readonly ContextMenuStrip menu = new ContextMenuStrip();
    private readonly ToolStripMenuItem status = new ToolStripMenuItem("WsMJ");
    private readonly Timer timer = new Timer();
    private readonly EventWaitHandle show = new EventWaitHandle(false, EventResetMode.AutoReset, Name + ".show");
    private readonly EventWaitHandle hide = new EventWaitHandle(false, EventResetMode.AutoReset, Name + ".hide");
    private readonly EventWaitHandle stop = new EventWaitHandle(false, EventResetMode.AutoReset, Name + ".exit");
    private readonly EventWaitHandle ensure = new EventWaitHandle(false, EventResetMode.AutoReset, Name + ".ensure");
    private Process launcher;
    private string problem;
    private bool background, launching, showOnReady, quitting;
    private DateTime deadline, restoreUntil;

    [STAThread]
    private static int Main(string[] args)
    {
        string action = args.Length == 0 ? "" : args[0];
        if (action == "--ensure") return EnsureRunning();
        if (action == "--status")
        {
            using (var b = new Browser())
            {
                b.Find();
                var windows = b.Windows();
                var isolated = Workspace.Run(() => b.Windows().Count);
                Console.WriteLine("running={0} desktop={1} visible={2} minimized={3} isolated={4} pid={5} ready={6}",
                    b.Running, windows.Count, windows.Count(Browser.IsWindowVisible), windows.Count(Browser.IsIconic), isolated, b.Pid, b.OwnsEndpoint());
                return windows.Count + isolated == 0 ? 1 : 0;
            }
        }
        if (action != "" && action != "--show" && action != "--hide" && action != "--exit" && action != "--background") return 2;
        bool first;
        using (var mutex = new Mutex(true, Name, out first))
        {
            if (!first)
            {
                if (action == "--background") return 0;
                string signal = action == "" ? "show" : action.Substring(2);
                EventWaitHandle evt;
                if (!EventWaitHandle.TryOpenExisting(Name + "." + signal, out evt)) return 3;
                using (evt) evt.Set();
                return 0;
            }
            if (action == "--exit") return 0;
            CloseButton.SetThreadDpiAwarenessContext(new IntPtr(-4));
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            using (var tray = new Tray())
            {
                tray.Start(action == "--show");
                Application.Run(tray);
            }
        }
        return 0;
    }

    // Called only on demand. Concurrent agents all signal the same tray.
    private static int EnsureRunning()
    {
        EventWaitHandle evt;
        if (!EventWaitHandle.TryOpenExisting(Name + ".ensure", out evt))
        {
            using (Process.Start(new ProcessStartInfo(Application.ExecutablePath, "--background") {
                UseShellExecute = true, WindowStyle = ProcessWindowStyle.Hidden
            })) { }
            for (int i = 0; i < 50 && !EventWaitHandle.TryOpenExisting(Name + ".ensure", out evt); i++)
                Thread.Sleep(100);
            if (evt == null) return 3;
        }
        using (evt) evt.Set();
        using (var b = new Browser())
        {
            var watch = Stopwatch.StartNew();
            while (watch.Elapsed.TotalSeconds < 30)
            {
                b.Find();
                if (b.OwnsEndpoint() && b.Windows().Count > 0) return 0;
                if (!b.Running && PortBusy())
                {
                    // Chrome may have bound the port between discovery and this check.
                    b.Find();
                    if (!b.Running) return 4;
                }
                Thread.Sleep(250);
            }
        }
        return 5;
    }

    private static bool PortBusy()
    {
        return IPGlobalProperties.GetIPGlobalProperties().GetActiveTcpListeners().Any(ep => ep.Port == 9222);
    }

    private Tray()
    {
        closeButton = new CloseButton(delegate { hide.Set(); });
        status.Enabled = false;
        menu.Items.Add(status);
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("显示浏览器 / 登录", null, delegate { Start(true); });
        menu.Items.Add("收起到托盘", null, delegate { Collapse(); });
        menu.Items.Add(new ToolStripSeparator());
        menu.Items.Add("打开出图目录", null, delegate {
            string path = Path.Combine(Browser.Root, "outputs");
            try
            {
                if (Directory.Exists(path)) Process.Start(new ProcessStartInfo(path) { UseShellExecute = true });
                else Notify("找不到项目的 outputs 目录。");
            }
            catch (System.ComponentModel.Win32Exception) { Notify("无法打开出图目录。"); }
        });
        menu.Items.Add("退出 WsMJ 并关闭专用浏览器", null, delegate { Quit(); });
        icon.Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        icon.ContextMenuStrip = menu;
        icon.MouseDoubleClick += delegate(object sender, MouseEventArgs e) {
            if (e.Button != MouseButtons.Left) return;
            if (background || !browser.Running) Start(true); else Collapse();
        };
        icon.Text = "WsMJ";
        icon.Visible = true;
        timer.Interval = 200;
        timer.Tick += delegate { Tick(); };
        timer.Start();
    }

    private void Notify(string message)
    {
        icon.ShowBalloonTip(5000, "WsMJ", message, ToolTipIcon.Info);
    }

    private void Fail(string message)
    {
        launching = quitting = false;
        if (launcher != null) { launcher.Dispose(); launcher = null; }
        if (problem != message) Notify(message);
        problem = message;
        State(message);
    }

    private void State(string label)
    {
        string text = "WsMJ · " + label;
        if (icon.Text == text) return;
        icon.Text = text;
        status.Text = text;
    }

    private void Start(bool visible)
    {
        if (quitting) return;
        if (launching) { showOnReady = visible; return; }
        problem = null;
        try
        {
            browser.Find();
            if (browser.Running) { Present(visible); return; }
            if (PortBusy()) { Fail("9222 端口已占用，未连接其他浏览器"); return; }
            if (!File.Exists(Path.Combine(Browser.Root, "tray", "start-browser.mjs")))
            { Fail("找不到启动脚本"); return; }
            string runtime = Path.Combine(Browser.Root, "bun.exe");
            launcher = Process.Start(new ProcessStartInfo(runtime, "tray/start-browser.mjs") {
                UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = Browser.Root
            });
            launching = true;
            showOnReady = visible;
            deadline = DateTime.UtcNow.AddSeconds(30);
            State("正在启动专用浏览器");
        }
        catch (Exception e) { Fail("启动失败 · " + e.GetType().Name); }
    }

    private void Present(bool visible)
    {
        var windows = browser.Windows();
        if (windows.Count == 1) mainWindow = windows[0];
        background = !visible;
        browser.Background(background);
        if (visible)
        {
            if (windows.Count == 0) { Fail("未找到本桌面的专用窗口"); return; }
            restoreUntil = DateTime.UtcNow.AddMilliseconds(500);
            browser.Show(true);
            if (windows.Contains(mainWindow)) closeButton.Watch(mainWindow, browser.Pid);
        }
        else
        {
            closeButton.Detach();
            foreach (var window in windows) browser.HideMain(window);
        }
        State(background ? "后台常驻，双击显示" : "点 × 或最小化收起");
    }

    private void Collapse() { if (browser.Running || launching) Start(false); }

    private void Quit()
    {
        if (launching) { Notify("启动结束后再退出。"); return; }
        if (!browser.Running) { ExitThread(); return; }
        if (!browser.CloseAll()) { Notify("请先显示并检查浏览器窗口"); return; }
        closeButton.Detach();
        quitting = true;
        deadline = DateTime.UtcNow.AddSeconds(15);
        State("正在关闭专用窗口");
    }

    private void Tick()
    {
        try
        {
            if (stop.WaitOne(0)) { Quit(); return; }
            if (quitting)
            {
                if (!browser.Running) ExitThread();
                else if (DateTime.UtcNow > deadline) { quitting = false; Notify("浏览器尚未退出，请从托盘打开并检查关闭提示"); }
                return;
            }
            if (show.WaitOne(0)) { Start(true); return; }
            if (hide.WaitOne(0)) { Collapse(); return; }
            if (ensure.WaitOne(0) && !launching && !browser.Running) Start(false);
            if (launching)
            {
                if (DateTime.UtcNow > deadline) { Fail("启动超时，请检查专用浏览器"); return; }
                if (launcher != null)
                {
                    if (!launcher.HasExited) return;
                    int code = launcher.ExitCode;
                    launcher.Dispose();
                    launcher = null;
                    if (code != 0) { Fail("Chrome 启动失败"); return; }
                }
                browser.Find();
                if (!browser.OwnsEndpoint() || browser.Windows().Count == 0) return;
                launching = false;
                Present(showOnReady);
                return;
            }
            if (problem != null) return;
            if (!browser.Running) { closeButton.Detach(); mainWindow = IntPtr.Zero; State("未打开，双击登录"); return; }
            var windows = browser.Windows();
            if (windows.Count == 1) mainWindow = windows[0];
            // Visibility never changes user intent. Only an explicit show can
            // leave background mode, even when Chrome restores itself.
            if (background)
            {
                foreach (var window in windows)
                    if (Browser.IsWindowVisible(window)) browser.HideMain(window);
                return;
            }
            if (!windows.Contains(mainWindow) || !Browser.IsWindowVisible(mainWindow))
            {
                closeButton.Detach();
                return;
            }
            if (Browser.IsIconic(mainWindow))
            {
                if (DateTime.UtcNow >= restoreUntil) Collapse();
            }
            else if (!closeButton.Watch(mainWindow, browser.Pid))
                State("未检测到 ×，请用托盘菜单收起");
            else if (icon.Text.Contains("未检测到"))
            {
                background = false;
                State("点 × 或最小化收起");
            }
        }
        catch (Exception e) { Fail("操作失败 · " + e.GetType().Name); }
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing)
        {
            timer.Dispose();
            closeButton.Dispose();
            browser.Dispose();
            Workspace.Release();
            if (launcher != null) launcher.Dispose();
            icon.Visible = false;
            icon.Icon.Dispose();
            icon.Dispose();
            menu.Dispose();
            show.Dispose();
            hide.Dispose();
            stop.Dispose();
            ensure.Dispose();
        }
        base.Dispose(disposing);
    }
}
