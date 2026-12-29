# -*- coding: utf-8 -*-
r"""全局热键：低级键盘钩子 WH_KEYBOARD_LL 拦截目标键（默认右 Alt）。

把配置热键的「按下/松开」全部吞掉（钩子返回 1，不传给任何程序），
于是短按/长按/双击都只给本软件用；其他键（含左 Alt）一律放行，
根治很多软件对右 Alt 有反应（弹菜单/焦点撤离）的问题。

托盘菜单可临时暂停响应：暂停期间目标键完全不拦截、不产生手势，
键交还给当前前台程序正常使用；恢复后重新生效。

Copilot 键不是单个按键，硬件实际发送 LWin → LShift → F23。本模块把
这三连击整体拦截并还原成 F23 手势，既不触发系统 Copilot/开始菜单，
也不会影响用户正常按 Win / Shift。

★钩子必须装在「有消息循环的线程」：start() 在 Qt 主线程调用，直接
用主线程现成的 Qt 事件循环回调低级钩子，不再自建不可靠的消息线程。
手势状态机在独立 worker 线程，钩子回调只做极快的入队。
"""
import ctypes
import queue
import threading
from ctypes import wintypes

import logger
import i18n

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

# ---- 64 位函数原型（不设的话句柄会被截断成 32 位，钩子装不上）----
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.SetWindowsHookExW.argtypes = [
    ctypes.c_int, ctypes.c_void_p, wintypes.HINSTANCE, wintypes.DWORD]
user32.CallNextHookEx.restype = ctypes.c_long
user32.CallNextHookEx.argtypes = [
    wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL
user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]

VK_CODES = {
    "RALT": 0xA5, "LALT": 0xA4, "RCTRL": 0xA3, "LCTRL": 0xA2,
    "RSHIFT": 0xA1, "LSHIFT": 0xA0, "RWIN": 0x5C,
    "COPILOT": 0x86,
    "CAPSLOCK": 0x14, "SCROLLLOCK": 0x91, "PAUSE": 0x13,
}

KEY_LABELS = {
    "RALT": "右 Alt", "LALT": "左 Alt", "RCTRL": "右 Ctrl",
    "LCTRL": "左 Ctrl", "RSHIFT": "右 Shift", "LSHIFT": "左 Shift",
    "RWIN": "右 Win", "COPILOT": "Copilot",
    "CAPSLOCK": "Caps Lock", "SCROLLLOCK": "Scroll Lock", "PAUSE": "Pause",
}


def label_of(key):
    label = KEY_LABELS.get(key, key)
    # 只翻译“右 Alt / 左 Ctrl”这类中文标签；Copilot、Caps Lock 等保持原样
    if key in KEY_LABELS and any("\u4e00" <= ch <= "\u9fff" for ch in label):
        return i18n.t(label)
    return label


WH_KEYBOARD_LL = 13
HC_ACTION = 0
_WM_DOWN = (0x0100, 0x0104)   # WM_KEYDOWN / WM_SYSKEYDOWN
_WM_UP = (0x0101, 0x0105)     # WM_KEYUP / WM_SYSKEYUP
LLKHF_INJECTED = 0x10
# 本程序自己注入的按键带这个标记，钩子只忽略这些；其它软件注入的按键照常处理
_INJECT_TAG = 0x41544C50

# ---- Copilot 键：硬件实际发送 LWin → LShift → F23 三连击 ----
VK_LWIN = 0x5B
VK_LSHIFT = 0xA0
VK_F23 = 0x86
INPUT_KEYBOARD = 1
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
_COPILOT_TIMEOUT = 0.10      # LWin 之后等 F23 的窗口（秒）

ULONG_PTR = ctypes.c_size_t


class KEYBDINPUT(ctypes.Structure):
    _fields_ = (
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    )


class MOUSEINPUT(ctypes.Structure):
    _fields_ = (
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    )


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = (
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    )


class _INPUTUNION(ctypes.Union):
    _fields_ = (("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT))


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = (("type", wintypes.DWORD), ("u", _INPUTUNION))


user32.SendInput.argtypes = [
    wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
user32.MapVirtualKeyW.restype = wintypes.UINT

_EXTENDED_VKS = {
    0x5B, 0x5C, 0x5D, 0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28,
    0x2D, 0x2E, 0x2F, 0x90, 0xA1, 0xA3, 0xA5,
}


def _inject_key(vk, up=False):
    """把被暂时吞掉的键补发给系统（带 INJECTED 标记，钩子会忽略）。"""
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.ki.wVk = vk
    inp.ki.wScan = user32.MapVirtualKeyW(vk, 0)
    flags = 0
    if vk in _EXTENDED_VKS:
        flags |= KEYEVENTF_EXTENDEDKEY
    if up:
        flags |= KEYEVENTF_KEYUP
    inp.ki.dwFlags = flags
    inp.ki.dwExtraInfo = _INJECT_TAG
    user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = (
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    )


HOOKPROC = ctypes.WINFUNCTYPE(
    ctypes.c_long, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


class HotkeyWatcher:
    """长按 on_hold_start/on_hold_end，双击 on_double。目标键被全局拦截。"""

    def __init__(self, key, on_hold_start, on_hold_end, on_double=None,
                 hold_ms=250, double_gap_ms=400, interval=0.02):
        self.vk = VK_CODES.get(key, VK_CODES["RALT"])
        self.on_hold_start = on_hold_start
        self.on_hold_end = on_hold_end
        self.on_double = on_double
        self.hold_s = max(0.05, hold_ms / 1000.0)
        self.gap_s = max(0.1, double_gap_ms / 1000.0)
        self.interval = interval

        self._hook = None
        self._worker = None
        self._events = queue.Queue()
        self._cb_ref = None          # 必须持有回调，防止被 GC
        self._phys_down = False
        self._lock = threading.Lock()
        self._running = False
        self._paused = False

        # Copilot 键 = LWin + LShift + F23，需要把三连击整体拦截
        self._is_copilot = (key == "COPILOT")
        self._cop_lock = threading.Lock()
        self._cop_state = 0          # 0 idle / 1 LWin / 2 +LShift / 3 F23 按下 / 4 释放 shift / 5 释放 win
        self._cop_f23_down = False   # 热键状态机已收到 F23 down，等待 up
        self._cop_timer = None
        self._cop_gen = 0

    # ---- 配置变更 ----

    @property
    def paused(self):
        with self._lock:
            return self._paused

    def set_paused(self, paused):
        """临时暂停/恢复热键响应：暂停时不吞键，目标键交还其他程序。"""
        paused = bool(paused)
        with self._lock:
            if self._paused == paused:
                return
            self._paused = paused
            self._phys_down = False
        if paused:
            # 唤醒可能正卡在「长按等待/录音等待」的状态机，丢弃当前手势
            self._events.put(("pause", 0))
            self._cop_reset()

    def set_key(self, key):
        vk = VK_CODES.get(key)
        if vk is not None:
            with self._lock:
                self.vk = vk
                self._is_copilot = (key == "COPILOT")
            self._phys_down = False
            self._cop_reset()

    def set_timing(self, hold_ms=None, double_gap_ms=None):
        if hold_ms:
            self.hold_s = max(0.05, hold_ms / 1000.0)
        if double_gap_ms:
            self.gap_s = max(0.1, double_gap_ms / 1000.0)

    # ---- 生命周期：在调用线程（Qt 主线程）装钩子，复用其消息循环 ----
    def start(self):
        if self._running:
            return
        self._worker = threading.Thread(target=self._state_machine, daemon=True)
        self._worker.start()

        self._cb_ref = HOOKPROC(self._callback)
        self._hook = user32.SetWindowsHookExW(
            WH_KEYBOARD_LL, self._cb_ref,
            kernel32.GetModuleHandleW(None), 0)
        if not self._hook:
            self._running = False
            logger.error(f"hotkey.hook_failed err={ctypes.get_last_error()}")
            return
        self._running = True
        logger.info(f"hotkey.hook_installed key={self.vk} swallowed=true")

    def stop(self):
        self._cop_reset()
        self._events.put(("stop", 0))
        if self._hook:
            try:
                user32.UnhookWindowsHookEx(self._hook)
            except Exception:
                pass
            self._hook = None
        self._running = False

    # ---- Copilot 三连击（LWin → LShift → F23）----

    def _cop_cancel_timer_locked(self):
        if self._cop_timer is not None:
            self._cop_timer.cancel()
            self._cop_timer = None

    def _cop_arm_timer_locked(self):
        self._cop_gen += 1
        gen = self._cop_gen
        self._cop_cancel_timer_locked()
        t = threading.Timer(_COPILOT_TIMEOUT, self._cop_timeout, args=(gen,))
        t.daemon = True
        self._cop_timer = t
        t.start()

    def _cop_timeout(self, gen):
        """LWin 后 100ms 内没等到 F23：判定为普通 Win/Shift，补发按键。"""
        inject = []
        with self._cop_lock:
            if gen != self._cop_gen or self._cop_state not in (1, 2):
                return
            st = self._cop_state
            self._cop_state = 0
            self._cop_gen += 1
            self._cop_timer = None
        inject.append(VK_LWIN)
        if st >= 2:
            inject.append(VK_LSHIFT)
        for vk in inject:
            _inject_key(vk)

    def _cop_reset(self):
        """暂停/换键/退出时清理未完成的 Copilot 序列，避免 Win/Shift 卡住。"""
        inject = []
        events = []
        with self._cop_lock:
            st = self._cop_state
            if st in (1, 2):
                inject.append(VK_LWIN)
                if st >= 2:
                    inject.append(VK_LSHIFT)
            if self._cop_f23_down:
                self._cop_f23_down = False
                events.append(("up", VK_F23))
            self._cop_state = 0
            self._cop_gen += 1
            self._cop_cancel_timer_locked()
        for vk in inject:
            _inject_key(vk)
        for ev in events:
            self._events.put(ev)

    def _handle_copilot(self, kb, wParam):
        """返回 True 表示吞掉该键。只有完整 LWin+Shift+F23 才吞三连击。"""
        vk = kb.vkCode
        down = wParam in _WM_DOWN
        swallow = False
        inject = []
        inject_up = []
        events = []

        with self._cop_lock:
            st = self._cop_state

            if down:
                if vk == VK_F23:
                    if st == 2:
                        self._cop_state = 3
                        self._cop_f23_down = True
                        self._cop_gen += 1
                        self._cop_cancel_timer_locked()
                        events.append(("down", VK_F23))
                        swallow = True
                    elif self._cop_f23_down:
                        swallow = True              # F23 自动重复
                    elif st in (1, 2):
                        inject.append(VK_LWIN)
                        if st >= 2:
                            inject.append(VK_LSHIFT)
                        self._cop_state = 0
                        self._cop_gen += 1
                        self._cop_cancel_timer_locked()
                elif st == 0 and vk == VK_LWIN:
                    self._cop_state = 1
                    self._cop_arm_timer_locked()
                    swallow = True
                elif st == 1 and vk == VK_LWIN:
                    swallow = True                  # Win 自动重复
                elif st == 1 and vk == VK_LSHIFT:
                    self._cop_state = 2
                    swallow = True
                elif st == 2 and vk == VK_LSHIFT:
                    swallow = True                  # Shift 自动重复
                elif st in (1, 2):
                    # 半截序列后按了别的键：先补发 Win/Shift，再补发当前键，
                    # 保证 Win+Shift+X 这类组合的按键顺序正确
                    inject.append(VK_LWIN)
                    if st >= 2:
                        inject.append(VK_LSHIFT)
                    inject.append(vk)
                    swallow = True
                    self._cop_state = 0
                    self._cop_gen += 1
                    self._cop_cancel_timer_locked()
                elif st in (3, 4, 5):
                    # 按住 Copilot 时按了别的键：结束释放序列，按键放行
                    self._cop_state = 0
            else:
                if vk == VK_F23 and self._cop_f23_down:
                    self._cop_f23_down = False
                    self._cop_state = 4 if st == 3 else 0
                    events.append(("up", VK_F23))
                    swallow = True
                elif st == 4 and vk == VK_LSHIFT:
                    self._cop_state = 5
                    swallow = True
                elif st == 5 and vk == VK_LWIN:
                    self._cop_state = 0
                    swallow = True
                elif st in (1, 2):
                    # 半截序列时就松开了 Win/Shift：补一个完整按下+松开，
                    # 避免 OS 只收到 up 而把 Win/Shift 卡在按下状态
                    inject.append(VK_LWIN)
                    if st >= 2:
                        inject.append(VK_LSHIFT)
                    if vk in (VK_LWIN, VK_LSHIFT):
                        inject_up.append(vk)
                        swallow = True
                    self._cop_state = 0
                    self._cop_gen += 1
                    self._cop_cancel_timer_locked()
                elif st in (3, 4, 5):
                    self._cop_state = 0

        for vk2 in inject:
            _inject_key(vk2)
        for vk2 in inject_up:
            _inject_key(vk2, up=True)
        for ev in events:
            self._events.put(ev)
        return swallow

    # ---- 钩子回调（Qt 主线程，必须极快返回）----
    def _callback(self, nCode, wParam, lParam):
        if nCode == HC_ACTION:
            kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            if int(kb.dwExtraInfo or 0) != _INJECT_TAG:
                with self._lock:
                    vk = self.vk
                    paused = self._paused
                    copilot = self._is_copilot
                # 暂停期间完全放行：目标键恢复给其他程序正常使用
                if copilot and not paused:
                    if self._handle_copilot(kb, wParam):
                        return 1
                    return user32.CallNextHookEx(
                        self._hook, nCode, wParam, lParam)
                if kb.vkCode == vk and not paused:
                    if wParam in _WM_DOWN:
                        if not self._phys_down:
                            self._phys_down = True
                            self._events.put(("down", vk))
                    elif wParam in _WM_UP:
                        self._phys_down = False
                        self._events.put(("up", vk))
                    return 1          # 吞掉：不传给任何程序
        return user32.CallNextHookEx(self._hook, nCode, wParam, lParam)

    # ---- 手势状态机（独立 worker 线程）----
    def _state_machine(self):
        while True:
            kind, _vk = self._events.get()
            if kind == "stop":
                return
            if kind != "down" or self.paused:
                continue
            # 等 hold_s：期间松开=短按，超时仍按着=长按
            try:
                k2, _ = self._events.get(timeout=self.hold_s)
            except queue.Empty:
                if self.paused:
                    continue
                self._fire(self.on_hold_start)
                while True:
                    k3, _ = self._events.get()
                    if k3 == "stop":
                        return
                    if k3 in ("up", "pause"):
                        break
                # 暂停时也收尾，避免主程序停在录音态（on_release 可安全重入）
                self._fire(self.on_hold_end)
                continue
            if k2 == "stop":
                return
            if k2 == "pause":
                continue
            if k2 == "up":
                # 短按：再等 gap_s 看有没有第二次按下
                try:
                    k4, _ = self._events.get(timeout=self.gap_s)
                except queue.Empty:
                    continue           # 单独短按，忽略
                if k4 == "stop":
                    return
                if k4 == "pause":
                    continue
                if k4 == "down":
                    if self.paused:
                        continue
                    self._fire(self.on_double)
                    while True:
                        k5, _ = self._events.get()
                        if k5 in ("stop", "up", "pause"):
                            break
                    continue

    def _fire(self, cb):
        if not cb:
            return
        try:
            cb()
        except Exception:
            pass


def label_of_next(vk):
    for name, code in VK_CODES.items():
        if code == vk:
            return KEY_LABELS[name]
    return f"VK 0x{vk:X}"
