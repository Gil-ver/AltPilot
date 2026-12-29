"""图片文字识别（OCR）—— 直连 OpenAI 兼容视觉模型。

读图 → base64 → OpenAI Chat Completions（image_url）→ 返回文字。
可配置任意支持图片输入的 OpenAI 兼容模型。
"""
import base64
import io
import time

import i18n
import llm_api
import logger

MAX_LONG_EDGE = 1600   # 图片长边超过这个就等比缩小，避免 base64 过大
JPEG_QUALITY = 85
# 单次请求硬上限；旧版 5 秒太短，统一 18 秒。
DEFAULT_TIMEOUT = 18
MAX_TIMEOUT = 300


def _timeout(o):
    try:
        v = float(o.get("timeout", DEFAULT_TIMEOUT) or DEFAULT_TIMEOUT)
    except (TypeError, ValueError):
        v = DEFAULT_TIMEOUT
    return min(max(v, 3), MAX_TIMEOUT)


class OCRError(Exception):
    pass


def _encode_image(path):
    """读图，必要时压缩，返回 data URL。失败抛 OCRError。"""
    try:
        from PIL import Image
    except Exception:
        Image = None

    try:
        if Image is not None:
            im = Image.open(path)
            im = im.convert("RGB")
            w, h = im.size
            if max(w, h) > MAX_LONG_EDGE:
                scale = MAX_LONG_EDGE / max(w, h)
                im = im.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=JPEG_QUALITY)
            data = buf.getvalue()
            ext = "jpeg"
        else:
            with open(path, "rb") as f:
                data = f.read()
            lower = path.lower()
            ext = "png" if lower.endswith(".png") else "jpeg"
    except OCRError:
        raise
    except Exception as e:
        raise i18n.mkerr(OCRError, "读不了图片：{e}", e=e)

    b64 = base64.b64encode(data).decode("ascii")
    return f"data:image/{ext};base64,{b64}"


PROMPT = (
    "识别这张图片里的全部文字，按阅读顺序原样输出。"
    "不要解释、不要加引号、不要描述图片内容。"
    "如果图片里没有文字，只回复：无文字"
)


def recognize(image_path, cfg):
    """识别一张图里的文字，返回字符串。失败抛 OCRError。"""
    o = cfg["ocr"]
    base = str(o.get("base_url") or "").strip()
    model = str(o.get("model") or "").strip()
    if not base:
        raise i18n.mkerr(OCRError, "没有配置接口地址")
    if not (o.get("api_key") or "").strip():
        raise i18n.mkerr(OCRError, "没有配置语言模型 API Key")
    if not model:
        raise i18n.mkerr(OCRError, "没有配置模型")
    # 单次请求最多 18 秒（硬截止，DNS 卡住也会按时失败）
    started = time.time()
    data_url = _encode_image(image_path)
    timeout = _timeout(o)
    messages = [{
        "role": "user",
        "content": [
            {"type": "text", "text": PROMPT},
            {"type": "image_url", "image_url": {"url": data_url}},
        ],
    }]
    try:
        text = llm_api.post_chat(
            base, o.get("api_key"),
            model, messages,
            timeout=timeout,
            extra=o.get("request_extra"),
        )
    except llm_api.LLMError as e:
        logger.warn(
            f"ocr.failed model={model} elapsed={time.time() - started:.1f} "
            f"timeout={timeout:g} err={i18n.en_of(e)}")
        if getattr(e, "timed_out", False):
            err = i18n.mkerr(OCRError, "识图超时（{seconds} 秒）",
                             seconds=f"{timeout:g}")
        else:
            err = OCRError(str(e))
            err.key = getattr(e, "key", "")
            err.en = i18n.en_of(e)
        raise err from e

    logger.info(
        f"ocr.ok model={model} elapsed={time.time() - started:.1f} "
        f"chars={len(text)} b64={len(data_url) // 1024}KB")
    if text.strip().rstrip("。.").lower() in (
            "无文字", "图片中无文字", "no text", "no text in the image"):
        return ""
    return text


if __name__ == "__main__":
    import sys
    import paths

    cfg = paths.load_config()
    img = sys.argv[1] if len(sys.argv) > 1 else "ocr_test.png"
    print("识别：", img)
    try:
        result = recognize(img, cfg)
        print("结果：", repr(result))
    except OCRError as e:
        print("失败：", e)
