using System;
using System.Drawing;
using System.Runtime.InteropServices;
using System.Windows.Forms;

// A visible, non-activating caption button owned by the dedicated Chrome HWND.
// No desktop input hooks. Windows keeps the button above its owner only.
internal sealed class CloseButton : Form
{
    [StructLayout(LayoutKind.Sequential)]
    private struct Rect { public int left, top, right, bottom; }
    [DllImport("user32.dll")] private static extern bool GetWindowRect(IntPtr window, out Rect rect);
    [DllImport("user32.dll")] private static extern uint GetDpiForWindow(IntPtr window);
    [DllImport("user32.dll")] private static extern bool IsWindowEnabled(IntPtr window);
    [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr window, out int pid);
    [DllImport("user32.dll")] private static extern IntPtr SendMessageTimeout(IntPtr window, uint message,
        IntPtr w, IntPtr l, uint flags, uint timeout, out IntPtr result);
    [DllImport("user32.dll")] internal static extern IntPtr SetThreadDpiAwarenessContext(IntPtr context);
    private delegate void EventProc(IntPtr hook, uint type, IntPtr hwnd, int obj, int child, uint thread, uint when);
    [DllImport("user32.dll")] private static extern IntPtr SetWinEventHook(uint first, uint last, IntPtr module,
        EventProc callback, uint pid, uint thread, uint flags);
    [DllImport("user32.dll")] private static extern bool UnhookWinEvent(IntPtr hook);

    private readonly Action collapse;
    private readonly EventProc moved;
    private IntPtr hook, main;
    private int pid;
    private Rect previous;
    private int dpi;
    private bool hover;
    private readonly ToolTip tip = new ToolTip();

    internal CloseButton(Action collapse)
    {
        this.collapse = collapse;
        moved = OnMoved;
        FormBorderStyle = FormBorderStyle.None;
        ShowInTaskbar = false;
        StartPosition = FormStartPosition.Manual;
        AutoScaleMode = AutoScaleMode.None;
        DoubleBuffered = true;
        AccessibleName = "收起 WsMJ 到托盘";
        AccessibleRole = AccessibleRole.PushButton;
        tip.SetToolTip(this, "收起到托盘");
    }

    protected override bool ShowWithoutActivation { get { return true; } }
    protected override CreateParams CreateParams
    {
        get
        {
            var cp = base.CreateParams;
            cp.ExStyle |= 0x08000080; // WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
            return cp;
        }
    }

    protected override void OnMouseEnter(EventArgs e) { hover = true; Invalidate(); base.OnMouseEnter(e); }
    protected override void OnMouseLeave(EventArgs e) { hover = false; Invalidate(); base.OnMouseLeave(e); }
    protected override void OnMouseClick(MouseEventArgs e)
    {
        if (e.Button == MouseButtons.Left && IsWindowEnabled(main)) collapse();
        base.OnMouseClick(e);
    }

    protected override void OnPaint(PaintEventArgs e)
    {
        var g = e.Graphics;
        g.Clear(hover ? Color.FromArgb(196,43,28) : Color.FromArgb(236,240,248));
        g.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
        float x = Width / 2f, y = Height / 2f, d = 5f * dpi / 96f;
        using (var pen = new Pen(hover ? Color.White : Color.FromArgb(40,46,58), Math.Max(1f,dpi/96f)))
        {
            g.DrawLine(pen,x-d,y-d,x+d,y+d);
            g.DrawLine(pen,x+d,y-d,x-d,y+d);
        }
    }

    internal static bool IsClose(IntPtr window, int processId, Point point)
    {
        int owner;
        if (window == IntPtr.Zero || GetWindowThreadProcessId(window, out owner) == 0 || owner != processId ||
            !Browser.IsWindowVisible(window) || Browser.IsIconic(window)) return false;
        IntPtr result;
        var packed = new IntPtr((point.Y << 16) | (point.X & 0xffff));
        return SendMessageTimeout(window, 0x84, IntPtr.Zero, packed, 3, 50, out result) != IntPtr.Zero
            && result == new IntPtr(20); // WM_NCHITTEST == HTCLOSE
    }

    // Binary search the four native edges from a known interior point.
    private int Edge(Point start, int dx, int dy)
    {
        int lo = 0, hi = 80 * dpi / 96;
        while (hi - lo > 1)
        {
            int mid = (hi + lo) / 2;
            if (IsClose(main, pid, new Point(start.X+dx*mid,start.Y+dy*mid))) lo = mid;
            else hi = mid;
        }
        return lo;
    }

    private void OnMoved(IntPtr h, uint type, IntPtr window, int obj, int child, uint thread, uint when)
    {
        if (window == main && obj == 0 && child == 0 && !IsDisposed) Position();
    }

    private sealed class ChromeWindow : IWin32Window
    {
        public IntPtr Handle { get; set; }
    }

    private void Position()
    {
        Rect frame;
        if (!Browser.IsWindowVisible(main) || Browser.IsIconic(main) || !GetWindowRect(main, out frame))
        { Hide(); return; }
        int scale = (int)GetDpiForWindow(main);
        if (scale == 0) { Hide(); return; }
        if (Visible && dpi == scale && previous.right-previous.left == frame.right-frame.left &&
            previous.bottom-previous.top == frame.bottom-frame.top)
        {
            if (previous.right != frame.right || previous.top != frame.top)
                Location = new Point(Left + frame.right-previous.right, Top + frame.top-previous.top);
            previous = frame;
            return;
        }
        dpi = scale;
        var p = new Point(frame.right - 26*dpi/96, frame.top + 18*dpi/96);
        if (!IsClose(main, pid, p)) { Hide(); return; }
        Bounds = Rectangle.FromLTRB(p.X-Edge(p,-1,0),p.Y-Edge(p,0,-1),
            p.X+Edge(p,1,0)+1,p.Y+Edge(p,0,1)+1);
        previous = frame;
        if (!Visible) Show(new ChromeWindow { Handle = main });
    }

    internal bool Watch(IntPtr window, int processId)
    {
        if (window != main || pid != processId)
        {
            Detach();
            main = window;
            pid = processId;
            // EVENT_OBJECT_LOCATIONCHANGE, scoped to this Chrome process only.
            hook = SetWinEventHook(0x800b,0x800b,IntPtr.Zero,moved,(uint)pid,0,0);
        }
        Position();
        return Visible;
    }

    internal void Detach()
    {
        if (hook != IntPtr.Zero) UnhookWinEvent(hook);
        hook = IntPtr.Zero;
        Hide();
        if (IsHandleCreated) DestroyHandle();
        main = IntPtr.Zero;
        pid = 0;
        hover = false;
    }

    protected override void Dispose(bool disposing)
    {
        if (disposing) { Detach(); tip.Dispose(); }
        base.Dispose(disposing);
    }
}
