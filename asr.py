# -*- coding: utf-8 -*-
"""语音识别：只填「地址 + 密钥 + 模型」，协议由软件自动认（默认 provider=auto）。

auto 模式的判定与兜底（_auto_candidates / _run_auto）：

  1) 先按 base_url / 模型名猜最可能的协议：含 dashscope / aliyuncs / .maas.
     或模型名以 qwen-audio、qwen3-asr、qwen-asr 开头 → 先试 dashscope 原生接口；
     否则先试 openai 兼容转录接口。
  2) 依次尝试三种协议，直到某一种成功：
       dashscope    阿里云百炼原生（Qwen-Audio 系；官方明确不支持 OpenAI 兼容）
       openai       OpenAI 兼容「音频转录」POST /audio/transcriptions（multipart）
       openai_chat  OpenAI 兼容「音频对话」POST /chat/completions + input_audio
  3) 只在「协议/接口对不上」的报错（404 / 405 / 415，或 400 且提示不支持/找不到）
     时才换下一种；401 / 403 / 429 等真错误立即抛出，不做无谓重试。
  4) 静音（ASR_RESPONSE_HAVE_NO_WORDS）不算失败，直接回「我没有听清楚，请再说一遍。」

三种协议共用同一套音频预处理（wav → opus/mp3 压缩）、错误封装与文本归一解析。
config 的 asr.provider 一般不用动；手填 dashscope / openai / openai_chat 可强制指定。

──────── dashscope 实测结论（2026-09-24，工作空间专属域名 {ws}.cn-beijing.maas.aliyuncs.com/api/v1）：

1. 请求体（旧结构 content[0]={"audio": "data:..."} 已不被支持，会返回
   400 UNSUPPORTED_FORMAT: format is empty）：
       input.messages[0].content[0] = {"type": "input_audio",
                                       "input_audio": {"data": "data:audio/opus;base64,..."}}
       parameters 必填：{"format": "opus"|"wav", "sample_rate": "16000",
                        "asr_options": {"enable_itn": bool, "language": str}}
   ★缺 format 直接 400；asr_options 可选。

2. 返回结构与旧模型完全不同：文本在 output.text（output.output.sentence.text 同值），
   不是 output.choices[0].message.content[*].text。

3. usage 实测公式：input_tokens ≈ 57 + 12.5 × 音频总秒数（2 / 30 / 60 / 180 秒
   四个样本完全吻合）；单价（华北2 北京原价）输入 0.8 元/百万 Token、
   输出 2.7 元/百万 Token。10 秒录音 ≈ 0.0002 元。

4. ★上传前把 wav 转 ogg/opus（24kbps，体积约 1/15）：本机实测上行只有
   27~45 KB/s，wav 直传 3 分钟要等 2 分半，转 opus 后只要约 10 秒，
   且同一段录音 wav 与 opus 的识别文本完全一致。

5. 静音/没说话时服务端返回 400 + code=ASR_RESPONSE_HAVE_NO_WORDS：对用户
   只显示「我没有听清楚，请再说一遍。」，原始错误码只写日志（2026-09-26
   用户反馈“没听到声音就报错”；文案由用户亲自定稿）。
"""
import base64
import json
import re
import subprocess
from pathlib import Path

import requests

import logger
import i18n
import paths

DASHSCOPE_ENDPOINT = "/services/aigc/multimodal-generation/generation"
OPENAI_TRANSCRIPTIONS = "/audio/transcriptions"
OPENAI_CHAT = "/chat/completions"

DEFAULT_MODEL = "qwen-audio-3.1-asr-flash"
# 旧 qwen3-asr-flash 的请求/返回结构与此不同，已弃用（仅用于给友好提示）
LEGACY_MODEL = "qwen3-asr-flash"

# auto = 自动识别协议（默认）；其余三个是「强制指定」时用的具体协议
PROVIDERS = ("auto", "dashscope", "openai", "openai_chat")
DEFAULT_PROVIDER = "auto"
# 手填别名 → 规范名（容错，避免一个拼写错误让识别整个不可用）
_PROVIDER_ALIASES = {
    "": "auto", "detect": "auto", "automatic": "auto",
    "openai-compatible": "openai", "openai_compatible": "openai",
    "compatible": "openai", "whisper": "openai", "asr": "openai",
    "chat": "openai_chat", "openai-chat": "openai_chat",
    "openai_chat_audio": "openai_chat",
}
# kind -> (上传文件名, MIME, input_audio.format 名)
_AUDIO_META = {
    "opus": ("audio.ogg", "audio/ogg", "ogg"),
    "mp3":  ("audio.mp3", "audio/mpeg", "mp3"),
    "wav":  ("audio.wav", "audio/wav", "wav"),
}
# 「协议对不上」类错误的文案特征（只有 404/405/415 或 400+这些词才算，可换协议再试）
_MISMATCH_RE = re.compile(
    r"unsupported|not[\s_-]*support|does[\s_-]*not[\s_-]*exist|not[\s_-]*found|"
    r"no[\s_-]*such|invalid[\s_-]*(url|endpoint|path|format|model)|"
    r"unknown[\s_-]*(model|endpoint)|不支持|不存在|找不到|无效",
    re.IGNORECASE)

CREATE_NO_WINDOW = 0x08000000
ASR_TIMEOUT = 60
OPUS_BITRATE = "24k"
MP3_BITRATE = "48k"
# 计费单价（华北2 北京原价，元/百万 Token），只用于日志里估算花销
PRICE_IN = 0.8e-6
PRICE_OUT = 2.7e-6


class AsrError(Exception):
    pass


class _ProtocolMismatch(AsrError):
    """当前协议与对方接口对不上（可以换下一种协议再试）。内部用，不外抛。"""


# 「音频里没有人声」（静音录音）的判定：实测错误码 ASR_RESPONSE_HAVE_NO_WORDS，
# 但不写死单码，兼容 NO_VALID_WORDS / "no valid words detected" / "no speech" 等变体。
_NO_WORDS_RE = re.compile(
    r"no[\s_]*(valid[\s_]*)?words?|no[\s_]*speech|没有识别到|未识别到",
    re.IGNORECASE)


def _is_no_speech(code, message):
    """错误码/文案是否表示「没听到人声」（静音），而不是真正的接口故障。"""
    return bool(_NO_WORDS_RE.search(f"{code or ''} {message or ''}"))


# ---------- 音频预处理 ----------

def _transcode(src, cfg, codec, ext, bitrate, extra=()):
    """ffmpeg 转码成单声道、同采样率的文件。返回 (输出路径, 错误信息)。"""
    ffmpeg = paths.resolve_ffmpeg(cfg)
    if not ffmpeg:
        return None, i18n.t("找不到 ffmpeg.exe，无法压缩音频")
    out = Path(src).with_suffix(ext)
    sr = str(cfg["record"]["sample_rate"])
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
           "-i", str(src), "-ac", "1", "-ar", sr, "-acodec", codec]
    if bitrate:
        cmd += ["-b:a", bitrate]
    cmd += list(extra)
    cmd.append(str(out))
    try:
        proc = subprocess.run(cmd, capture_output=True,
                              creationflags=CREATE_NO_WINDOW, timeout=60)
    except Exception as e:
        return None, i18n.t("转码失败：{e}", e=e)
    if proc.returncode != 0:
        err = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
        return None, i18n.t("转码失败：{e}", e=err[:120])
    if not out.exists() or out.stat().st_size < 200:
        return None, i18n.t("转码失败（输出为空）")
    return out, ""


def _to_opus(src, cfg):
    """wav → 同名 .ogg（opus 24kbps 单声道）。返回 (路径, 错误信息)。"""
    return _transcode(src, cfg, "libopus", ".ogg", OPUS_BITRATE, ("-vbr", "on"))


def _to_mp3(src, cfg):
    """wav → 同名 .mp3（48kbps 单声道）。返回 (路径, 错误信息)。"""
    return _transcode(src, cfg, "libmp3lame", ".mp3", MP3_BITRATE)


def _prepare_audio(src, cfg, want):
    """按 want（opus/mp3/wav）准备上传文件。

    返回 (路径, kind, 临时文件或 None)。转码失败自动回退直传原始 wav，
    保证「没装 ffmpeg」时至少还能用 wav 识别。
    """
    if want == "wav":
        return src, "wav", None
    tmp, err = (_to_opus(src, cfg) if want == "opus" else _to_mp3(src, cfg))
    if tmp is None:
        logger.warn("asr.transcode_failed fallback=wav")
        return src, "wav", None
    return tmp, want, tmp


# ---------- 返回解析 ----------

def _extract_text(payload):
    """取识别文本（归一）。

    兼容三种返回：dashscope 的 output.text / OpenAI 转录的顶层 text /
    OpenAI 音频对话的 choices[0].message.content（字符串或分段数组）；
    旧 qwen3 结构仅作防御性保留。
    """
    if not isinstance(payload, dict):
        return ""
    out = payload.get("output")
    out = out if isinstance(out, dict) else {}
    inner = out.get("output") if isinstance(out.get("output"), dict) else {}
    cands = [
        out.get("text"),
        payload.get("text"),
        (inner.get("sentence") or {}).get("text"),
        inner.get("text"),
        (out.get("sentence") or {}).get("text"),
    ]
    for c in cands:
        if c and str(c).strip():
            return str(c).strip()
    # OpenAI 兼容音频对话：choices[0].message.content
    try:
        content = payload["choices"][0]["message"].get("content")
        if isinstance(content, str) and content.strip():
            return content.strip()
        if isinstance(content, list):
            txt = "".join(p.get("text", "") for p in content
                          if isinstance(p, dict))
            if txt.strip():
                return txt.strip()
    except Exception:
        pass
    # 旧 dashscope 结构（防御性保留，正常走不到）
    try:
        msg = out["choices"][0]["message"]
        txt = "".join(p.get("text", "") for p in (msg.get("content") or [])
                      if isinstance(p, dict))
        if txt.strip():
            return txt.strip()
    except Exception:
        pass
    return ""


def _build_meta(payload, model, fmt, headers=None):
    """元信息（写日志用）。OpenAI 转录无 token 用量时不写 cost_yuan。"""
    payload = payload if isinstance(payload, dict) else {}
    usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else {}
    out = payload.get("output") if isinstance(payload.get("output"), dict) else {}
    meta = {
        "model": model,
        "format": fmt,
        "seconds": usage.get("duration"),      # 服务端报的时长，仅参考
        "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"),
        "request_id": (payload.get("request_id") or out.get("request_id")
                       or (headers or {}).get("x-request-id")),
    }
    try:
        if usage.get("input_tokens") is not None or usage.get("output_tokens") is not None:
            it = int(usage.get("input_tokens") or 0)
            ot = int(usage.get("output_tokens") or 0)
            meta["cost_yuan"] = round(it * PRICE_IN + ot * PRICE_OUT, 6)
    except (TypeError, ValueError):
        pass
    return meta


# ---------- 请求 / 解析公共件 ----------

def _normalize_provider(value):
    """把配置里的 provider 规范成 auto/dashscope/openai/openai_chat。

    空值/未知值一律取 auto（自动识别）；写了别名（whisper/compatible/chat…）
    也认——绝不因为一个拼写错误让识别整个不可用。
    """
    p = str(value or "").strip().lower()
    if p in PROVIDERS:
        return p
    if p in _PROVIDER_ALIASES:
        return _PROVIDER_ALIASES[p]
    if p:
        logger.warn(f"asr.provider_unknown value={value!r} "
                    f"fallback={DEFAULT_PROVIDER} "
                    f"supported={'/'.join(PROVIDERS)}")
    return DEFAULT_PROVIDER


def _post(url, headers, timeout, **kw):
    """发 POST；网络异常统一包成 AsrError。"""
    try:
        return requests.post(url, headers=headers, timeout=timeout, **kw)
    except requests.RequestException as e:
        raise i18n.mkerr(AsrError, "网络错误：{e}", e=e) from e


def _asr_timeout(a):
    """等待识别的上限（上传 + 服务端处理）；读 asr.timeout，缺省 60 秒。"""
    try:
        v = float((a or {}).get("timeout") or ASR_TIMEOUT)
    except (TypeError, ValueError):
        v = ASR_TIMEOUT
    return max(10.0, v)


def _parse_error(r):
    """从错误响应取 (code, message)，兼容 openai 与 dashscope 两种信封。"""
    try:
        j = r.json()
    except Exception:
        return "", (r.text or "")[:200]
    if not isinstance(j, dict):
        return "", (r.text or "")[:200]
    code = msg = ""
    err = j.get("error")
    if isinstance(err, dict):
        code = str(err.get("code") or err.get("type") or "")
        msg = str(err.get("message") or "")
    if not msg:
        code = code or str(j.get("code") or "")
        msg = msg or str(j.get("message") or "")
    return code, msg


def _raise_http(r):
    """非 200：静音给人话；协议对不上抛 _ProtocolMismatch（供 auto 换下一种）。

    401/403/429 等真错误照常抛 AsrError，不会被 auto 当成「换个协议试试」。
    """
    code, msg = _parse_error(r)
    detail = f"HTTP {r.status_code} {msg or code}"
    if _is_no_speech(code, msg):
        # code 常是 CLIENT_ERROR，真实原因在 message（如 ASR_RESPONSE_HAVE_NO_WORDS）
        logger.info(f"asr.no_speech status={r.status_code} "
                    f"code={code} message={msg}")
        raise i18n.mkerr(AsrError, "我没有听清楚，请再说一遍。")
    if r.status_code in (404, 405, 415) or (
            r.status_code == 400 and _MISMATCH_RE.search(f"{msg} {code}")):
        raise _ProtocolMismatch(detail)
    raise i18n.mkerr(AsrError, "HTTP {status}：{msg}",
                     status=r.status_code, msg=msg or code)


def _finish(r, model, fmt, empty_is_silence=False):
    """200 响应 → (文本, 元信息)。文本为空时按 provider 语义给提示。"""
    try:
        payload = r.json()
    except ValueError as e:
        raise i18n.mkerr(AsrError, "返回格式异常：{text}",
                         text=(r.text or "")[:200]) from e
    meta = _build_meta(payload, model, fmt, r.headers)
    text = _extract_text(payload)
    if not text:
        raw = json.dumps(payload, ensure_ascii=False)[:200]
        if empty_is_silence:
            logger.info(f"asr.empty_text treated_as_silence payload={raw!r}")
            raise i18n.mkerr(AsrError, "我没有听清楚，请再说一遍。")
        raise i18n.mkerr(AsrError, "没有识别出内容：{text}", text=raw)
    return text, meta


def _cleanup(tmp):
    """删掉本次转码的临时文件，别在 temp 里堆积。"""
    if tmp is not None:
        try:
            tmp.unlink()
        except Exception:
            pass


# ---------- 各协议：构造并发送请求 ----------

def _request_dashscope(a, model, path, kind, sr, lang, itn):
    """阿里云百炼原生 multimodal-generation（只吃 opus/wav）。"""
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    mime = "audio/opus" if kind == "opus" else "audio/wav"
    asr_options = {"enable_itn": itn}
    if lang:
        asr_options["language"] = lang
    body = {
        "model": model,
        "input": {"messages": [{"role": "user", "content": [
            {"type": "input_audio",
             "input_audio": {"data": f"data:{mime};base64," + b64}}]}]},
        "parameters": {
            "format": kind if kind in ("opus", "wav") else "wav",
            "sample_rate": sr,
            "asr_options": asr_options,
        },
    }
    url = a["base_url"].rstrip("/") + DASHSCOPE_ENDPOINT
    return _post(url, {
        "Authorization": "Bearer " + a["api_key"],
        "Content-Type": "application/json",
        "X-DashScope-SSE": "disable",
    }, _asr_timeout(a), json=body)


def _request_openai(a, model, path, kind, lang):
    """OpenAI 兼容转录：multipart 上传，返回 {"text": ...}。"""
    fname, mime, _fmt = _AUDIO_META[kind]
    data = {"model": model, "response_format": "json"}
    if lang:
        data["language"] = lang
    files = {"file": (fname, path.read_bytes(), mime)}
    url = a["base_url"].rstrip("/") + OPENAI_TRANSCRIPTIONS
    return _post(url, {"Authorization": "Bearer " + a["api_key"]},
                 _asr_timeout(a), data=data, files=files)


def _request_openai_chat(a, model, path, kind, lang):
    """OpenAI 兼容音频对话：JSON + input_audio 内容块。"""
    _fname, _mime, fmt_name = _AUDIO_META[kind]
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    body = {
        "model": model,
        "messages": [{"role": "user", "content": [
            {"type": "input_audio",
             "input_audio": {"data": b64, "format": fmt_name}}]}],
    }
    url = a["base_url"].rstrip("/") + OPENAI_CHAT
    return _post(url, {"Authorization": "Bearer " + a["api_key"],
                       "Content-Type": "application/json"},
                 _asr_timeout(a), json=body)


# ---------- 各协议：完整流程 ----------

def _run_dashscope(a, model, src, cfg, lang, itn):
    if model == LEGACY_MODEL:
        raise i18n.mkerr(
            AsrError,
            "模型「{model}」的接口结构已弃用：请到 设置 → API 把「模型」改成 {new}，"
            "或把「接口类型」换成 openai 兼容",
            model=LEGACY_MODEL, new=DEFAULT_MODEL)
    want = str(a.get("upload_format") or "opus").strip().lower()
    if want not in ("opus", "wav"):
        want = "wav"
    path, kind, tmp = _prepare_audio(src, cfg, want)
    try:
        r = _request_dashscope(a, model, path, kind,
                               str(cfg["record"]["sample_rate"]), lang, itn)
        if r.status_code != 200:
            _raise_http(r)
        return _finish(r, model, kind)
    finally:
        _cleanup(tmp)


def _run_openai(a, model, src, cfg, lang):
    want = str(a.get("upload_format") or "opus").strip().lower()
    if want not in ("opus", "wav"):
        want = "opus"
    path, kind, tmp = _prepare_audio(src, cfg, want)
    try:
        r = _request_openai(a, model, path, kind, lang)
        if r.status_code == 400 and kind != "wav":
            # 有些兼容服务不吃 opus/ogg，退回原始 wav 再试一次
            logger.warn("asr.format_rejected retry=wav")
            r = _request_openai(a, model, src, "wav", lang)
            kind = "wav"
        if r.status_code != 200:
            _raise_http(r)
        return _finish(r, model, kind, empty_is_silence=True)
    finally:
        _cleanup(tmp)


def _run_openai_chat(a, model, src, cfg, lang):
    # input_audio.format 枚举一般只认 wav/mp3，mp3 体积小优先用它；
    # 转码失败（没装 ffmpeg）会自动回退直传 wav。
    want = ("wav" if str(a.get("upload_format") or "").strip().lower() == "wav"
            else "mp3")
    path, kind, tmp = _prepare_audio(src, cfg, want)
    try:
        r = _request_openai_chat(a, model, path, kind, lang)
        if r.status_code != 200:
            _raise_http(r)
        return _finish(r, model, kind, empty_is_silence=True)
    finally:
        _cleanup(tmp)


# ---------- auto：先猜、再逐个兜底 ----------

def _auto_candidates(a, model):
    """给出尝试顺序：先猜最可能的，再兜底其余两种。"""
    url = str(a.get("base_url") or "").lower()
    m = (model or "").lower()
    dash_hint = ("dashscope" in url or "aliyuncs.com" in url or ".maas." in url
                 or m.startswith("qwen-audio") or m.startswith("qwen3-asr")
                 or m.startswith("qwen-asr"))
    if dash_hint:
        return ("dashscope", "openai", "openai_chat")
    return ("openai", "openai_chat", "dashscope")


def _dispatch(name, a, model, src, cfg, lang, itn):
    if name == "dashscope":
        return _run_dashscope(a, model, src, cfg, lang, itn)
    if name == "openai_chat":
        return _run_openai_chat(a, model, src, cfg, lang)
    return _run_openai(a, model, src, cfg, lang)


def _run_auto(a, model, src, cfg, lang, itn):
    """按猜测顺序逐个试：只在「协议对不上」时换下一种，其余错误直接抛。"""
    order = _auto_candidates(a, model)
    last = None
    for i, name in enumerate(order):
        try:
            result = _dispatch(name, a, model, src, cfg, lang, itn)
            if i:
                logger.info(f"asr.auto_detect first={order[0]} "
                            f"used={name} result=ok")
            return result
        except _ProtocolMismatch as e:
            last = e
            logger.warn(f"asr.protocol_mismatch tried={name} "
                        f"detail={i18n.en_of(e)}")
    raise i18n.mkerr(AsrError, "三种接口都不通：{last}",
                     last=i18n.en_of(last))


# ---------- 主入口 ----------

def transcribe(wav_path, cfg):
    """识别音频，返回 (文本, 元信息dict)。失败抛 AsrError。

    默认 provider=auto：自动挑协议并自动兜底，换厂商只需改 base_url / api_key /
    model 三项；也可手填 provider 强制指定某一种协议。
    """
    a = cfg["asr"]
    base = str(a.get("base_url") or "").strip()
    model = str(a.get("model") or "").strip()
    if not base:
        raise i18n.mkerr(AsrError, "没有配置接口地址")
    if not a.get("api_key"):
        raise i18n.mkerr(AsrError, "没有配置 API Key")
    if not model:
        raise i18n.mkerr(AsrError, "没有配置模型")
    a["base_url"] = base
    provider = _normalize_provider(a.get("provider"))
    lang = (a.get("language") or "").strip()
    itn = bool(a.get("enable_itn", True))

    src = Path(wav_path)
    if not src.exists():
        raise i18n.mkerr(AsrError, "音频文件不存在：{path}", path=src)
    if src.stat().st_size < 2048:
        raise i18n.mkerr(AsrError, "音频太小")

    if provider == "auto":
        return _run_auto(a, model, src, cfg, lang, itn)
    return _dispatch(provider, a, model, src, cfg, lang, itn)


if __name__ == "__main__":
    import sys

    cfg = paths.load_config()
    wav = sys.argv[1] if len(sys.argv) > 1 else str(paths.WAV_PATH)
    print("识别：", wav)
    txt, meta = transcribe(wav, cfg)
    print("文本：", txt)
    print("元信息：", json.dumps(meta, ensure_ascii=False))

