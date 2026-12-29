# -*- coding: utf-8 -*-
"""路径与配置。

- 开发环境（python main.py）：项目根目录即程序根，运行期数据写项目根 data\\。
- 打包环境（PyInstaller 冻结）：exe 所在目录即程序根，运行期数据写 exe 同级 data\\；
  只读资源（图标等）从 sys._MEIPASS（onedir 即 bin\\）读取。
"""
import json
import os
import shutil
import sys
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)
CODE_DIR = Path(__file__).resolve().parent

if FROZEN:
    APP_ROOT = Path(sys.executable).resolve().parent
else:
    APP_ROOT = CODE_DIR

DATA_DIR = APP_ROOT / "data"
TEMP_DIR = DATA_DIR / "temp"
LOG_DIR = DATA_DIR / "logs"
CONFIG_PATH = DATA_DIR / "config.json"
APPS_CACHE = DATA_DIR / "apps.json"
WAV_PATH = TEMP_DIR / "record.wav"

# 只读资源根：冻结后在 PyInstaller 解包目录（onedir=bin，onefile=临时目录）
_RESOURCE_ROOT = Path(sys._MEIPASS) if FROZEN and hasattr(sys, "_MEIPASS") else CODE_DIR


def resource_path(*parts):
    """只读资源路径（图标等）：冻结后取 sys._MEIPASS，开发时取项目根。"""
    return _RESOURCE_ROOT.joinpath(*parts)


# ---------- ffmpeg ----------

_auto_ffmpeg = None
_auto_ffmpeg_done = False
_manual_ffmpeg_missing = False


def resolve_ffmpeg(cfg=None, refresh=False):
    """解析 ffmpeg.exe 路径，找不到返回 None（绝不抛异常）。

    顺序：配置 ffmpeg.path（有效就用；失效则回退内置，不中断录音）
          -> exe 同级 ffmpeg.exe（随包内置） -> PATH。
    """
    global _auto_ffmpeg, _auto_ffmpeg_done
    global _manual_ffmpeg_missing
    manual = ""
    if cfg is not None:
        manual = str((cfg.get("ffmpeg") or {}).get("path", "")).strip().strip('"')
        if manual:
            try:
                if Path(manual).is_file():
                    _manual_ffmpeg_missing = False
                    return manual
            except OSError:
                pass
            _manual_ffmpeg_missing = True
    if not refresh and _auto_ffmpeg_done:
        return _auto_ffmpeg

    candidates = [APP_ROOT / "ffmpeg.exe"]
    which = shutil.which("ffmpeg")
    if which:
        candidates.append(Path(which))

    found = None
    for c in candidates:
        try:
            if c.is_file():
                found = str(c)
                break
        except OSError:
            continue
    _auto_ffmpeg = found
    _auto_ffmpeg_done = True
    return found


def ffmpeg_source(cfg=None):
    """ffmpeg 来源：manual / bundled / path / none（设置页展示用）。"""
    manual = str((cfg or {}).get("ffmpeg", {}).get("path", "")).strip().strip('"')
    if manual:
        try:
            if Path(manual).is_file():
                return "manual"
        except OSError:
            pass
        return "manual_missing"
    exe = resolve_ffmpeg(cfg)
    if not exe:
        return "none"
    try:
        bundled = os.path.normcase(os.path.abspath(str(APP_ROOT / "ffmpeg.exe")))
        if os.path.normcase(os.path.abspath(exe)) == bundled:
            return "bundled"
    except Exception:
        pass
    return "path"


DEFAULT_CONFIG = {
    "log": {
        "retention_days": 30,
    },
    "ffmpeg": {
        # 用户手动指定的 ffmpeg.exe；空 = 自动查找（exe 同级 / PATH）
        "path": "",
    },
    "asr": {
        # 接口协议：默认「auto」= 软件自动识别 + 自动兜底（见 asr.py）。
        # 换服务只需填 base_url / api_key / model，不用管协议。
        # 一般无需修改；确有需要可手填 dashscope / openai / openai_chat 强制指定。
        "provider": "auto",
        # 首次启动为空：不预置任何厂商地址或模型，由用户在设置里填写。
        "base_url": "",
        "api_key": "",
        "model": "",
        "language": "",
        "enable_itn": True,
        # 等待识别的上限（上传 + 服务端处理）；3 分钟音频 60 秒足够
        "timeout": 60,
        # opus = 上传前压缩（体积约 1/15）；wav = 直传原文件（应急回退用）
        "upload_format": "opus",
    },
    "ocr": {
        # 首次启动为空：不预置任何厂商地址或模型，由用户在设置里填写。
        "base_url": "",
        "api_key": "",
        "model": "",
        # 可选：原样合并进请求体的 JSON 对象（如 {"enable_thinking": false}）。
        # 留空 = 只发 model + messages，不附加任何厂商私有参数。
        "request_extra": "",
        # 单次请求硬上限（识图 / 翻译共用）
        "timeout": 18,
    },
    "record": {
        "device": "",
        "max_seconds": 180,
        "min_seconds": 0.3,
        "sample_rate": 16000,
        # 语音指令总开关：关掉后所有录音都只转文字
        "command_enabled": True,
        # 录音超过这个秒数就只转文字（语音打字），不再当指令执行
        "command_max_seconds": 5,
    },
    "hotkey": {
        "key": "RALT",
        "hold_ms": 250,
        "double_gap_ms": 400,
    },
    "ui": {
        "margin_right": 24,
        "margin_bottom": 24,
        # 界面语言：auto 跟随系统显示语言；zh / ja / en 手动指定
        "language": "auto",
        "done_hold_ms": 1600,
        # 面板弹出时是否带走焦点
        "voice_takes_focus": False,
        "panel_takes_focus": False,
        # 语音面板（双击Alt打开）下，录音识别完毕后自动模拟 Ctrl+V
        "auto_paste_after_record": False,
    },
}


def ensure_dirs():
    for d in (DATA_DIR, TEMP_DIR, LOG_DIR):
        d.mkdir(parents=True, exist_ok=True)


def _merge(base, override):
    # 先深拷贝 base：嵌套 dict 也递归新建，绝不让返回值与 DEFAULT_CONFIG
    # 共享子 dict（否则调用方就地改 cfg["ui"][...] 会污染全局默认值）
    out = {}
    for k, v in (base or {}).items():
        out[k] = _merge(v, {}) if isinstance(v, dict) else v
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


# ---------- 老配置升级：只改「值还等于旧默认值」的项 ----------
_MIGRATE_REPLACE = (
    ("asr", "model", "qwen3-asr-flash", "qwen-audio-3.1-asr-flash"),
    ("asr", "timeout", 30, 120),
    ("asr", "timeout", 120, 60),
    ("record", "max_seconds", 10, 180),
    ("asr", "provider", "dashscope", "auto"),
    ("hotkey", "key", "F13", "RALT"),
    ("record", "command_max_seconds", 6, 5),
    ("ocr", "timeout", 5, 18),
    ("ocr", "timeout", 15, 18),
)
_MIGRATE_FILL = (
    ("asr", "upload_format", "opus"),
    ("record", "command_max_seconds", 5),
    ("record", "command_enabled", True),
    ("asr", "provider", "auto"),
    ("ocr", "request_extra", ""),
)


def _same_value(a, b):
    """宽松比较（10 / 10.0 / "10" 视为相同；字符串走原样比较）。"""
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return str(a) == str(b)


def _migrate(cfg, raw=None):
    """返回被升级项的说明列表；(一并就地修改 cfg)。"""
    changed = []
    for sec, key, old, new in _MIGRATE_REPLACE:
        d = cfg.get(sec)
        if isinstance(d, dict) and _same_value(d.get(key), old):
            d[key] = new
            changed.append(f"{sec}.{key}: {old} → {new}")
    for sec, key, val in _MIGRATE_FILL:
        d = cfg.setdefault(sec, {})
        if key not in d:
            d[key] = val
            changed.append(f"{sec}.{key}: set {val}")
    # 备用模型已移除，清掉遗留键（_merge 会保留 raw 里的旧键）
    o = cfg.get("ocr")
    if isinstance(o, dict):
        for k in ("fallback_model", "fallback_timeout"):
            if k in o:
                o.pop(k, None)
                changed.append(f"ocr.{k} removed")
    return changed


def load_config():
    ensure_dirs()
    raw = {}
    if CONFIG_PATH.exists():
        try:
            # utf-8-sig：兼容记事本/PowerShell 保存时带的 BOM
            raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
        except Exception as e:
            raw = {}
            try:
                import logger
                logger.warn(f"config.load_failed err={e!r}")
            except Exception:
                pass
    cfg = _merge(DEFAULT_CONFIG, raw)
    try:
        changed = _migrate(cfg, raw)
        if changed:
            save_config(cfg)
            try:
                import logger          # 延迟导入，避免模块级循环依赖
                logger.info("config.migrated fields=" + ",".join(changed))
            except Exception:
                pass
    except Exception:
        pass
    return cfg


def save_config(cfg):
    ensure_dirs()
    tmp = CONFIG_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, CONFIG_PATH)
