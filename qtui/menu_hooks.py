# -*- coding: utf-8 -*-
"""非激活托盘菜单的全局鼠标/键盘钩子。

Fluent 菜单用 WA_ShowWithoutActivating + WindowDoesNotAcceptFocus 显示，
这样 Win11「隐藏图标」浮窗不会因为菜单抢前台而收起；代价是菜单不会自动
响应“点外部关闭”和 Esc，本模块在菜单显示期间临时挂低级钩子补上：

- 鼠标按下且位置在菜单窗口外：吞掉这次点击并关闭菜单；
- Esc：吞掉并关闭菜单。
"""
import ctypes
from ctypes import wintypes

from PySide6.QtCore import QEvent, QPoint, QPointF, QTimer, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

# 独立 WinDLL 实例：避免和 hotkey.py 共用函数原型（两者回调类型不同）
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(
    LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

WH_MOUSE_LL = 14
WH_KEYBOARD_LL = 13
HC_ACTION = 0
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
VK_ESCAPE = 0x1B
LLKHF_INJECTED = 0x10
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_MBUTTONDOWN = 0x0207
_MOUSE_EVENTS = (
    WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP,
    WM_RBUTTONDOWN, WM_MBUTTONDOWN)

# 菜单弹出/结束的无障碍事件：原生菜单会发，Explorer 靠它判断“菜单开着”
EVENT_SYSTEM_MENUPOPUPSTART = 0x0006
EVENT_SYSTEM_MENUPOPUPEND = 0x0007
OBJID_CLIENT = -4
SW_SHOWNOACTIVATE = 4


class POINT(ctypes.Structure):
    _fields_ = (("x", wintypes.LONG), ("y", wintypes.LONG))


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = (
        ("pt", POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    )


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = (
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    )


class RECT(ctypes.Structure):
    _fields_ = (
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    )


user32.SetWindowsHookExW.argtypes = [
    ctypes.c_int, HOOKPROC, ctypes.c_void_p, wintypes.DWORD]
user32.SetWindowsHookExW.restype = ctypes.c_void_p
user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL
user32.CallNextHookEx.argtypes = [
    ctypes.c_void_p, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.NotifyWinEvent.argtypes = [
    wintypes.DWORD, wintypes.HWND, wintypes.LONG, wintypes.LONG]
user32.NotifyWinEvent.restype = None
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetClassNameW.argtypes = [
    wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = wintypes.HWND
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.GetWindowThreadProcessId.argtypes = [
    wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.AttachThreadInput.argtypes = [
    wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
user32.AttachThreadInput.restype = wintypes.BOOL
user32.BringWindowToTop.argtypes = [wintypes.HWND]
user32.BringWindowToTop.restype = wintypes.BOOL
kernel32.GetModuleHandleW.restype = ctypes.c_void_p
kernel32.GetCurrentThreadId.restype = wintypes.DWORD

_menu = None
_hook_mouse = None
_hook_kb = None
_proc_mouse = None
_proc_kb = None
_press_item = None
_press_action = None


def _rect():
    try:
        hwnd = int(_menu.winId())
        rc = RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(rc)):
            return rc
    except Exception:
        pass
    return None


def _inside(pt):
    rc = _rect()
    return bool(rc) and rc.left <= pt.x < rc.right and rc.top <= pt.y < rc.bottom


def _hit(pt):
    """物理鼠标坐标 -> (菜单项, QAction)，点在空白/菜单外返回 (None, None)。"""
    try:
        rc = _rect()
        if not rc:
            return None, None
        dpr = _menu.devicePixelRatioF() or 1.0
        local = QPoint(
            int((pt.x - rc.left) / dpr), int((pt.y - rc.top) / dpr))
        view = getattr(_menu, "view", None)
        if view is None:
            return None, None
        vp = view.viewport().mapFrom(_menu, local)
        item = view.itemAt(vp)
        if item is None:
            return None, None
        return item, item.data(Qt.UserRole)
    except Exception:
        return None, None


def _close():
    if _menu is not None:
        QTimer.singleShot(0, _menu.close)


def _trigger(action):
    try:
        action.trigger()
    except Exception:
        pass
    if _menu is not None:
        _menu.close()


def _mouse_proc(nCode, wParam, lParam):
    global _press_item, _press_action
    if nCode == HC_ACTION and wParam in _MOUSE_EVENTS:
        info = ctypes.cast(
            lParam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
        inside = _inside(info.pt)
        if wParam == WM_MOUSEMOVE:
            if inside and _menu is not None:
                rc = _rect()
                view = getattr(_menu, "view", None)
                if rc is not None and view is not None:
                    dpr = _menu.devicePixelRatioF() or 1.0
                    local = QPoint(
                        int((info.pt.x - rc.left) / dpr),
                        int((info.pt.y - rc.top) / dpr))
                    vp = view.viewport().mapFrom(_menu, local)
                    view.viewport().setAttribute(Qt.WA_UnderMouse, True)
                    QApplication.sendEvent(
                        view.viewport(),
                        QMouseEvent(
                            QEvent.MouseMove, QPointF(vp), QPointF(vp),
                            Qt.NoButton, Qt.NoButton, Qt.NoModifier))
            return user32.CallNextHookEx(
                _hook_mouse, nCode, wParam, lParam)

        if wParam in (WM_RBUTTONDOWN, WM_MBUTTONDOWN):
            # 任何右键/中键都关闭菜单
            _press_item = _press_action = None
            _close()
            return 1

        if wParam == WM_LBUTTONDOWN:
            if not inside:
                _press_item = _press_action = None
                _close()
                return 1
            item, action = _hit(info.pt)
            if item is not None and action is not None:
                _press_item, _press_action = item, action
                return 1          # 自己处理，不给非激活菜单
            _press_item = _press_action = None
            _close()
            return 1

        if wParam == WM_LBUTTONUP:
            item, action = _press_item, _press_action
            _press_item = _press_action = None
            if item is not None and action is not None:
                hit_item, _ = _hit(info.pt) if inside else (None, None)
                if hit_item is item:
                    QTimer.singleShot(0, lambda a=action: _trigger(a))
                return 1
            if inside:
                return 1
            _close()
            return 1
    return user32.CallNextHookEx(_hook_mouse, nCode, wParam, lParam)


def _kb_proc(nCode, wParam, lParam):
    if nCode == HC_ACTION and wParam in (WM_KEYDOWN, WM_SYSKEYDOWN):
        info = ctypes.cast(
            lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
        if not (info.flags & LLKHF_INJECTED) and info.vkCode == VK_ESCAPE:
            _close()
            return 1
    return user32.CallNextHookEx(_hook_kb, nCode, wParam, lParam)


_keeper_token = 0
_flyout_hwnd = 0
_popup_started = False


def _class_of(hwnd):
    if not hwnd:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, buf, 256)
        return buf.value
    except Exception:
        return ""


def capture_flyout():
    """返回 Win11 隐藏图标浮窗的 HWND（找不到返回 None）。"""
    fg = int(user32.GetForegroundWindow() or 0)
    if fg:
        cls = _class_of(fg).lower()
        if "overflow" in cls or "xamlisland" in cls:
            return fg
    for name in ("TopLevelWindowForOverflowXamlIsland",
                 "NotifyIconOverflowWindow"):
        try:
            hwnd = user32.FindWindowW(name, None)
            if hwnd:
                return int(hwnd)
        except Exception:
            pass
    return None


def _force_foreground(hwnd):
    """把浮窗重新设为前台；必要时先 SW_SHOWNOACTIVATE 重新显示。"""
    if not hwnd or not user32.IsWindow(hwnd):
        return
    if not user32.IsWindowVisible(hwnd):
        user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
    fg = int(user32.GetForegroundWindow() or 0)
    if fg == hwnd:
        return
    fg_tid = user32.GetWindowThreadProcessId(fg, None)
    target_tid = user32.GetWindowThreadProcessId(hwnd, None)
    cur_tid = kernel32.GetCurrentThreadId()
    attached_fg = bool(
        fg_tid and fg_tid != cur_tid
        and user32.AttachThreadInput(fg_tid, cur_tid, True))
    attached_target = bool(
        target_tid and target_tid != cur_tid and target_tid != fg_tid
        and user32.AttachThreadInput(target_tid, cur_tid, True))
    try:
        user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached_target:
            user32.AttachThreadInput(target_tid, cur_tid, False)
        if attached_fg:
            user32.AttachThreadInput(fg_tid, cur_tid, False)


def _keeper_tick(token, hwnd):
    if token != _keeper_token:
        return
    if _menu is None or not _menu.isVisible():
        return
    _force_foreground(hwnd)


def restore_flyout(hwnd):
    """菜单显示后把浮窗抢回前台并短暂重试，避免它被 Explorer 收起。"""
    global _keeper_token, _flyout_hwnd
    _flyout_hwnd = int(hwnd or 0)
    _keeper_token += 1
    token = _keeper_token
    for delay in (0, 60, 180, 400, 800):
        QTimer.singleShot(
            delay, lambda t=token, h=_flyout_hwnd: _keeper_tick(t, h))


def notify_popup_start(menu):
    """模拟原生菜单的 MENUPOPUPSTART，让 Explorer 知道有菜单打开。"""
    global _popup_started
    try:
        user32.NotifyWinEvent(
            EVENT_SYSTEM_MENUPOPUPSTART, int(menu.winId()), OBJID_CLIENT, 0)
        _popup_started = True
    except Exception:
        pass


def notify_popup_end(menu=None):
    global _popup_started
    if not _popup_started:
        return
    _popup_started = False
    try:
        m = menu if menu is not None else _menu
        if m is not None:
            user32.NotifyWinEvent(
                EVENT_SYSTEM_MENUPOPUPEND, int(m.winId()), OBJID_CLIENT, 0)
    except Exception:
        pass


def install(menu):
    """菜单显示前调用；在菜单窗口所属的 Qt 主线程装钩子。"""
    global _menu, _hook_mouse, _hook_kb, _proc_mouse, _proc_kb
    uninstall()
    _menu = menu
    hmod = kernel32.GetModuleHandleW(None)
    _proc_mouse = HOOKPROC(_mouse_proc)
    _proc_kb = HOOKPROC(_kb_proc)
    _hook_mouse = user32.SetWindowsHookExW(
        WH_MOUSE_LL, _proc_mouse, hmod, 0)
    _hook_kb = user32.SetWindowsHookExW(
        WH_KEYBOARD_LL, _proc_kb, hmod, 0)


def uninstall():
    global _menu, _hook_mouse, _hook_kb, _proc_mouse, _proc_kb
    global _keeper_token, _press_item, _press_action
    _keeper_token += 1
    _press_item = _press_action = None
    notify_popup_end()
    if _hook_mouse:
        try:
            user32.UnhookWindowsHookEx(_hook_mouse)
        except Exception:
            pass
    if _hook_kb:
        try:
            user32.UnhookWindowsHookEx(_hook_kb)
        except Exception:
            pass
    _hook_mouse = None
    _hook_kb = None
    _proc_mouse = None
    _proc_kb = None
    _menu = None
