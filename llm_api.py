# -*- coding: utf-8 -*-
"""OpenAI Chat Completions 兼容接口的公共工具。

默认只发最小标准字段：model + messages；不附加任何厂商私有参数。
需要时由用户在配置里提供 JSON（如关闭思考），原样合并进请求体。
每个请求都有独立的硬截止时间，DNS/代理卡住也会按时失败。
"""
import json
import re
import threading

import requests

import i18n

TIMEOUT = 30
_URL_RE = re.compile(r"https?://[^\s'\"`]+", re.IGNORECASE)


class LLMError(Exception):
    def __init__(self, message, status=None, code="", request_id="", body=""):
        super().__init__(message)
        self.status = status
        self.code = code
        self.request_id = request_id
        self.body = body


def _err(key, status=None, code="", request_id="", body="", **fmt):
    if status is not None:
        fmt["status"] = status
    e = i18n.mkerr(LLMError, key, **fmt)
    if request_id:
        e.args = (str(e) + i18n.t("（request-id {rid}）", rid=request_id),)
        e.en = e.en + i18n.mkerr_en("（request-id {rid}）", rid=request_id)
    e.status = status
    e.code = code
    e.request_id = request_id
    e.body = body
    return e


def clean_base_url(value):
    """从粘贴的文档/curl 片段里取出 URL，并去掉首尾引号和斜杠。"""
    s = str(value or "").strip().strip("'\"`")
    m = _URL_RE.search(s)
    if m:
        s = m.group(0)
    return s.strip().strip("'\"`").rstrip("/")


def chat_url(base_url):
    """拼接 /chat/completions；允许填完整地址或带版本层的 base_url。"""
    u = clean_base_url(base_url)
    if not u:
        raise i18n.mkerr(LLMError, "没有配置接口地址")
    if u.endswith("/chat/completions"):
        return u
    return u + "/chat/completions"


def parse_extra(raw):
    """把配置里的 JSON 文本解析成附加请求字段；空 = 不附加。

    支持完整对象 {"enable_thinking": false}，也支持省略外层大括号的片段
    "enable_thinking": false。model / messages 由程序控制，禁止被覆盖。
    """
    if isinstance(raw, dict):
        val = raw
    else:
        s = str(raw or "").strip()
        if not s:
            return {}
        try:
            val = json.loads(s)
        except ValueError:
            try:
                val = json.loads("{" + s + "}")
            except ValueError as e:
                raise i18n.mkerr(
                    LLMError, "思考模式不是有效的 JSON：{text}",
                    text=s[:80]) from e
    if not isinstance(val, dict):
        raise i18n.mkerr(
            LLMError, "思考模式必须是 JSON 对象，例如 enable_thinking: false")
    return {k: v for k, v in val.items() if k not in ("model", "messages")}


def extract_text(payload):
    """从 OpenAI 兼容响应中取文本，兼容 content 字符串/分段数组。"""
    try:
        msg = payload["choices"][0]["message"]
    except Exception as e:
        raise i18n.mkerr(LLMError, "返回格式异常") from e
    content = msg.get("content") if isinstance(msg, dict) else None
    if isinstance(content, str):
        text = content.strip()
    elif isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict):
                t = part.get("text")
                if isinstance(t, str):
                    parts.append(t)
        text = "".join(parts).strip()
    else:
        text = ""
    if not text:
        raise i18n.mkerr(LLMError, "返回内容为空")
    return text


def _http_error(r):
    """把 HTTP 错误整理成可展示文案，保留 request-id。"""
    code = ""
    msg = ""
    try:
        j = r.json()
    except ValueError:
        j = None
    if isinstance(j, dict):
        err = j.get("error")
        if isinstance(err, dict):
            code = str(err.get("code") or err.get("type") or "")
            msg = str(err.get("message") or "")
        else:
            code = str(j.get("code") or "")
            msg = str(j.get("message") or "")
    if not msg:
        msg = (r.text or "")[:200]
    request_id = (r.headers.get("x-request-id")
                  or r.headers.get("request-id") or "")
    msg = msg[:200]
    if r.status_code == 429:
        key, fmt = "接口限流（429）：请求过于频繁或额度受限，请稍后再试", {}
    elif r.status_code in (401, 403):
        key = "API Key 无效或无权限（HTTP {status}）：{msg}"
        fmt = {"msg": msg}
    elif r.status_code == 404:
        key = "模型或接口不存在（HTTP 404）：{msg}"
        fmt = {"msg": msg}
    else:
        key = "HTTP {status}：{msg}"
        fmt = {"msg": msg}
    return _err(key, status=r.status_code, code=code, request_id=request_id,
                body=(r.text or "")[:1000], **fmt)


def _timeout_err():
    e = i18n.mkerr(LLMError, "请求超时")
    e.timed_out = True
    return e


def _post_once(base_url, key, model, messages, extra, timeout=None):
    body = {
        "model": model,
        "messages": messages,
    }
    if extra:
        body.update(extra)
    url = chat_url(base_url)
    req_timeout = TIMEOUT if timeout is None else float(timeout)
    try:
        r = requests.post(
            url,
            headers={
                "Authorization": "Bearer " + key,
                "Content-Type": "application/json",
            },
            json=body,
            timeout=req_timeout,
        )
    except requests.Timeout as e:
        raise _timeout_err() from e
    except requests.RequestException as e:
        raise i18n.mkerr(LLMError, "网络错误：{e}", e=str(e)) from e

    if r.status_code != 200:
        err = _http_error(r)
        try:
            import logger
            logger.warn(
                f"llm.http_error model={model} status={r.status_code} "
                f"code={err.code} request_id={err.request_id} "
                f"body={(r.text or '')[:300]!r}")
        except Exception:
            pass
        raise err
    try:
        payload = r.json()
    except ValueError as e:
        raise i18n.mkerr(LLMError, "返回格式异常") from e
    return extract_text(payload)


def _call_with_deadline(fn, seconds, model):
    """在工作线程里执行 fn，主线程最多等 seconds 秒。

    requests 的 timeout 覆盖不到 DNS/代理卡死；这里保证 UI 一定能按时失败。
    超时后工作线程可能残留，但不会再阻塞界面。
    """
    box = {}

    def work():
        try:
            box["value"] = fn()
        except BaseException as e:
            box["error"] = e

    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(seconds)
    if t.is_alive():
        try:
            import logger
            logger.warn(f"llm.hard_timeout model={model} timeout={seconds}")
        except Exception:
            pass
        raise _timeout_err()
    if "error" in box:
        raise box["error"]
    return box.get("value")


def post_chat(base_url, api_key, model, messages, timeout=None, extra=None):
    """发送最小 Chat Completions 请求，返回纯文本；失败抛 LLMError。

    timeout：单次请求硬截止秒数；None = 默认 30 秒。
    extra：可选的附加字段（dict 或 JSON 文本），原样合并进请求体；
           None / 空 = 不附加，只发 model + messages。
    """
    key = str(api_key or "").strip()
    if not key:
        raise i18n.mkerr(LLMError, "没有配置语言模型 API Key")
    base = clean_base_url(base_url)
    if not base:
        raise i18n.mkerr(LLMError, "没有配置接口地址")
    name = str(model or "").strip()
    if not name:
        raise i18n.mkerr(LLMError, "没有配置模型")

    try:
        timeout_s = TIMEOUT if timeout is None else float(timeout)
    except (TypeError, ValueError):
        timeout_s = TIMEOUT
    timeout_s = max(0.1, timeout_s)

    fields = parse_extra(extra)
    return _call_with_deadline(
        lambda: _post_once(base, key, name, messages, fields,
                           timeout=timeout_s),
        timeout_s, name)
