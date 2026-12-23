using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Threading;

// A separate non-input desktop for the plugin, never switched onto the user's display.
internal static class Workspace
{
    private const string Name = "WsMJ_9222";
    [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)]
    struct Startup {
        public int size;
        public string reserved, desktop, title;
        public int x,y,width,height,cols,rows,fill,flags;
        public short show,reservedSize;
        public IntPtr data,input,output,error;
    }
    [StructLayout(LayoutKind.Sequential)]
    struct Info { public IntPtr process,thread; public int pid,tid; }
    [DllImport("user32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern IntPtr CreateDesktop(string name, IntPtr device, IntPtr mode, uint flags, uint access, IntPtr sa);
    [DllImport("user32.dll", SetLastError=true)] static extern bool SetThreadDesktop(IntPtr desktop);
    [DllImport("user32.dll")] static extern bool CloseDesktop(IntPtr desktop);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern bool CreateProcess(string app, System.Text.StringBuilder cmd, IntPtr pa, IntPtr ta, bool inherit,
        uint flags, IntPtr env, string cwd, ref Startup startup, out Info info);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
    // No DESKTOP_SWITCHDESKTOP permission requested.
    static IntPtr Open()
    {
        var h = CreateDesktop(Name, IntPtr.Zero, IntPtr.Zero, 0, 0x00c3, IntPtr.Zero);
        if (h == IntPtr.Zero) throw new Win32Exception();
        return h;
    }
    internal static T Run<T>(Func<T> action)
    {
        IntPtr desk = Open();
        Exception error = null;
        T result = default(T);
        try {
            var worker = new Thread(delegate() {
                try {
                    if (!SetThreadDesktop(desk)) throw new Win32Exception();
                    result = action();
                } catch (Exception e) { error = e; }
            });
            worker.Start();
            worker.Join();
            if (error != null) throw error;
            return result;
        } finally { CloseDesktop(desk); }
    }
    private static IntPtr held;
    internal static Process Launch()
    {
        string runtime = Path.Combine(Browser.Root, "bun.exe");
        var si = new Startup { size = Marshal.SizeOf(typeof(Startup)), desktop = @"WinSta0\" + Name };
        Info info;
        var cmd = new System.Text.StringBuilder("\"" + runtime + "\" tray/start-browser.mjs");
        if (held == IntPtr.Zero) held = Open();
        if (!CreateProcess(runtime, cmd, IntPtr.Zero, IntPtr.Zero, false, 0x08000000, IntPtr.Zero,
                Browser.Root, ref si, out info)) throw new Win32Exception();
        try {
            var p = Process.GetProcessById(info.pid);
            // Keep a handle even if the helper exits before the first timer tick.
            var handle = p.Handle;
            return p;
        }
        finally { CloseHandle(info.thread); CloseHandle(info.process); }
    }
    internal static void Release()
    {
        if (held != IntPtr.Zero) CloseDesktop(held);
        held = IntPtr.Zero;
    }
}
