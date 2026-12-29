"""Windows 通知区域。独立隐藏窗口接收 Shell 消息，不改 Tk 的窗口过程。"""
import ctypes as c
from ctypes import wintypes as w

CALLBACK = 0x8001
ADD, MODIFY, DELETE = 0, 1, 2
MESSAGE, ICON, TIP, INFO = 1, 2, 4, 16


class IconData(c.Structure):
    _fields_ = [
        ("size", w.DWORD), ("window", w.HWND), ("id", w.UINT),
        ("flags", w.UINT), ("callback", w.UINT), ("icon", w.HICON),
        ("tip", c.c_wchar * 128), ("state", w.DWORD), ("mask", w.DWORD),
        ("body", c.c_wchar * 256), ("timeout", w.UINT),
        ("title", c.c_wchar * 64), ("style", w.DWORD),
        ("guid", c.c_byte * 16), ("balloon", w.HICON)]


def clip(text, limit):
    # Windows 按 UTF-16 长度计数，不能把表情截成半个字符。
    return text.encode("utf-16-le")[:2 * limit].decode("utf-16-le", "ignore")


class Tray:
    def __init__(self, path, events):
        self.events = events
        self.data = IconData()
        self.user = u = c.WinDLL("user32", use_last_error=True)
        self.shell = c.WinDLL("shell32").Shell_NotifyIconW
        self.shell.argtypes = [w.DWORD, c.POINTER(IconData)]
        ptr = c.c_ssize_t
        self.proc = c.WINFUNCTYPE(ptr, w.HWND, w.UINT, c.c_size_t, ptr)(self.dispatch)
        self.set_proc = u.SetWindowLongPtrW if c.sizeof(c.c_void_p) == 8 else u.SetWindowLongW
        self.set_proc.argtypes = [w.HWND, c.c_int, c.c_void_p]
        self.set_proc.restype = c.c_void_p
        u.CallWindowProcW.argtypes = [c.c_void_p, w.HWND, w.UINT, c.c_size_t, ptr]
        u.CallWindowProcW.restype = ptr
        u.CreateWindowExW.restype = w.HWND
        u.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
                                     c.c_int, c.c_int, c.c_int, c.c_int,
                                     w.HWND, w.HMENU, w.HINSTANCE, c.c_void_p]
        u.LoadImageW.argtypes = [w.HINSTANCE, w.LPCWSTR, w.UINT, c.c_int, c.c_int, w.UINT]
        u.LoadImageW.restype = w.HICON
        u.DestroyIcon.argtypes = [w.HICON]
        u.DestroyWindow.argtypes = [w.HWND]
        u.SetForegroundWindow.argtypes = [w.HWND]
        self.restart = u.RegisterWindowMessageW("TaskbarCreated")
        self.old = None
        d = self.data
        d.size, d.id, d.callback, d.tip = c.sizeof(d), 1, CALLBACK, "MiniAgent"
        try:
            d.window = u.CreateWindowExW(0, "STATIC", "MiniAgent Tray", 0x80000000,
                                         0, 0, 0, 0, None, None, None, None)
            if not d.window or not self.restart:
                raise c.WinError(c.get_last_error())
            self.old = self.set_proc(d.window, -4, self.proc)
            d.icon = u.LoadImageW(None, path, 1, u.GetSystemMetrics(49), u.GetSystemMetrics(50), 16)
            if not self.old or not d.icon or not self.add():
                raise OSError("无法注册 MiniAgent 托盘图标")
        except Exception:
            self.close()
            raise

    def add(self):
        self.data.flags = MESSAGE | ICON | TIP
        return bool(self.shell(ADD, c.byref(self.data)))

    def notify(self, title, body, warning=False):
        d = self.data
        d.flags, d.style = INFO, 2 if warning else 1
        d.title, d.body = clip(title, 63), clip(body, 255)
        return bool(self.shell(MODIFY, c.byref(d)))

    def dispatch(self, hwnd, msg, wp, lp):
        # 不在原生回调中重入 Tk，交给桌面事件队列处理。
        if msg == self.restart:
            self.events.put(("tray", "restart"))
            return 0
        if msg == CALLBACK:
            action = {0x202: "show", 0x205: "menu", 0x405: "show"}.get(lp)
            if action:
                self.user.SetForegroundWindow(hwnd)
                self.events.put(("tray", action))
            return 0
        if msg == 0x10:  # WM_CLOSE 不能让隐藏窗口先于主程序销毁
            self.events.put(("tray", "exit"))
            return 0
        return self.user.CallWindowProcW(self.old, hwnd, msg, wp, lp)

    def menu(self):
        u = self.user
        u.CreatePopupMenu.restype = w.HMENU
        u.AppendMenuW.argtypes = [w.HMENU, w.UINT, c.c_size_t, w.LPCWSTR]
        u.TrackPopupMenu.argtypes = [w.HMENU, w.UINT, c.c_int, c.c_int, c.c_int, w.HWND, c.c_void_p]
        u.DestroyMenu.argtypes = [w.HMENU]
        menu = u.CreatePopupMenu()
        if not menu:
            return "show"
        try:
            for i, label in enumerate(("打开 MiniAgent", "任务中心", "定时任务", "退出 MiniAgent"), 1):
                u.AppendMenuW(menu, 0, i, label)
            point = w.POINT()
            u.GetCursorPos(c.byref(point))
            u.SetForegroundWindow(self.data.window)
            choice = u.TrackPopupMenu(menu, 0x102, point.x, point.y, 0, self.data.window, None)
            return {1: "show", 2: "tasks", 3: "cron", 4: "exit"}.get(choice)
        finally:
            u.DestroyMenu(menu)

    def close(self):
        d = self.data
        if d.window:
            self.shell(DELETE, c.byref(d))
            if self.old:
                self.set_proc(d.window, -4, self.old)
            self.user.DestroyWindow(d.window)
            d.window = None
        if d.icon:
            self.user.DestroyIcon(d.icon)
            d.icon = None
