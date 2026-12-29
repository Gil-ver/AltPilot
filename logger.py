r"""日志：写数据目录 logs\YYYY-MM-DD.log（路径见 paths.LOG_DIR）。"""
import datetime
import re
import threading

import paths

_lock = threading.Lock()

_LOG_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})\.log$")


def cleanup_old(days=None):
    """删掉超过保留天数的按天日志。失败静默，绝不影响启动。

    days 从 config 的 log.retention_days 读，默认 30。
    """
    try:
        if days is None:
            days = paths.load_config().get("log", {}).get("retention_days", 30)
        days = int(days)
    except Exception:
        days = 30

    try:
        cutoff = datetime.date.today() - datetime.timedelta(days=days)
        removed = 0
        for p in paths.LOG_DIR.glob("*.log"):
            m = _LOG_RE.match(p.name)
            if not m:
                continue
            try:
                d = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                continue
            if d < cutoff:
                try:
                    p.unlink()
                    removed += 1
                except Exception:
                    pass
        return removed
    except Exception:
        return 0


def log(msg, level="INFO"):
    paths.ensure_dirs()
    now = datetime.datetime.now()
    line = f"[{now:%H:%M:%S}] {level:<5} {msg}\n"
    fp = paths.LOG_DIR / f"{now:%Y-%m-%d}.log"
    with _lock:
        try:
            with open(fp, "a", encoding="utf-8") as f:
                f.write(line)
        except Exception:
            pass


def info(msg):
    log(msg, "INFO")


def warn(msg):
    log(msg, "WARN")


def error(msg):
    log(msg, "ERROR")
