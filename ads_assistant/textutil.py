"""字数、去重和模型 JSON 提取。"""

from __future__ import annotations

import json
import re
import unicodedata


def normalize_account_id(value: str) -> str:
    """只接受完整的客户 ID，不从账号名、网址或其他数字中猜测。"""
    text = (value or "").strip()
    if not re.fullmatch(r"[0-9]{10}|[0-9]{3}([- ])[0-9]{3}\1[0-9]{4}", text):
        return ""
    return text.replace("-", "").replace(" ", "")


def clean_ad_text(value: str) -> str:
    """去掉会破坏表格导入的换行和制表符。"""
    text = unicodedata.normalize("NFC", value or "")
    text = text.replace("\u00a0", " ")
    text = re.sub(r"[\t\r\n]+", " ", text)
    return re.sub(r" {2,}", " ", text).strip()


def char_count(value: str) -> int:
    """按码位计数。中文、英文和空格都各算 1，和编辑器的常见计数一致。"""
    return len(clean_ad_text(value))


def dedupe_keep_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        text = clean_ad_text(item)
        if not text:
            continue
        key = text.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(text)
    return result


def extract_json_object(payload: str) -> dict:
    """从模型回复里取出 JSON 对象，兼容 Markdown 代码块。"""
    raw = (payload or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", raw, flags=re.S)
    if fence:
        raw = fence.group(1)
    else:
        start = raw.find("{")
        end = raw.rfind("}")
        if start >= 0 and end > start:
            raw = raw[start : end + 1]
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("模型没有返回 JSON 对象")
    return data
