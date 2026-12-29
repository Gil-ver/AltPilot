# -*- coding: utf-8 -*-
"""本机指令：打开软件 / 打开网址 / 搜索。

设计目标：
- 不调用大模型；只做本地匹配，匹配不到就当普通文字。
- 只读扫描开始菜单、注册表 App Paths 和 UWP 应用列表，不需要管理员权限。
- 只执行“打开”类动作，绝不拼接命令行、不执行任意脚本。

对外：
    scan_apps(force=False) -> list[dict]
    load_apps() -> list[dict]
    app_count() -> int
    handle(text, cfg) -> {"matched", "ok", "label"}
"""
import json
import os
import re
import subprocess
import threading
from pathlib import Path

import i18n
import logger
import paths

CREATE_NO_WINDOW = 0x08000000

# 网址别名（小写）
SITE_ALIASES = {
    "b站": "https://www.bilibili.com",
    "bilibili": "https://www.bilibili.com",
    "哔哩哔哩": "https://www.bilibili.com",
    "知乎": "https://www.zhihu.com",
    "淘宝": "https://www.taobao.com",
    "天猫": "https://www.tmall.com",
    "京东": "https://www.jd.com",
    "微博": "https://weibo.com",
    "百度": "https://www.baidu.com",
    "网易云": "https://music.163.com",
    "网易云音乐": "https://music.163.com",
    "github": "https://github.com",
    "油管": "https://www.youtube.com",
    "youtube": "https://www.youtube.com",
    "谷歌": "https://www.google.com",
    "必应": "https://www.bing.com",
}

# 系统自带、开始菜单里可能没有的小工具
SYSTEM_APPS = {
    "计算器": "calc.exe",
    "记事本": "notepad.exe",
    "画图": "mspaint.exe",
    "任务管理器": "taskmgr.exe",
    "控制面板": "control.exe",
    "命令提示符": "cmd.exe",
    "资源管理器": "explorer.exe",
    "文件管理器": "explorer.exe",
    "注册表": "regedit.exe",
    "服务": "services.msc",
    "设备管理器": "devmgmt.msc",
    "磁盘管理": "diskmgmt.msc",
    "截图": "snippingtool.exe",
    "浏览器": "msedge.exe",
    "终端": "cmd.exe",
}

# 口语别名 -> 应用名里可能出现的词（按顺序找）
APP_HINTS = {
    "浏览器": ("edge", "chrome", "firefox", "browser", "浏览器"),
    "terminal": ("terminal", "powershell", "命令提示符", "cmd"),
    "终端": ("terminal", "powershell", "命令提示符", "cmd"),
    "音乐": ("网易云", "music", "qq音乐"),
    "视频": ("播放器", "vlc", "potplayer", "video"),
    "邮件": ("mail", "邮箱", "outlook"),
}

_URL_RE = re.compile(r"https?://[^\s，。；、）)】]+", re.IGNORECASE)
_DOMAIN_RE = re.compile(r"^(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/\S*)?$", re.IGNORECASE)
_PUNCT_RE = re.compile(r"[\s,，。.!！?？、;；:：\"'“”‘’()（）\[\]【】<>《》~·…—\-]+")

_LEAD = (
    "麻烦你", "麻烦", "帮我", "帮忙", "请帮我", "请", "给我", "替我",
    "我要", "我想", "现在", "能不能", "可以", "然后",
)
_VERBS = (
    "打开一下", "打开", "启动一下", "启动", "运行一下", "运行",
    "开启", "开一下", "开个", "调出", "显示",
)
_TAIL = ("可以吗", "好吗", "行吗", "谢谢", "吧", "呗", "一下")

_SKIP_WORDS = (
    "uninstall", "卸载", "帮助", "readme", "website", "网址",
    "documentation", "manual", "update", "更新", "license", "许可",
)

_scan_lock = threading.Lock()


def norm(text):
    return _PUNCT_RE.sub("", str(text or "")).lower()


def _strip_shell(text):
    """去掉礼貌词 / 打开类动词 / 句尾语气词，返回核心词。"""
    s = str(text or "").strip()
    changed = True
    while changed:
        changed = False
        for w in _LEAD + _VERBS:
            if s.startswith(w) and len(s) > len(w):
                s = s[len(w):].strip()
                changed = True
        for w in _TAIL:
            if s.endswith(w) and len(s) > len(w):
                s = s[:-len(w)].strip()
                changed = True
    return s


# ---------------- 扫描应用 ----------------

def _start_menu_dirs():
    out = []
    for env in ("APPDATA", "ProgramData"):
        root = os.environ.get(env)
        if not root:
            continue
        d = Path(root) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
        if d.is_dir():
            out.append(d)
    return out


def _scan_lnk():
    apps = []
    for root in _start_menu_dirs():
        try:
            files = list(root.rglob("*.lnk"))
        except OSError:
            continue
        for p in files:
            name = p.stem.strip()
            low = name.lower()
            if not name or any(w in low for w in _SKIP_WORDS):
                continue
            apps.append({"name": name, "kind": "lnk", "target": str(p)})
    return apps


def _scan_app_paths():
    apps = []
    try:
        import winreg
    except Exception:
        return apps
    key_path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            root = winreg.OpenKey(hive, key_path)
        except OSError:
            continue
        i = 0
        while True:
            try:
                sub = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            try:
                k = winreg.OpenKey(root, sub)
                exe, _ = winreg.QueryValueEx(k, "")
                winreg.CloseKey(k)
            except OSError:
                continue
            exe = str(exe or "").strip().strip('"')
            if not exe or not os.path.isfile(exe):
                continue
            name = sub[:-4] if sub.lower().endswith(".exe") else sub
            apps.append({"name": name, "kind": "exe", "target": exe})
    return apps


def _scan_uwp():
    """用 PowerShell 的 Get-StartApps 拿商店应用（只读，约 1 秒）。"""
    cmd = ("[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
           "Get-StartApps | ConvertTo-Json -Compress")
    try:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", cmd],
            capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=15)
        raw = (proc.stdout or b"").decode("utf-8", errors="replace").strip()
        if not raw:
            return []
        data = json.loads(raw)
    except Exception:
        return []
    if isinstance(data, dict):
        data = [data]
    apps = []
    for item in data:
        if not isinstance(item, dict):
            continue
        name = str(item.get("Name") or "").strip()
        appid = str(item.get("AppID") or "").strip()
        if name and appid:
            apps.append({"name": name, "kind": "uwp", "target": appid})
    return apps


def scan_apps(force=False):
    """扫描并写缓存；返回应用列表。多次并发调用会串行化。"""
    with _scan_lock:
        apps = []
        try:
            apps += _scan_lnk()
        except Exception as e:
            logger.warn(f"apps.scan_lnk_failed err={e!r}")
        try:
            apps += _scan_app_paths()
        except Exception as e:
            logger.warn(f"apps.scan_app_paths_failed err={e!r}")
        try:
            apps += _scan_uwp()
        except Exception as e:
            logger.warn(f"apps.scan_uwp_failed err={e!r}")

        seen = set()
        out = []
        for a in apps:
            key = (norm(a["name"]), a["kind"] == "uwp", a["target"].lower())
            if key in seen:
                continue
            seen.add(key)
            out.append(a)
        out.sort(key=lambda x: norm(x["name"]))
        try:
            paths.DATA_DIR.mkdir(parents=True, exist_ok=True)
            paths.APPS_CACHE.write_text(
                json.dumps({"updated": _now(), "apps": out},
                           ensure_ascii=False, indent=1),
                encoding="utf-8")
        except Exception as e:
            logger.warn(f"apps.cache_write_failed err={e!r}")
        logger.info(f"apps.scanned count={len(out)}")
        return out


def _now():
    import datetime
    return datetime.datetime.now().isoformat(timespec="seconds")


def load_apps(scan_if_missing=True):
    try:
        data = json.loads(paths.APPS_CACHE.read_text(encoding="utf-8"))
        apps = data.get("apps")
        if isinstance(apps, list) and apps:
            return apps
    except Exception:
        pass
    return scan_apps() if scan_if_missing else []


def app_count():
    try:
        data = json.loads(paths.APPS_CACHE.read_text(encoding="utf-8"))
        return len(data.get("apps") or [])
    except Exception:
        return 0


# ---------------- 匹配 / 执行 ----------------

def _pick_app(core, apps):
    n = norm(core)
    if not n:
        return None
    for a in apps:
        if norm(a["name"]) == n:
            return a
    if core in SYSTEM_APPS:
        return {"name": core, "kind": "exe", "target": SYSTEM_APPS[core]}
    hints = APP_HINTS.get(n)
    if hints:
        for hint in hints:
            h = norm(hint)
            for a in apps:
                if h and h in norm(a["name"]):
                    return a
    best, best_key = None, None
    for a in apps:
        an = norm(a["name"])
        if not an:
            continue
        if an.startswith(n) or n.startswith(an) or n in an:
            key = (0 if an.startswith(n) else 1, abs(len(an) - len(n)))
            if best_key is None or key < best_key:
                best, best_key = a, key
    if best:
        return best
    for name, exe in SYSTEM_APPS.items():
        if n in norm(name) or norm(name) in n:
            return {"name": name, "kind": "exe", "target": exe}
    return None


def _launch(app):
    kind = app["kind"]
    target = app["target"]
    if kind == "uwp":
        subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + target],
                         creationflags=CREATE_NO_WINDOW)
    else:
        os.startfile(target)
    return app["name"]


def _open_url(url):
    import webbrowser
    webbrowser.open(url)
    return url


def _result(matched, ok, label):
    return {"matched": bool(matched), "ok": bool(ok), "label": label}


def ensure_apps_async():
    """缓存缺失或超过 7 天时后台刷新；返回是否触发。"""
    import time
    try:
        if paths.APPS_CACHE.exists():
            age = time.time() - paths.APPS_CACHE.stat().st_mtime
            if age < 7 * 86400:
                return False
    except OSError:
        pass
    threading.Thread(target=scan_apps, daemon=True).start()
    return True


def handle(text, cfg=None):
    """尝试把一句话当作本机指令执行。

    返回 {"matched": 是否识别为指令, "ok": 是否执行成功, "label": 提示文案}。
    未识别时不产生任何副作用。
    """
    raw = str(text or "").strip()
    if not raw:
        return _result(False, False, "")

    # 1) 显式 URL
    m = _URL_RE.search(raw)
    if m:
        url = m.group(0).rstrip(".,;:!?)）】")
        try:
            _open_url(url)
            logger.info(f"cmd.open_url url={url}")
            return _result(True, True, i18n.t("已打开网址"))
        except Exception as e:
            logger.error(f"cmd.open_url_failed err={e!r}")
            return _result(True, False, i18n.t("打开网址失败"))

    core = _strip_shell(raw)

    # 2) 域名（baidu.com / github.com/x）
    if _DOMAIN_RE.match(core):
        url = core if core.lower().startswith("http") else "https://" + core
        try:
            _open_url(url)
            logger.info(f"cmd.open_domain url={url}")
            return _result(True, True, i18n.t("已打开网址"))
        except Exception as e:
            logger.error(f"cmd.open_domain_failed err={e!r}")
            return _result(True, False, i18n.t("打开网址失败"))

    # 3) 搜索
    for prefix in ("搜索一下", "搜一下", "搜索", "搜", "百度一下", "谷歌一下"):
        if core.startswith(prefix) and len(core) > len(prefix):
            kw = core[len(prefix):].strip()
            if kw:
                url = "https://www.baidu.com/s?wd=" + _quote(kw)
                try:
                    _open_url(url)
                    logger.info(f"cmd.search q={kw!r}")
                    return _result(True, True, i18n.t("已搜索 {q}", q=kw))
                except Exception as e:
                    logger.error(f"cmd.search_failed err={e!r}")
                    return _result(True, False, i18n.t("搜索失败"))

    # 4) 站点别名
    site = SITE_ALIASES.get(norm(core))
    if site:
        try:
            _open_url(site)
            logger.info(f"cmd.open_site url={site}")
            return _result(True, True, i18n.t("已打开网址"))
        except Exception as e:
            logger.error(f"cmd.open_site_failed err={e!r}")
            return _result(True, False, i18n.t("打开网址失败"))

    # 5) 应用
    app = _pick_app(core, load_apps(scan_if_missing=False))
    if app is not None:
        try:
            name = _launch(app)
            logger.info(f"cmd.launch app={name!r} kind={app['kind']}")
            return _result(True, True, i18n.t("已打开 {name}", name=name))
        except Exception as e:
            logger.error(f"cmd.launch_failed app={app['name']!r} err={e!r}")
            return _result(True, False,
                           i18n.t("打开失败：{name}", name=app["name"]))

    return _result(False, False, "")


def _quote(s):
    from urllib.parse import quote
    return quote(s, safe="")


if __name__ == "__main__":
    import sys

    cfg = paths.load_config()
    print("apps:", len(load_apps()))
    for sample in sys.argv[1:] or ["打开计算器", "搜索 今天天气", "打开 b 站"]:
        print(sample, "->", handle(sample, cfg))
