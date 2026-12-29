"""剪贴板：读写文字，以及把剪贴板里的图片存成临时文件。"""
import time
from pathlib import Path

import win32clipboard
import win32con

import paths


def _open(retries=8, delay=0.05):
    """剪贴板可能被别的程序占用，重试几次。"""
    last = None
    for _ in range(retries):
        try:
            win32clipboard.OpenClipboard()
            return True
        except Exception as e:
            last = e
            time.sleep(delay)
    if last:
        raise last
    return False


def set_text(text):
    _open()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, str(text))
    finally:
        win32clipboard.CloseClipboard()


def get_text():
    _open()
    try:
        if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
            return win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
        return ""
    finally:
        win32clipboard.CloseClipboard()


def paste():
    """模拟按下并释放 Ctrl+V，把当前剪贴板内容粘贴到系统前台窗口的光标处。

    用 SendInput 发全局键盘事件（不依赖本程序窗口焦点）；语音面板默认不抢
    焦点，用户正在编辑的窗口仍是前台，粘贴会落到那里。任何失败只抛异常，
    由调用方决定是否记日志，绝不影响主流程。
    """
    import ctypes
    from ctypes import wintypes

    # 独立 WinDLL：hotkey.py 给全局 user32.SendInput 设过它自己的 INPUT
    # 原型，这里若共用会被 ctypes 判定参数类型不匹配，自动粘贴直接失败。
    user32 = ctypes.WinDLL("user32", use_last_error=True)

    VK_CONTROL = 0x11
    VK_V = 0x56
    KEYEVENTF_KEYUP = 0x0002

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = (
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.POINTER(wintypes.ULONG)),
        )

    class _INPUT_UNION(ctypes.Union):
        _fields_ = (("ki", KEYBDINPUT), ("padding", ctypes.c_byte * 32))

    class INPUT(ctypes.Structure):
        _fields_ = (("type", wintypes.DWORD), ("u", _INPUT_UNION))

    INPUT_KEYBOARD = 1
    user32.SendInput.argtypes = [
        wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT

    def _key(vk, flags=0):
        inp = INPUT()
        inp.type = INPUT_KEYBOARD
        inp.u.ki.wVk = vk
        inp.u.ki.wScan = 0
        inp.u.ki.dwFlags = flags
        inp.u.ki.time = 0
        inp.u.ki.dwExtraInfo = ctypes.pointer(wintypes.ULONG(0))
        return inp

    seq = (
        _key(VK_CONTROL),
        _key(VK_V),
        _key(VK_V, KEYEVENTF_KEYUP),
        _key(VK_CONTROL, KEYEVENTF_KEYUP),
    )
    arr = (INPUT * len(seq))(*seq)
    sent = user32.SendInput(
        len(seq), ctypes.cast(arr, ctypes.POINTER(INPUT)),
        ctypes.sizeof(INPUT))
    if sent != len(seq):
        raise ctypes.WinError(ctypes.get_last_error())


def has_image():
    _open()
    try:
        return bool(win32clipboard.IsClipboardFormatAvailable(win32con.CF_DIB))
    finally:
        win32clipboard.CloseClipboard()


TEMP_PREFIX = "clip_"


def is_temp_image(path):
    """判断某个路径是不是本程序从剪贴板存下来的临时图。

    只有这类文件才允许发送后删除——用户自己硬盘上的原图绝对不能碰。
    """
    try:
        p = Path(path).resolve()
        return (p.parent == paths.TEMP_DIR.resolve()
                and p.name.startswith(TEMP_PREFIX))
    except Exception:
        return False


def cleanup_temp_images(keep=None):
    """删掉 temp 目录里的 clip_*.png。keep 里的路径会保留。"""
    keep = {str(Path(k).resolve()).lower() for k in (keep or [])}
    removed = 0
    try:
        for p in paths.TEMP_DIR.glob(f"{TEMP_PREFIX}*"):
            if str(p.resolve()).lower() in keep:
                continue
            try:
                p.unlink()
                removed += 1
            except Exception:
                pass
    except Exception:
        pass
    return removed


def save_image(dest=None):
    """把剪贴板里的图片存为 png，返回路径；没有图片返回 None。

    如果剪贴板里是"复制的图片文件"而不是图像数据，直接返回原文件路径
    （这种情况不需要另存，也不该被当成临时文件删掉）。
    """
    try:
        from PIL import ImageGrab
    except Exception:
        return None

    try:
        img = ImageGrab.grabclipboard()
    except Exception:
        return None
    if img is None:
        return None

    # 复制的是文件（资源管理器里 Ctrl+C 一张图）
    if isinstance(img, list):
        for p in img:
            if str(p).lower().endswith((".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp")):
                return str(p)
        return None

    paths.ensure_dirs()
    dest = dest or (paths.TEMP_DIR / f"{TEMP_PREFIX}{int(time.time() * 1000)}.png")
    try:
        img.convert("RGB").save(str(dest), "PNG")
    except Exception:
        try:
            img.save(str(dest), "PNG")
        except Exception:
            return None
    return str(dest)


if __name__ == "__main__":
    set_text("剪贴板测试 OK")
    print("写入后读回：", repr(get_text()))
    print("剪贴板里有图片吗：", has_image())
    p = save_image()
    print("存图结果：", p)
    if p:
        print("是临时图吗：", is_temp_image(p))
