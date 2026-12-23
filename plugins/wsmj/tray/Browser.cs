using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Management;
using System.Runtime.InteropServices;
using System.Text;

// Only deal with the plugin's top-level Chrome windows in our desktop session.
internal sealed class Browser : IDisposable
{
    private delegate bool Visit(IntPtr window, IntPtr data);
    [DllImport("user32.dll")] private static extern bool EnumWindows(Visit callback, IntPtr data);
    [DllImport("user32.dll")] private static extern uint GetWindowThreadProcessId(IntPtr window, out int pid);
    [DllImport("user32.dll")] private static extern IntPtr GetWindow(IntPtr window, uint kind);
    [DllImport("user32.dll")] private static extern int GetWindowLong(IntPtr window, int index);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)]
    private static extern int GetClassName(IntPtr window, StringBuilder text, int size);
    [DllImport("user32.dll")] internal static extern bool IsWindowVisible(IntPtr window);
    [DllImport("user32.dll")] internal static extern bool IsIconic(IntPtr window);
    [DllImport("user32.dll")] private static extern bool ShowWindowAsync(IntPtr window, int command);
    [DllImport("user32.dll")] private static extern bool SetForegroundWindow(IntPtr window);
    [DllImport("shell32.dll", CharSet=CharSet.Unicode)]
    private static extern IntPtr CommandLineToArgvW(string command, out int count);
    [DllImport("kernel32.dll")] private static extern IntPtr LocalFree(IntPtr ptr);

    internal static readonly string Root = Path.GetFullPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, ".."));
    internal static readonly string Profile = Path.Combine(Root, ".local", "chrome-profile");
    private Process process;
    private delegate void ShowEvent(IntPtr hook, uint type, IntPtr window, int obj, int child, uint thread, uint when);
    [DllImport("user32.dll")] private static extern IntPtr SetWinEventHook(uint first, uint last, IntPtr module,
        ShowEvent callback, uint pid, uint thread, uint flags);
    [DllImport("user32.dll")] private static extern bool UnhookWinEvent(IntPtr hook);
    private IntPtr showHook;
    private readonly ShowEvent onShow;
    internal Browser() { onShow = OnUnexpectedShow; }

    private void OnUnexpectedShow(IntPtr hook, uint type, IntPtr window, int obj, int child, uint thread, uint when)
    {
        if (hook == showHook && hook != IntPtr.Zero && obj == 0 && child == 0 && Running)
            HideMain(window);
    }

    // Backup for Chrome restoring itself. Scope the event to this process and
    // only act on its own top-level browser windows, never login dialogs.
    internal void Background(bool enabled)
    {
        if (!enabled || !Running)
        {
            if (showHook != IntPtr.Zero) UnhookWinEvent(showHook);
            showHook = IntPtr.Zero;
        }
        else if (showHook == IntPtr.Zero)
            showHook = SetWinEventHook(0x8002, 0x8002, IntPtr.Zero, onShow, (uint)process.Id, 0, 0);
    }
    internal bool Running { get { return process != null && !process.HasExited; } }
    internal int Pid { get { return Running ? process.Id : 0; } }

    // MIB_TCPTABLE_OWNER_PID, IPv4 listeners only. Never attach solely by port.
    [DllImport("iphlpapi.dll")]
    private static extern uint GetExtendedTcpTable(IntPtr table, ref int size, bool order, int family, int kind, uint reserved);
    internal bool OwnsEndpoint()
    {
        if (!Running) return false;
        int size = 0;
        if (GetExtendedTcpTable(IntPtr.Zero, ref size, false, 2, 3, 0) != 122) return false;
        IntPtr data = Marshal.AllocHGlobal(size);
        try
        {
            if (GetExtendedTcpTable(data, ref size, false, 2, 3, 0) != 0) return false;
            int count = Marshal.ReadInt32(data);
            for (int i = 0; i < count; ++i)
            {
                int offset = 4 + 24 * i;
                if (Marshal.ReadInt32(data, offset + 4) == 0x0100007f &&
                    System.Net.IPAddress.NetworkToHostOrder(Marshal.ReadInt16(data, offset + 8)) == 9222 &&
                    Marshal.ReadInt32(data, offset + 20) == Pid) return true;
            }
            return false;
        }
        finally { Marshal.FreeHGlobal(data); }
    }

    internal static bool Matches(string command)
    {
        if (String.IsNullOrEmpty(command)) return false;
        int count;
        IntPtr args = CommandLineToArgvW(command, out count);
        if (args == IntPtr.Zero) return false;
        try
        {
            bool profile = false, port = false;
            for (int i = 1; i < count; i++)
            {
                string arg = Marshal.PtrToStringUni(Marshal.ReadIntPtr(args, i * IntPtr.Size));
                if (arg.StartsWith("--type=")) return false;
                if (arg.StartsWith("--user-data-dir="))
                {
                    if (profile || !String.Equals(arg, "--user-data-dir=" + Profile, StringComparison.OrdinalIgnoreCase)) return false;
                    profile = true;
                }
                if (arg.StartsWith("--remote-debugging-port="))
                {
                    if (port || arg != "--remote-debugging-port=9222") return false;
                    port = true;
                }
            }
            return port && profile;
        }
        finally { LocalFree(args); }
    }

    internal void Find()
    {
        if (Running) return;
        Dispose();
        int session;
        using (var current = Process.GetCurrentProcess()) session = current.SessionId;
        string query = "SELECT ProcessId, CommandLine FROM Win32_Process WHERE Name='chrome.exe' AND SessionId="
            + session + " AND CommandLine LIKE '%--remote-debugging-port=9222%'";
        using (var search = new ManagementObjectSearcher(query))
        using (var results = search.Get())
        foreach (ManagementObject row in results)
        {
            if (!Matches((string)row["CommandLine"])) continue;
            try
            {
                process = Process.GetProcessById(Convert.ToInt32(row["ProcessId"]));
                if (Running && process.ProcessName.Equals("chrome", StringComparison.OrdinalIgnoreCase)) return;
            }
            catch (ArgumentException) { } // closed between discovery and lookup
            Dispose();
        }
    }

    private bool Owns(IntPtr window)
    {
        int pid;
        GetWindowThreadProcessId(window, out pid);
        return process != null && pid == process.Id && !process.HasExited;
    }

    private bool IsBrowserWindow(IntPtr h)
    {
        // GW_OWNER, WS_SYSMENU and WS_EX_TOOLWINDOW exclude menus, tooltips and auxiliary widgets.
        if (!Owns(h) || GetWindow(h, 4) != IntPtr.Zero ||
            (GetWindowLong(h, -16) & 0x80000) == 0 || (GetWindowLong(h, -20) & 0x80) != 0) return false;
        var text = new StringBuilder(64);
        GetClassName(h, text, text.Capacity);
        return text.ToString() == "Chrome_WidgetWin_1";
    }

    internal List<IntPtr> Windows()
    {
        var list = new List<IntPtr>();
        if (!Running) return list;
        EnumWindows(delegate(IntPtr h, IntPtr unused) {
            if (IsBrowserWindow(h)) list.Add(h);
            return true;
        }, IntPtr.Zero);
        return list;
    }

    [DllImport("user32.dll")] private static extern bool PostMessage(IntPtr h, uint message, IntPtr w, IntPtr l);
    internal bool CloseAll()
    {
        var windows = Windows();
        foreach (var window in windows)
            if (!Owns(window) || !PostMessage(window, 0x10, IntPtr.Zero, IntPtr.Zero)) return false;
        return windows.Count > 0;
    }

    internal bool HideMain(IntPtr window)
    {
        if (!IsBrowserWindow(window)) return false;
        return !IsWindowVisible(window) || ShowWindowAsync(window, 0);
    }

    internal void Show(bool activate)
    {
        IntPtr first = IntPtr.Zero;
        foreach (var h in Windows())
        {
            if (!Owns(h)) continue;
            if (IsIconic(h)) ShowWindowAsync(h, 9);
            else if (!IsWindowVisible(h)) ShowWindowAsync(h, activate ? 5 : 8);
            if (first == IntPtr.Zero) first = h;
        }
        if (activate && first != IntPtr.Zero) SetForegroundWindow(first);
    }

    public void Dispose()
    {
        Background(false);
        if (process != null) process.Dispose();
        process = null;
    }
}
