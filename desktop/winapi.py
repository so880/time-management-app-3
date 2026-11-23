# -*- coding: utf-8 -*-
"""Windows の API（user32 / kernel32）を ctypes で呼ぶ部品。引数と戻り値の型（argtypes / restype）を宣言してから使う
（宣言しないと、64bit の Windows で HWND などの大きな値が int（32bit）に切られることがある）。

使っているのは pc_tracker.py（最前面ウィンドウ・タイトル・無操作の秒数・開いているウィンドウのタイトル）・
site_blocker.py（最前面のタイトル・最小化）・
lock_notice.py（最前面のウィンドウがある画面・最前面に置く）。ctypes の宣言はここだけに書く。
標準ライブラリだけで書く（venv の python と、小窓を動かす python のどちらからも import できるように）。
"""
import ctypes
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD), ("szDevice", wintypes.WCHAR * 32)]


SW_MINIMIZE = 6
HWND_TOPMOST = -1
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x0001, 0x0002, 0x0010
MONITOR_DEFAULTTONEAREST = 2


user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
user32.GetLastInputInfo.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromWindow.restype = wintypes.HMONITOR
user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFOEXW)]
user32.GetMonitorInfoW.restype = wintypes.BOOL
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_uint]
user32.SetWindowPos.restype = wintypes.BOOL
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
kernel32.GetTickCount.argtypes = []
kernel32.GetTickCount.restype = wintypes.DWORD   # 49.7日で 0 に戻る 32bit の値（差は tick_diff_ms で取る）


def tick_diff_ms(now_tick: int, then_tick: int) -> int:
    """GetTickCount どうしの差（ミリ秒）。49.7日ごとに 0 に戻っても正しい差になる"""
    return (int(now_tick) - int(then_tick)) & 0xFFFFFFFF


def idle_seconds() -> float:
    """最後のキー・マウス操作からの秒数（取れなければ 0）"""
    lii = LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
    if not user32.GetLastInputInfo(ctypes.byref(lii)):
        return 0.0
    return tick_diff_ms(kernel32.GetTickCount(), lii.dwTime) / 1000.0


def foreground_window():
    """最前面ウィンドウのハンドル（無ければ None）"""
    return user32.GetForegroundWindow() or None


def window_title(hwnd) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def window_pid(hwnd) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def foreground_title() -> str:
    """最前面ウィンドウのタイトル（無ければ ""）"""
    hwnd = foreground_window()
    return window_title(hwnd) if hwnd else ""


def minimize(hwnd) -> None:
    """ウィンドウを最小化する"""
    if hwnd:
        user32.ShowWindow(hwnd, SW_MINIMIZE)


def window_rect(hwnd):
    """ウィンドウの位置と大きさ（RECT）。取れなければ None"""
    r = wintypes.RECT()
    return r if user32.GetWindowRect(hwnd, ctypes.byref(r)) else None


def monitor_info(hwnd):
    """そのウィンドウがある画面の情報（MONITORINFOEXW：szDevice・rcMonitor・rcWork）。取れなければ None"""
    hmon = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    if not hmon:
        return None
    info = MONITORINFOEXW()
    info.cbSize = ctypes.sizeof(MONITORINFOEXW)
    return info if user32.GetMonitorInfoW(hmon, ctypes.byref(info)) else None


def set_topmost(hwnd) -> None:
    """最前面に置く（入力は奪わない：SWP_NOACTIVATE。位置と大きさは変えない）"""
    user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)


def visible_window_titles() -> list[str]:
    """開いている（見える状態の）最上位のウィンドウのタイトル。最小化されたものも含む（タイトルの無いものは除く）。
    自動のタイマー（pc_tracker）が「動画サイトが開いているか」を見るのに使う"""
    out: list[str] = []

    def one(hwnd, _lparam):
        try:
            if user32.IsWindowVisible(hwnd):
                t = window_title(hwnd)
                if t:
                    out.append(t)
        except Exception:
            pass   # 1つのウィンドウが読めなくても、ほかは続ける
        return True

    user32.EnumWindows(WNDENUMPROC(one), 0)
    return out
