# -*- coding: utf-8 -*-
"""文本语言检测 + 翻译，直连 OpenAI 兼容语言模型。

- detect_language：纯本地 Unicode 区间统计，不耗 API、无延迟。
- translate：复用 cfg["ocr"] 的接口配置（base_url/api_key/model），
  与图片 OCR 共用同一个 OpenAI 兼容模型；可换任意兼容服务。

中日汉字重叠的处理：平假名/片假名是日语独有信号，一旦文本里出现假名，
其中的 CJK 汉字也一并归入日语；没有假名时汉字才算中文。
"""
import time

import i18n
import llm_api
import logger

# 主导语言判定：相对多数——中/英/日里字符数「唯一最多」者即为主语言；
# 完全平局（如 5:5）或无文字时不显示按钮。这样逐字输入混合句时，
# 中文一反超立即判中文，不会因固定百分比阈值导致按钮整段消失。

# 语言代码 -> 按钮全称（翻译 prompt 用）/ 单字（按钮显示用）
LANG_NAME = {"zh": "中文", "en": "英语", "ja": "日语"}
LANG_SHORT = {"zh": "中", "en": "A", "ja": "あ"}


class TranslateError(Exception):
    pass


# ---------------- 语言检测（本地） ----------------

def _classify_counts(text):
    """按「词/字」统计三种语言的票数。数字/标点/空格不计。

    单位（不是按单个字母）：
      连续拉丁字母 = 1 个英文单词 = 1 票（hello 整体算 1，不是 5）
      每个 CJK 汉字 = 1 票
      每个平/片假名 = 1 票
    返回 (zh, en, ja)：
      ja = 假名数 + 汉字数（仅当文本出现过假名时汉字归日语）
      zh = 汉字数（仅当没有假名时）
      en = 英文单词数
    """
    en = kana = han = 0
    in_word = False
    for ch in text:
        c = ord(ch)
        is_latin = ("a" <= ch <= "z") or ("A" <= ch <= "Z")
        if is_latin:
            if not in_word:
                en += 1                        # 一段连续字母的开头：一个单词
                in_word = True
            continue
        in_word = False
        if 0x3040 <= c <= 0x309F or 0x30A0 <= c <= 0x30FF:
            kana += 1                          # 平假名 / 片假名
        elif 0x4E00 <= c <= 0x9FFF:
            han += 1                           # CJK 统一汉字
    if kana > 0:
        return 0, en, kana + han               # 有假名：汉字随日语
    return han, en, kana                       # 无假名：汉字算中文


def detect_language(text):
    """返回主导语言代码 "zh"/"en"/"ja"；为空、纯符号或最高票并列时返回 "unknown"。

    规则：中/英/日字符数唯一最多者胜出（相对多数）；最高票有并列（平局）
    时无法判定，返回 unknown。数字/标点/空格不计入。
    """
    if not text or not str(text).strip():
        return "unknown"
    zh, en, ja = _classify_counts(str(text))
    if zh + en + ja == 0:
        return "unknown"
    counts = {"zh": zh, "en": en, "ja": ja}
    top = max(counts.values())
    winners = [c for c, n in counts.items() if n == top]
    return winners[0] if len(winners) == 1 else "unknown"


def target_languages(src):
    """主语言 src 对应的两个翻译目标（按固定顺序），返回两个语言代码。"""
    order = ("zh", "en", "ja")
    return [c for c in order if c != src]


# ---------------- 翻译（DeepSeek） ----------------

_PROMPT = (
    "你是翻译引擎。把用户给出的文本翻译成{target}。"
    "只输出译文本身，不要解释、不要加引号、不要加任何前后缀说明；"
    "保留原文的段落与换行。"
)


def translate(text, target, cfg):
    """把 text 翻译成 target（"zh"/"en"/"ja"），返回译文。失败抛 TranslateError。"""
    o = cfg.get("ocr", {})
    if not str(text).strip():
        raise i18n.mkerr(TranslateError, "文本是空的")
    base = str(o.get("base_url") or "").strip()
    model = str(o.get("model") or "").strip()
    if not base:
        raise i18n.mkerr(TranslateError, "没有配置接口地址")
    if not (o.get("api_key") or "").strip():
        raise i18n.mkerr(TranslateError, "没有配置语言模型 API Key")
    if not model:
        raise i18n.mkerr(TranslateError, "没有配置模型")
    messages = [
        {"role": "system",
         "content": _PROMPT.format(target=LANG_NAME.get(target, target))},
        {"role": "user", "content": str(text)},
    ]
    try:
        timeout = float(o.get("timeout") or 18)
    except (TypeError, ValueError):
        timeout = 18
    timeout = min(max(timeout, 3), 300)
    started = time.time()
    logger.info(f"translate.start model={model} chars={len(text)} "
                f"target={target}")
    try:
        out = llm_api.post_chat(
            base, o.get("api_key"),
            model, messages,
            timeout=timeout,
            extra=o.get("request_extra"),
        )
    except llm_api.LLMError as e:
        logger.warn(f"translate.failed model={model} "
                    f"elapsed={time.time() - started:.1f} "
                    f"err={i18n.en_of(e)}")
        if getattr(e, "timed_out", False):
            err = i18n.mkerr(TranslateError, "翻译超时（{seconds} 秒）",
                             seconds=f"{timeout:g}")
        else:
            err = TranslateError(str(e))
            err.key = getattr(e, "key", "")
            err.en = i18n.en_of(e)
        raise err from e
    logger.info(f"translate.ok model={model} "
                f"elapsed={time.time() - started:.1f} chars={len(out)}")
    return out


if __name__ == "__main__":
    import paths

    c = paths.load_config()
    for sample in ("你好，今天天气真好", "Hello, how are you?", "こんにちは、元気ですか"):
        lang = detect_language(sample)
        print(sample, "->", lang)
        if lang != "unknown":
            t = target_languages(lang)[0]
            print("   译成", t, ":", translate(sample, t, c))
