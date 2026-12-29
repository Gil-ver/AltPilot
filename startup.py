"""开机自启：在用户「启动」文件夹里放/删本程序的快捷方式。

只操作 shell:startup 下那一个 .lnk，不写注册表、不碰其他位置。
"""
import os
import sys

import i18n
import paths

LNK_NAME = "AltPilot.lnk"


def startup_dir():
    return os.path.join(
        os.environ.get("APPDATA", ""),
        r"Microsoft\Windows\Start Menu\Programs\Startup",
    )


def lnk_path():
    return os.path.join(startup_dir(), LNK_NAME)


def is_enabled():
    return os.path.isfile(lnk_path())


def enable():
    """创建开机自启快捷方式。返回 (成功, 说明)。

    冻结（exe）：直接指向 AltPilot.exe，无参数，工作目录/图标都是 exe 自身。
    开发态：指向 pythonw.exe main.py。
    """
    d = startup_dir()
    if not os.path.isdir(d):
        return False, f"startup folder not found: {d}"

    if getattr(sys, "frozen", False):
        target = os.path.abspath(sys.executable)
        arguments = ""
        workdir = os.path.dirname(target)
    else:
        target = sys.executable
        if target.lower().endswith("python.exe"):
            cand = target[:-len("python.exe")] + "pythonw.exe"
            if os.path.isfile(cand):
                target = cand
        script = str(paths.CODE_DIR / "main.py")
        if not os.path.isfile(script):
            return False, f"main.py not found: {script}"
        arguments = f'"{script}"'
        workdir = str(paths.CODE_DIR)

    try:
        from win32com.client import Dispatch
        shell = Dispatch("WScript.Shell")
        sc = shell.CreateShortCut(lnk_path())
        sc.Targetpath = target
        sc.Arguments = arguments
        sc.WorkingDirectory = workdir
        sc.WindowStyle = 7
        sc.Description = "AltPilot - " + i18n.t(
            "按住 {key} 说话", key=i18n.t("右 Alt"))
        sc.IconLocation = target
        sc.save()
    except Exception as e:
        return False, f"create shortcut failed: {e}"

    if not is_enabled():
        return False, "shortcut was not created"
    return True, "startup enabled"


def disable():
    p = lnk_path()
    if not os.path.isfile(p):
        return True, "startup was already disabled"
    try:
        os.remove(p)
    except Exception as e:
        return False, f"remove failed: {e}"
    return True, "startup disabled"


def toggle():
    return disable() if is_enabled() else enable()


if __name__ == "__main__":
    print("启动文件夹：", startup_dir())
    print("快捷方式：", lnk_path())
    print("当前状态：", "已开启" if is_enabled() else "未开启")
