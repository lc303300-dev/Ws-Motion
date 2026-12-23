"""Session-local Windows tray for a Live process launched by MotionForge."""
import ctypes
from ctypes import wintypes as wt
import os
from pathlib import Path
import subprocess

import win32api
import win32con as wc
import win32event
import win32gui as gui
import win32process
import win32ts
import pywintypes

CLASS = "MotionForge.Live12.Tray"
CALLBACK = wc.WM_APP + 1
TASKBAR = gui.RegisterWindowMessage("TaskbarCreated")
EXE = Path(os.environ["PROGRAMDATA"]) / "Ableton/Live 12 Suite/Program/Ableton Live 12 Suite.exe"


def running():
    session = win32ts.ProcessIdToSessionId(os.getpid())
    return any(sid == session and name.lower() == EXE.name.lower()
               for sid, pid, name, _ in win32ts.WTSEnumerateProcesses())


def managed():
    return bool(gui.FindWindow(CLASS, None))


def close_bounds(hwnd):
    # WM_GETTITLEBARINFOEX returns the actual caption buttons in screen pixels.
    info = (ctypes.c_int * 35)()
    info[0] = ctypes.sizeof(info)
    gui.SendMessageTimeout(hwnd, 0x033F, 0, ctypes.addressof(info), 3, 100)
    x, y, right, bottom = info[-4:]
    if right <= x or bottom <= y:
        return None
    point = (((bottom + y) // 2 & 65535) << 16) | ((right + x) // 2 & 65535)
    _, hit = gui.SendMessageTimeout(hwnd, wc.WM_NCHITTEST, 0, point, 3, 100)
    if hit == wc.HTCLOSE:
        return x, y, right - x, bottom - y


class Tray:
    def __init__(self):
        self.hidden = set()
        self.background = True
        self.child = None
        self.main = self.button = None
        self.bounds = None
        window = gui.WNDCLASS()
        window.lpszClassName = CLASS
        window.hInstance = win32api.GetModuleHandle(None)
        window.lpfnWndProc = self.message
        gui.RegisterClass(window)
        button = gui.WNDCLASS()
        button.lpszClassName = CLASS + ".Collapse"
        button.hInstance = window.hInstance
        button.hCursor = gui.LoadCursor(0, wc.IDC_ARROW)
        button.lpfnWndProc = self.button_message
        gui.RegisterClass(button)
        self.hwnd = gui.CreateWindow(CLASS, "WsMotion · Live", 0, 0, 0, 0, 0,
                                     0, 0, window.hInstance, None)
        large, small = gui.ExtractIconEx(str(EXE), 0)
        self.icon = (small or large)[0]
        self.notify(gui.NIM_ADD)

    def button_message(self, hwnd, msg, wparam, lparam):
        if msg == wc.WM_PAINT:
            dc, paint = gui.BeginPaint(hwnd)
            try:
                rect = gui.GetClientRect(hwnd)
                gui.FillRect(dc, rect, wc.COLOR_BTNFACE + 1)
                gui.SetBkMode(dc, wc.TRANSPARENT)
                gui.SetTextColor(dc, gui.GetSysColor(wc.COLOR_BTNTEXT))
                gui.DrawText(dc, "×", -1, rect, wc.DT_CENTER | wc.DT_VCENTER | wc.DT_SINGLELINE)
            finally:
                gui.EndPaint(hwnd, paint)
            return 0
        if msg == wc.WM_LBUTTONUP:
            if self.owns(self.main) and gui.IsWindowEnabled(self.main):
                self.command(2)
            return 0
        return gui.DefWindowProc(hwnd, msg, wparam, lparam)

    def find_main(self, hwnd, _):
        if (self.owns(hwnd) and gui.GetClassName(hwnd) == "Ableton Live Window Class"
                and not gui.GetWindow(hwnd, wc.GW_OWNER) and "Ableton Live 12" in gui.GetWindowText(hwnd)):
            self.main = hwnd

    def position_button(self):
        if not self.main or not self.owns(self.main):
            self.main = self.button = self.bounds = None
            gui.EnumWindows(self.find_main, None)
        if not self.main:
            return
        if not self.background and gui.IsIconic(self.main):
            self.command(2)
        if (self.background or not gui.IsWindowVisible(self.main)
                or not gui.IsWindowEnabled(self.main)):
            self.remove_button()
            return
        frame = gui.GetWindowRect(self.main)
        if self.bounds == frame and self.button and gui.IsWindowVisible(self.button):
            return
        bounds = close_bounds(self.main)
        if not bounds:
            self.remove_button()
            return
        if not self.button:
            # Owned popup follows only this Live window, never other applications.
            self.button = gui.CreateWindowEx(
                0x08000000 | wc.WS_EX_TOOLWINDOW, CLASS + ".Collapse", "收起到托盘",
                wc.WS_POPUP, *bounds, self.main, 0, win32api.GetModuleHandle(None), None)
        gui.SetWindowPos(self.button, wc.HWND_TOP, *bounds, wc.SWP_NOACTIVATE | wc.SWP_SHOWWINDOW)
        self.bounds = frame

    def remove_button(self):
        if self.button and gui.IsWindow(self.button):
            gui.ShowWindow(self.button, wc.SW_HIDE)
        self.bounds = None

    def notify(self, op):
        tip = "WsMotion · Ableton Live 12 · " + ("后台运行" if self.background else "已显示")
        gui.Shell_NotifyIcon(op, (self.hwnd, 1, gui.NIF_ICON | gui.NIF_MESSAGE | gui.NIF_TIP,
                                  CALLBACK, self.icon, tip))

    def owns(self, hwnd):
        return (self.child and self.child.poll() is None and gui.IsWindow(hwnd)
                and win32process.GetWindowThreadProcessId(hwnd)[1] == self.child.pid)

    def hide(self, hwnd, _=None):
        if self.background and self.owns(hwnd) and gui.IsWindowVisible(hwnd):
            self.hidden.add(hwnd)
            ctypes.windll.user32.ShowWindowAsync(wt.HWND(hwnd), wc.SW_HIDE)

    def show(self):
        self.background = False
        for hwnd in list(self.hidden):
            if self.owns(hwnd):
                ctypes.windll.user32.ShowWindowAsync(wt.HWND(hwnd), wc.SW_RESTORE)
        self.hidden.clear()
        if self.main and self.owns(self.main):
            user = ctypes.windll.user32
            user.GetLastActivePopup.restype = wt.HWND
            user.SetForegroundWindow(wt.HWND(user.GetLastActivePopup(wt.HWND(self.main))))

    def command(self, action):
        if action == 1:
            self.show()
        elif action == 2:
            self.background = True
            self.remove_button()
            gui.EnumWindows(self.hide, None)
        elif action == 3:
            # Let Live handle save prompts and cancellation. Never terminate the host.
            self.show()
            if self.main and self.owns(self.main) and gui.IsWindowEnabled(self.main):
                self.remove_button()
                gui.PostMessage(self.main, wc.WM_CLOSE, 0, 0)
        self.notify(gui.NIM_MODIFY)

    def message(self, hwnd, msg, wparam, lparam):
        if msg == TASKBAR:
            self.notify(gui.NIM_ADD)
        elif msg == CALLBACK and lparam == wc.WM_LBUTTONDBLCLK:
            self.command(1 if self.background else 2)
        elif msg == CALLBACK and lparam == wc.WM_RBUTTONUP:
            menu = gui.CreatePopupMenu()
            try:
                for index, label in enumerate(("显示 Live", "收起到托盘", "退出 Live"), 1):
                    gui.AppendMenu(menu, wc.MF_STRING, index, label)
                gui.SetForegroundWindow(hwnd)
                x, y = gui.GetCursorPos()
                choice = gui.TrackPopupMenu(menu, wc.TPM_RETURNCMD | wc.TPM_RIGHTBUTTON,
                                            x, y, 0, hwnd, None)
                if choice:
                    self.command(choice)
                gui.PostMessage(hwnd, wc.WM_NULL, 0, 0)
            finally:
                gui.DestroyMenu(menu)
        elif msg == wc.WM_COMMAND and wparam in (1, 2, 3):
            self.command(wparam)
        elif msg == wc.WM_CLOSE:
            gui.PostQuitMessage(0)
        else:
            return gui.DefWindowProc(hwnd, msg, wparam, lparam)
        return 0

    def run(self):
        startup = subprocess.STARTUPINFO()
        startup.dwFlags = subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = wc.SW_HIDE
        try:
            if running():
                return
            self.child = subprocess.Popen([str(EXE)], startupinfo=startup, cwd=EXE.parent)
            # Live can show new top-level windows after startup. Watch only our PID.
            callback = ctypes.WINFUNCTYPE(None, wt.HANDLE, wt.DWORD, wt.HWND, wt.LONG,
                                          wt.LONG, wt.DWORD, wt.DWORD)
            @callback
            def shown(hook, event, hwnd, obj, child, thread, timestamp):
                if not hwnd or obj or child:
                    return
                try:
                    if event == 0x8002 and gui.GetAncestor(hwnd, 2) == hwnd:
                        self.hide(hwnd)
                    if hwnd == self.main and not self.background:
                        self.position_button()
                except pywintypes.error:
                    pass  # A transient window may be gone before event delivery.

            user = ctypes.windll.user32
            user.SetWinEventHook.restype = wt.HANDLE
            hooks = [user.SetWinEventHook(e, e, None, shown, self.child.pid, 0, 0)
                     for e in (0x8002, 0x800B, 0x0016)]
            try:
                while self.child.poll() is None:
                    try:
                        if self.background:
                            gui.EnumWindows(self.hide, None)
                        self.position_button()
                    except pywintypes.error:
                        self.remove_button()
                    win32event.MsgWaitForMultipleObjects([], False, 250, wc.QS_ALLINPUT)
                    if gui.PumpWaitingMessages():
                        break
            finally:
                for hook in hooks:
                    if hook:
                        user.UnhookWinEvent(wt.HANDLE(hook))
        finally:
            self.show()
            gui.Shell_NotifyIcon(gui.NIM_DELETE, (self.hwnd, 1))
            gui.DestroyWindow(self.hwnd)


if __name__ == "__main__":
    from .local_apps import require_enabled
    require_enabled("ableton")
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    mutex = win32event.CreateMutex(None, False, "Local\\MotionForge.Live12.Tray")
    if win32api.GetLastError() != 183 and not running():
        Tray().run()
