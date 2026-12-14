"""按广告正文检查书写系统；同一字母体系内的具体语种由模型判断。"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter

from ads_assistant.models import AdContext


_NON_COPY = re.compile(
    r"https?://\S+|www\.\S+|LILYSILK|Silkairy|SilkContour|Silkerry|Silk20|Sleep50",
    re.IGNORECASE,
)


def text_script(text: str) -> str:
    """忽略网址、品牌、优惠码、数字和标点，避免把阿拉伯语品牌广告判成英文。"""
    letters = Counter(
        unicodedata.name(ch, "").split(" ", 1)[0]
        for ch in _NON_COPY.sub("", text)
        if ch.isalpha()
    )
    if not letters:
        return ""
    # 日语常常以汉字为主，不能仅按汉字数量判断为中文。
    kana = letters.pop("HIRAGANA", 0) + letters.pop("KATAKANA", 0)
    if kana:
        letters["JAPANESE"] = kana + letters.pop("CJK", 0)
    return letters.most_common(1)[0][0]


def source_script(ctx: AdContext) -> str:
    # 广告系列、组名、网址和界面中的中文字段名都不能决定文案语言。
    copy = [*ctx.headlines, *ctx.long_headlines, *ctx.descriptions]
    if any(copy):
        return text_script(" ".join(copy))
    metadata = {ctx.campaign, ctx.ad_group, ctx.asset_group, ctx.final_url}
    cells = [text for text in ctx.loose_texts if text not in metadata]
    return text_script(" ".join(cells) if ctx.loose_texts else ctx.raw_text)


def matches_script(text: str, script: str) -> bool:
    if not script:
        return True
    actual = text_script(text)
    return actual == script or (script == "JAPANESE" and actual == "CJK")


def language_hint(script: str) -> str:
    return {
        "ARABIC": "原文使用阿拉伯字母。阿拉伯语广告必须全程用阿拉伯语（ar），不可改为英文；波斯语、乌尔都语等仍保持各自原语种。",
        "JAPANESE": "原文使用日语，请用日语（ja）。",
        "HANGUL": "原文使用韩语，请用韩语（ko）。",
        "CJK": "原文使用汉字，请保持原语种和简繁体。",
        "LATIN": "原文使用拉丁字母，请区分英语、法语、德语、西班牙语等，不能默认使用英语。",
        "CYRILLIC": "原文使用西里尔字母，请保持原语种。",
    }.get(script, "")


def offer_language(script: str, language: str) -> str:
    """优先使用与原文文字相符的语言，避免模型漏填或错填语言时回退到英文。"""
    code = language.lower().replace("_", "-").strip()
    if code in {"zh-tw", "zh-hk", "zh-mo"} or code.startswith("zh-hant"):
        return "zh-hant"
    code = code.split("-")[0]
    if script == "ARABIC":
        return code if code in {"fa", "ur", "ps", "sd", "ug", "ku"} else "ar"
    if script == "CJK":
        return "ja" if code == "ja" else "zh"
    if script in {"JAPANESE", "HANGUL"}:
        return "ja" if script == "JAPANESE" else "ko"
    return code
