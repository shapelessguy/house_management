"""The Win32 calls the Windows backend makes, through ctypes: no pywin32 needed.

Imported only on Windows (ctypes.WinDLL exists only there).
"""
from __future__ import annotations

import ctypes
import uuid
from ctypes import wintypes as W

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
ole32 = ctypes.WinDLL("ole32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")
try:
    shcore = ctypes.WinDLL("shcore")
except OSError:          # before Windows 8.1
    shcore = None

LONG_PTR = ctypes.c_ssize_t
HRESULT = ctypes.c_long

# ---------------------------------------------------------------- constants

GWL_STYLE, GWL_EXSTYLE = -16, -20
WS_CAPTION = 0x00C00000
WS_EX_TOPMOST, WS_EX_TOOLWINDOW, WS_EX_APPWINDOW, WS_EX_NOACTIVATE = 0x8, 0x80, 0x40000, 0x08000000
GW_OWNER = 4
SW_HIDE, SW_SHOWNORMAL, SW_MAXIMIZE, SW_SHOWNOACTIVATE, SW_SHOWMINNOACTIVE, SW_RESTORE = 0, 1, 3, 4, 7, 9
SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE = 0x1, 0x2, 0x4, 0x10
HWND_TOPMOST, HWND_NOTOPMOST = W.HWND(-1), W.HWND(-2)
WM_CLOSE, WM_HOTKEY, WM_QUIT, WM_APP = 0x0010, 0x0312, 0x0012, 0x8000
MONITOR_DEFAULTTONEAREST = 2
MONITORINFOF_PRIMARY = 1
MDT_EFFECTIVE_DPI = 0
DWMWA_EXTENDED_FRAME_BOUNDS, DWMWA_CLOAKED = 9, 14
DWM_CLOAKED_SHELL = 2
EDD_GET_DEVICE_INTERFACE_NAME = 1
MOD_NOREPEAT = 0x4000
ERROR_HOTKEY_ALREADY_REGISTERED = 1409
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = ctypes.c_void_p(-4)
COINIT_APARTMENTTHREADED = 0x2
SIIGBF_ICONONLY = 0x4
DIB_RGB_COLORS = 0
VT_LPWSTR = 31
ENUM_CURRENT_SETTINGS = -1
DISPLAY_DEVICE_ATTACHED_TO_DESKTOP = 0x1
DM_POSITION = 0x20
CDS_UPDATEREGISTRY, CDS_SET_PRIMARY, CDS_NORESET = 0x1, 0x10, 0x10000000
DISP_CHANGE_SUCCESSFUL = 0

# ---------------------------------------------------------------- structures


class RECT(ctypes.Structure):
    _fields_ = [("left", W.LONG), ("top", W.LONG), ("right", W.LONG), ("bottom", W.LONG)]


class POINT(ctypes.Structure):
    _fields_ = [("x", W.LONG), ("y", W.LONG)]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", W.DWORD), ("rcMonitor", RECT), ("rcWork", RECT), ("dwFlags", W.DWORD),
                ("szDevice", W.WCHAR * 32)]


class DISPLAY_DEVICEW(ctypes.Structure):
    _fields_ = [("cb", W.DWORD), ("DeviceName", W.WCHAR * 32), ("DeviceString", W.WCHAR * 128),
                ("StateFlags", W.DWORD), ("DeviceID", W.WCHAR * 128), ("DeviceKey", W.WCHAR * 128)]


class DEVMODEW(ctypes.Structure):
    """The display variant of the union (position, orientation)."""
    _fields_ = [("dmDeviceName", W.WCHAR * 32), ("dmSpecVersion", W.WORD), ("dmDriverVersion", W.WORD),
                ("dmSize", W.WORD), ("dmDriverExtra", W.WORD), ("dmFields", W.DWORD),
                ("dmPosition", POINT), ("dmDisplayOrientation", W.DWORD), ("dmDisplayFixedOutput", W.DWORD),
                ("dmColor", ctypes.c_short), ("dmDuplex", ctypes.c_short), ("dmYResolution", ctypes.c_short),
                ("dmTTOption", ctypes.c_short), ("dmCollate", ctypes.c_short), ("dmFormName", W.WCHAR * 32),
                ("dmLogPixels", W.WORD), ("dmBitsPerPel", W.DWORD), ("dmPelsWidth", W.DWORD),
                ("dmPelsHeight", W.DWORD), ("dmDisplayFlags", W.DWORD), ("dmDisplayFrequency", W.DWORD),
                ("dmICMMethod", W.DWORD), ("dmICMIntent", W.DWORD), ("dmMediaType", W.DWORD),
                ("dmDitherType", W.DWORD), ("dmReserved1", W.DWORD), ("dmReserved2", W.DWORD),
                ("dmPanningWidth", W.DWORD), ("dmPanningHeight", W.DWORD)]


class WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [("length", W.UINT), ("flags", W.UINT), ("showCmd", W.UINT), ("ptMinPosition", POINT),
                ("ptMaxPosition", POINT), ("rcNormalPosition", RECT)]


class MSG(ctypes.Structure):
    _fields_ = [("hwnd", W.HWND), ("message", W.UINT), ("wParam", W.WPARAM), ("lParam", W.LPARAM),
                ("time", W.DWORD), ("pt", POINT)]


class GUID(ctypes.Structure):
    _fields_ = [("bytes", ctypes.c_ubyte * 16)]

    @classmethod
    def of(cls, text: str) -> "GUID":
        g = cls()
        ctypes.memmove(g.bytes, uuid.UUID(text).bytes_le, 16)
        return g


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", W.DWORD)]


class PROPVARIANT(ctypes.Structure):
    _fields_ = [("vt", W.USHORT), ("r1", W.WORD), ("r2", W.WORD), ("r3", W.WORD), ("ptr", ctypes.c_void_p),
                ("pad", ctypes.c_void_p)]


class ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", W.BOOL), ("xHotspot", W.DWORD), ("yHotspot", W.DWORD),
                ("hbmMask", W.HBITMAP), ("hbmColor", W.HBITMAP)]


class BITMAP(ctypes.Structure):
    _fields_ = [("bmType", W.LONG), ("bmWidth", W.LONG), ("bmHeight", W.LONG), ("bmWidthBytes", W.LONG),
                ("bmPlanes", W.WORD), ("bmBitsPixel", W.WORD), ("bmBits", ctypes.c_void_p)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", W.DWORD), ("biWidth", W.LONG), ("biHeight", W.LONG), ("biPlanes", W.WORD),
                ("biBitCount", W.WORD), ("biCompression", W.DWORD), ("biSizeImage", W.DWORD),
                ("biXPelsPerMeter", W.LONG), ("biYPelsPerMeter", W.LONG), ("biClrUsed", W.DWORD),
                ("biClrImportant", W.DWORD)]


class SIZE(ctypes.Structure):
    _fields_ = [("cx", W.LONG), ("cy", W.LONG)]


WNDENUMPROC = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
MONITORENUMPROC = ctypes.WINFUNCTYPE(W.BOOL, W.HMONITOR, W.HDC, ctypes.POINTER(RECT), W.LPARAM)


def _proto(lib, name, restype, *argtypes):
    f = getattr(lib, name)
    f.restype, f.argtypes = restype, list(argtypes)
    return f


# ---------------------------------------------------------------- functions

EnumWindows = _proto(user32, "EnumWindows", W.BOOL, WNDENUMPROC, W.LPARAM)
EnumChildWindows = _proto(user32, "EnumChildWindows", W.BOOL, W.HWND, WNDENUMPROC, W.LPARAM)
GetWindowTextLengthW = _proto(user32, "GetWindowTextLengthW", ctypes.c_int, W.HWND)
GetWindowTextW = _proto(user32, "GetWindowTextW", ctypes.c_int, W.HWND, W.LPWSTR, ctypes.c_int)
GetClassNameW = _proto(user32, "GetClassNameW", ctypes.c_int, W.HWND, W.LPWSTR, ctypes.c_int)
IsWindow = _proto(user32, "IsWindow", W.BOOL, W.HWND)
IsWindowVisible = _proto(user32, "IsWindowVisible", W.BOOL, W.HWND)
IsIconic = _proto(user32, "IsIconic", W.BOOL, W.HWND)
IsZoomed = _proto(user32, "IsZoomed", W.BOOL, W.HWND)
GetWindow = _proto(user32, "GetWindow", W.HWND, W.HWND, W.UINT)
GetWindowLongPtrW = _proto(user32, "GetWindowLongPtrW", LONG_PTR, W.HWND, ctypes.c_int)
GetWindowThreadProcessId = _proto(user32, "GetWindowThreadProcessId", W.DWORD, W.HWND, ctypes.POINTER(W.DWORD))
GetWindowRect = _proto(user32, "GetWindowRect", W.BOOL, W.HWND, ctypes.POINTER(RECT))
GetWindowPlacement = _proto(user32, "GetWindowPlacement", W.BOOL, W.HWND, ctypes.POINTER(WINDOWPLACEMENT))
GetForegroundWindow = _proto(user32, "GetForegroundWindow", W.HWND)
SetForegroundWindow = _proto(user32, "SetForegroundWindow", W.BOOL, W.HWND)
AllowSetForegroundWindow = _proto(user32, "AllowSetForegroundWindow", W.BOOL, W.DWORD)
ASFW_ANY = 0xFFFFFFFF


def allow_any_foreground() -> None:
    """Pass this process's right to take the focus (it has it right after its hotkey) to the
    next program that asks: a window of a helper process of ours."""
    AllowSetForegroundWindow(ASFW_ANY)


BringWindowToTop = _proto(user32, "BringWindowToTop", W.BOOL, W.HWND)


def take_foreground(hwnd: int) -> bool:
    """Bring a window of ours to the front, with the focus, though another program has it
    (the browser whose page asked for the window). Windows refuses that to a program in the
    background, except while a key is down: Alt is held for the moment it takes, as Alt+Tab
    does, and let go in our window."""
    from .input import _key, _send
    if GetForegroundWindow() == hwnd:
        return True
    VK_MENU = 0x12
    try:
        _send([_key(VK_MENU, False)])
    except OSError:
        pass        # an elevated program has the focus: it may still work
    try:
        BringWindowToTop(hwnd)
        return bool(SetForegroundWindow(hwnd))
    finally:
        try:
            _send([_key(VK_MENU, True)])
        except OSError:
            pass
SetWindowPos = _proto(user32, "SetWindowPos", W.BOOL, W.HWND, W.HWND, ctypes.c_int, ctypes.c_int,
                      ctypes.c_int, ctypes.c_int, W.UINT)
ShowWindow = _proto(user32, "ShowWindow", W.BOOL, W.HWND, ctypes.c_int)
PostMessageW = _proto(user32, "PostMessageW", W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
MonitorFromWindow = _proto(user32, "MonitorFromWindow", W.HMONITOR, W.HWND, W.DWORD)
EnumDisplayMonitors = _proto(user32, "EnumDisplayMonitors", W.BOOL, W.HDC, ctypes.POINTER(RECT), MONITORENUMPROC, W.LPARAM)
GetMonitorInfoW = _proto(user32, "GetMonitorInfoW", W.BOOL, W.HMONITOR, ctypes.POINTER(MONITORINFOEXW))
EnumDisplayDevicesW = _proto(user32, "EnumDisplayDevicesW", W.BOOL, W.LPCWSTR, W.DWORD,
                             ctypes.POINTER(DISPLAY_DEVICEW), W.DWORD)
EnumDisplaySettingsW = _proto(user32, "EnumDisplaySettingsW", W.BOOL, W.LPCWSTR, W.DWORD, ctypes.POINTER(DEVMODEW))
ChangeDisplaySettingsExW = _proto(user32, "ChangeDisplaySettingsExW", W.LONG, W.LPCWSTR, ctypes.POINTER(DEVMODEW),
                                  W.HWND, W.DWORD, ctypes.c_void_p)
RegisterHotKey = _proto(user32, "RegisterHotKey", W.BOOL, W.HWND, ctypes.c_int, W.UINT, W.UINT)
UnregisterHotKey = _proto(user32, "UnregisterHotKey", W.BOOL, W.HWND, ctypes.c_int)
GetMessageW = _proto(user32, "GetMessageW", W.BOOL, ctypes.POINTER(MSG), W.HWND, W.UINT, W.UINT)
PeekMessageW = _proto(user32, "PeekMessageW", W.BOOL, ctypes.POINTER(MSG), W.HWND, W.UINT, W.UINT, W.UINT)
PostThreadMessageW = _proto(user32, "PostThreadMessageW", W.BOOL, W.DWORD, W.UINT, W.WPARAM, W.LPARAM)
DestroyIcon = _proto(user32, "DestroyIcon", W.BOOL, W.HICON)
GetIconInfo = _proto(user32, "GetIconInfo", W.BOOL, W.HICON, ctypes.POINTER(ICONINFO))
GetDC = _proto(user32, "GetDC", W.HDC, W.HWND)
ReleaseDC = _proto(user32, "ReleaseDC", ctypes.c_int, W.HWND, W.HDC)
GetCurrentThreadId = _proto(kernel32, "GetCurrentThreadId", W.DWORD)
GetObjectW = _proto(gdi32, "GetObjectW", ctypes.c_int, W.HANDLE, ctypes.c_int, ctypes.c_void_p)
GetDIBits = _proto(gdi32, "GetDIBits", ctypes.c_int, W.HDC, W.HBITMAP, W.UINT, W.UINT, ctypes.c_void_p,
                   ctypes.POINTER(BITMAPINFOHEADER), W.UINT)
DeleteObject = _proto(gdi32, "DeleteObject", W.BOOL, W.HGDIOBJ)
ExtractIconExW = _proto(shell32, "ExtractIconExW", W.UINT, W.LPCWSTR, ctypes.c_int, ctypes.POINTER(W.HICON),
                        ctypes.POINTER(W.HICON), W.UINT)
ShellExecuteW = _proto(shell32, "ShellExecuteW", W.HINSTANCE, W.HWND, W.LPCWSTR, W.LPCWSTR, W.LPCWSTR,
                       W.LPCWSTR, ctypes.c_int)
SHCreateItemFromParsingName = _proto(shell32, "SHCreateItemFromParsingName", HRESULT, W.LPCWSTR, ctypes.c_void_p,
                                     ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))
SHGetPropertyStoreForWindow = _proto(shell32, "SHGetPropertyStoreForWindow", HRESULT, W.HWND, ctypes.POINTER(GUID),
                                     ctypes.POINTER(ctypes.c_void_p))
CoInitializeEx = _proto(ole32, "CoInitializeEx", HRESULT, ctypes.c_void_p, W.DWORD)
PropVariantClear = _proto(ole32, "PropVariantClear", HRESULT, ctypes.POINTER(PROPVARIANT))
DwmGetWindowAttribute = _proto(dwmapi, "DwmGetWindowAttribute", HRESULT, W.HWND, W.DWORD, ctypes.c_void_p, W.DWORD)
OpenProcess = _proto(kernel32, "OpenProcess", W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
CloseHandle = _proto(kernel32, "CloseHandle", W.BOOL, W.HANDLE)
GetApplicationUserModelId = _proto(kernel32, "GetApplicationUserModelId", W.LONG, W.HANDLE,
                                   ctypes.POINTER(ctypes.c_uint32), W.LPWSTR)
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
ERROR_ACCESS_DENIED = 5


# ---------------------------------------------------------------- helpers

def set_dpi_aware() -> None:
    """Per-monitor DPI aware, before any window is looked at: else Windows scales what it
    says about the windows of other screens (the old CyanManager did this first thing too)."""
    try:
        if user32.SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2):
            return
    except AttributeError:
        pass
    if shcore is not None:
        shcore.SetProcessDpiAwareness(2)


def com_init() -> None:
    """COM on this thread (S_FALSE when it already is: harmless)."""
    CoInitializeEx(None, COINIT_APARTMENTTHREADED)


def com_method(obj: int, index: int, restype, *argtypes):
    """Method `index` of a COM object's vtable (0-2 are QueryInterface, AddRef, Release)."""
    vtbl = ctypes.cast(ctypes.c_void_p(obj), ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[index])
    return lambda *args: fn(obj, *args)


def com_release(obj: int) -> None:
    if obj:
        com_method(obj, 2, W.ULONG)()


def window_text(hwnd) -> str:
    n = GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def class_name(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    GetClassNameW(hwnd, buf, 256)
    return buf.value


def window_pid(hwnd) -> int:
    pid = W.DWORD()
    GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def rect_of(r: RECT) -> tuple[int, int, int, int]:
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def frame_bounds(hwnd) -> RECT | None:
    """The window as seen: without the invisible resize borders GetWindowRect counts."""
    r = RECT()
    if DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r), ctypes.sizeof(r)) == 0:
        return r
    return None


def cloaked(hwnd) -> int:
    v = W.DWORD()
    if DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(v), ctypes.sizeof(v)) == 0:
        return v.value
    return 0


_IID_IPropertyStore = "886d8eeb-8cf2-4446-8d02-cdba1dbdcf99"
_PKEY_AppUserModel_ID = ("9f4c2855-9f79-4b39-a8d0-e1d42de1d5f3", 5)


def app_user_model_id(hwnd) -> str:
    """The AppUserModelID a window was given (store apps, web apps, programs that set one), or ""."""
    store = ctypes.c_void_p()
    if SHGetPropertyStoreForWindow(hwnd, ctypes.byref(GUID.of(_IID_IPropertyStore)), ctypes.byref(store)) != 0:
        return ""
    try:
        key = PROPERTYKEY(GUID.of(_PKEY_AppUserModel_ID[0]), _PKEY_AppUserModel_ID[1])
        pv = PROPVARIANT()
        get_value = com_method(store.value, 5, HRESULT, ctypes.POINTER(PROPERTYKEY), ctypes.POINTER(PROPVARIANT))
        if get_value(ctypes.byref(key), ctypes.byref(pv)) != 0:
            return ""
        try:
            return ctypes.wstring_at(pv.ptr) if pv.vt == VT_LPWSTR and pv.ptr else ""
        finally:
            PropVariantClear(ctypes.byref(pv))
    finally:
        com_release(store.value)


def process_app_user_model_id(pid: int) -> str:
    """A packaged (store) app's AppUserModelID, from its process: its windows often carry none
    of their own, while the Start menu names the app by it. "" for any other program."""
    h = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        n = ctypes.c_uint32(256)
        buf = ctypes.create_unicode_buffer(n.value)
        return buf.value if GetApplicationUserModelId(h, ctypes.byref(n), buf) == 0 else ""
    finally:
        CloseHandle(h)
