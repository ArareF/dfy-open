"""Windows 的窗口遮挡、在场和闭麦快捷键；窗口名不会离开本机。"""
import ctypes as C
from ctypes import wintypes as W
import struct
import time

from PIL import Image

user = C.WinDLL("user32", use_last_error=True)
kernel = C.WinDLL("kernel32", use_last_error=True)
gdi = C.WinDLL("gdi32", use_last_error=True)
user.SetProcessDpiAwarenessContext.argtypes = [W.HANDLE]
user.GetThreadDpiAwarenessContext.restype = W.HANDLE
user.GetAwarenessFromDpiAwarenessContext.argtypes = [W.HANDLE]
if not user.SetProcessDpiAwarenessContext(W.HANDLE(-4)):
    if user.GetAwarenessFromDpiAwarenessContext(user.GetThreadDpiAwarenessContext()) != 2:
        raise C.WinError(C.get_last_error())
user.GetForegroundWindow.restype = W.HWND
kernel.CreateToolhelp32Snapshot.restype = W.HANDLE
kernel.Process32FirstW.argtypes = kernel.Process32NextW.argtypes = [W.HANDLE, C.c_void_p]
kernel.CloseHandle.argtypes = [W.HANDLE]
user.GetDC.argtypes, user.GetDC.restype = [W.HWND], W.HDC
user.ReleaseDC.argtypes = [W.HWND, W.HDC]
gdi.CreateCompatibleDC.argtypes, gdi.CreateCompatibleDC.restype = [W.HDC], W.HDC
gdi.CreateDIBSection.argtypes = [W.HDC, C.c_void_p, W.UINT, C.POINTER(C.c_void_p), W.HANDLE, W.DWORD]
gdi.CreateDIBSection.restype = W.HBITMAP
gdi.SelectObject.argtypes, gdi.SelectObject.restype = [W.HDC, W.HGDIOBJ], W.HGDIOBJ
gdi.BitBlt.argtypes = [W.HDC] + [C.c_int] * 4 + [W.HDC, C.c_int, C.c_int, W.DWORD]
gdi.DeleteObject.argtypes, gdi.DeleteDC.argtypes = [W.HGDIOBJ], [W.HDC]
user.GetClassNameW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
user.GetWindowRect.argtypes = [W.HWND, C.POINTER(W.RECT)]
user.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
user.IsWindowVisible.argtypes = [W.HWND]
user.IsIconic.argtypes = [W.HWND]
user.MonitorFromWindow.argtypes = [W.HWND, W.DWORD]
user.MonitorFromWindow.restype = W.HANDLE
user.GetMonitorInfoW.argtypes = [W.HANDLE, C.c_void_p]
dwm = C.WinDLL("dwmapi", use_last_error=True)
dwm.DwmGetWindowAttribute.argtypes = [W.HWND, W.DWORD, C.c_void_p, W.DWORD]
user.HungWindowFromGhostWindow.argtypes = [W.HWND]
user.HungWindowFromGhostWindow.restype = W.HWND
user.GetWindowLongW.argtypes = [W.HWND, C.c_int]
user.IsWindow.argtypes = [W.HWND]
user.GetDpiForWindow.argtypes = [W.HWND]
user.GetWindowDisplayAffinity.argtypes = [W.HWND, C.POINTER(W.DWORD)]
user.GetWindowRgnBox.argtypes = [W.HWND, C.POINTER(W.RECT)]
user.GetLayeredWindowAttributes.argtypes = [W.HWND, C.POINTER(W.DWORD), C.POINTER(W.BYTE), C.POINTER(W.DWORD)]
kernel.CreateMutexW.argtypes, kernel.CreateMutexW.restype = [C.c_void_p, W.BOOL, W.LPCWSTR], W.HANDLE
kernel.CreateEventW.argtypes, kernel.CreateEventW.restype = [C.c_void_p, W.BOOL, W.BOOL, W.LPCWSTR], W.HANDLE
kernel.SetEvent.argtypes = [W.HANDLE]
kernel.WaitForSingleObject.argtypes = [W.HANDLE, W.DWORD]
callback_type = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
user.EnumWindows.argtypes = [callback_type, W.LPARAM]
user.EnumChildWindows.argtypes = [W.HWND, callback_type, W.LPARAM]


class Instance:
    def __init__(self, name):
        self.event = kernel.CreateEventW(None, False, False, name + ".wake")
        self.mutex = kernel.CreateMutexW(None, False, name)
        self.first = C.get_last_error() != 183
        if not self.event or not self.mutex:
            raise C.WinError(C.get_last_error())
        if not self.first:
            kernel.SetEvent(self.event)

    def wake(self):
        return kernel.WaitForSingleObject(self.event, 0) == 0

    def close(self):
        kernel.CloseHandle(self.mutex)
        kernel.CloseHandle(self.event)


def normal(name):
    return name.strip().lower().removesuffix(".exe")


def left_pressed():
    return bool(user.GetAsyncKeyState(1) & 0x8000)


class LastInput(C.Structure):
    _fields_ = [("size", W.UINT), ("tick", W.DWORD)]


class Process(C.Structure):
    _fields_ = [("size", W.DWORD), ("usage", W.DWORD), ("pid", W.DWORD), ("heap", C.c_void_p), ("module", W.DWORD),
                ("threads", W.DWORD), ("parent", W.DWORD), ("priority", W.LONG), ("flags", W.DWORD), ("name", W.WCHAR * 260)]


class Monitor(C.Structure):
    _fields_ = [("size", W.DWORD), ("screen", W.RECT), ("work", W.RECT), ("flags", W.DWORD)]


def process_names():
    """每个进程叫什么。照系统的清单读，用管理员身份开的也读得到。"""
    names, entry = {}, Process()
    entry.size = C.sizeof(Process)
    snapshot = kernel.CreateToolhelp32Snapshot(2, 0)
    if snapshot == W.HANDLE(-1).value:
        raise C.WinError(C.get_last_error())
    try:
        more = kernel.Process32FirstW(snapshot, C.byref(entry))
        if not more:
            raise C.WinError(C.get_last_error())
        while more:
            names[entry.pid] = normal(entry.name)
            more = kernel.Process32NextW(snapshot, C.byref(entry))
        if C.get_last_error() != 18:
            raise C.WinError(C.get_last_error())
    finally:
        kernel.CloseHandle(snapshot)
    return names


def subtract(rect, cover):
    l, t, r, b = rect
    x, y, right, bottom = max(l, cover[0]), max(t, cover[1]), min(r, cover[2]), min(b, cover[3])
    if x >= right or y >= bottom:
        return [rect]
    return [piece for piece in [(l, t, r, y), (l, bottom, r, b), (l, y, x, bottom), (right, y, r, bottom)]
            if piece[0] < piece[2] and piece[1] < piece[3]]


def listed(hwnd, names, blocked):
    original = user.HungWindowFromGhostWindow(hwnd)
    if original:
        hwnd = original
    pids = set()

    @callback_type
    def collect(window, _):
        pid = W.DWORD()
        user.GetWindowThreadProcessId(window, C.byref(pid))
        pids.add(pid.value)
        return True

    collect(hwnd, 0)
    user.EnumChildWindows(hwnd, collect, 0)  # 返回值没有成功/失败含义
    if not pids <= names.keys():
        raise OSError("窗口所属进程没有列出来")
    return any(names[pid] in blocked for pid in pids)


def opaque(hwnd):
    style = user.GetWindowLongW(hwnd, -20)
    if style & (0x80 | 0x20 | 0x8 | 0x200000) or style & 0x8000000 and not style & 0x40000:
        return False
    if style & 0x80000:
        key, alpha, flags = W.DWORD(), W.BYTE(), W.DWORD()
        if not user.GetLayeredWindowAttributes(hwnd, C.byref(key), C.byref(alpha), C.byref(flags)) or flags.value & 1 or not flags.value & 2 or alpha.value != 255:
            return False
    affinity, region = W.DWORD(), W.RECT()
    return bool(user.GetWindowDisplayAffinity(hwnd, C.byref(affinity))) and affinity.value == 0 and user.GetWindowRgnBox(hwnd, C.byref(region)) == 0


def rectangles(blocked):
    if not blocked:
        return []
    result, covers, errors, names = [], [], [], process_names()
    blocked = {normal(name) for name in blocked}
    foreground = user.GetForegroundWindow()
    if not foreground or listed(foreground, names, blocked):
        raise PermissionError("前台窗口不能分享")

    @callback_type
    def each(hwnd, _):
        if not user.IsWindowVisible(hwnd) or user.IsIconic(hwnd):
            return True
        try:
            cloaked = W.DWORD()
            if dwm.DwmGetWindowAttribute(hwnd, 14, C.byref(cloaked), C.sizeof(cloaked)) == 0 and cloaked.value:
                return True
            hidden = listed(hwnd, names, blocked)
            rect = W.RECT()
            if not user.GetWindowRect(hwnd, C.byref(rect)):
                if hidden and user.IsWindow(hwnd):
                    raise C.WinError(C.get_last_error())
                return True
            frame = W.RECT()
            if dwm.DwmGetWindowAttribute(hwnd, 9, C.byref(frame), C.sizeof(frame)) == 0:
                rect = frame
            box = rect.left, rect.top, rect.right, rect.bottom
            if hidden:
                pieces = [box]
                for cover in covers:
                    pieces = [part for piece in pieces for part in subtract(piece, cover)]
                result.extend(pieces)
            if opaque(hwnd):
                inset = round(8 * user.GetDpiForWindow(hwnd) / 96)
                covers.append((box[0] + inset, box[1] + inset, box[2] - inset, box[3] - inset))
        except OSError as error:
            errors.append(error)
            return False
        return True

    success = user.EnumWindows(each, 0)
    if errors:
        raise errors[0]
    if not success:
        raise C.WinError(C.get_last_error())
    return result


def grab(x, y, w, h):
    """只读这一块屏幕。她的窗口藏着的时间就是这么久，越短越好。"""
    header, bits = C.create_string_buffer(struct.pack("<IiiHHIIiiII", 40, w, -h, 1, 32, 0, 0, 0, 0, 0, 0)), C.c_void_p()
    screen = user.GetDC(None)
    memory = gdi.CreateCompatibleDC(screen)
    bitmap = gdi.CreateDIBSection(screen, header, 0, C.byref(bits), None, 0)
    old = gdi.SelectObject(memory, bitmap)
    try:
        if not gdi.BitBlt(memory, 0, 0, w, h, screen, x, y, 0x00CC0020):
            raise C.WinError(C.get_last_error())
        return Image.frombytes("RGB", (w, h), C.string_at(bits, w * h * 4), "raw", "BGRX")
    finally:
        gdi.SelectObject(memory, old)
        gdi.DeleteObject(bitmap)
        gdi.DeleteDC(memory)
        user.ReleaseDC(None, screen)


def capture(blocked, screen):
    before = rectangles(blocked)
    x, y, w, h = screen
    x += user.GetSystemMetrics(76)
    y += user.GetSystemMetrics(77)
    image = grab(x, y, w, h)
    after = rectangles(blocked)
    masks = [(max(0, l - x), max(0, t - y), min(w - 1, r - x), min(h - 1, b - y))
             for l, t, r, b in before + after if r > x and b > y and l < x + w and t < y + h]
    return image, masks


def activity():
    last = LastInput(C.sizeof(LastInput), 0)
    if not user.GetLastInputInfo(C.byref(last)):
        raise C.WinError(C.get_last_error())
    idle = ((kernel.GetTickCount() - last.tick) & 0xffffffff) / 1000
    hwnd, rect = user.GetForegroundWindow(), W.RECT()
    user.GetWindowRect(hwnd, C.byref(rect))
    monitor = Monitor()
    monitor.size = C.sizeof(Monitor)
    user.GetMonitorInfoW(user.MonitorFromWindow(hwnd, 2), C.byref(monitor))
    screen = monitor.screen
    name = C.create_unicode_buffer(64)
    user.GetClassNameW(hwnd, name, 64)
    # 停在桌面上也铺满整个屏幕，不算
    fullscreen = name.value not in ("Progman", "WorkerW") and rect.left <= screen.left and rect.top <= screen.top and rect.right >= screen.right and rect.bottom >= screen.bottom
    return idle, fullscreen


class Presence:
    def __init__(self, idle_seconds):
        self.idle_seconds = idle_seconds
        self.sounding = None
        self.active = float("-inf")

    def sample(self, now, idle, fullscreen, sound):
        if not sound:
            self.sounding = None
        elif self.sounding is None:
            self.sounding = now
        if fullscreen or self.sounding is not None and now - self.sounding >= 4:
            self.active = now
        return idle < self.idle_seconds or now - self.active < self.idle_seconds


def hotkey():
    message = W.MSG()
    return message.wParam if user.PeekMessageW(C.byref(message), 0, 0x0312, 0x0312, 1) else 0


def register_hotkey(shortcut, slot=1):
    parts = shortcut.split("+")
    modifiers = 0x4000
    for key in parts[:-1]:
        modifiers |= {"Ctrl": 0x0002, "Alt": 0x0001, "Shift": 0x0004}[key]
    return bool(user.RegisterHotKey(0, slot, modifiers, ord(parts[-1])))


def unregister_input():
    user.UnregisterHotKey(0, 2)
