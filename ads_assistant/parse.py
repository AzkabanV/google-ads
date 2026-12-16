"""把编辑器复制出来的表格解析成广告上下文。"""

from __future__ import annotations

import csv
import io
import re

from ads_assistant.models import AdContext, AdKind, ApplyError
from ads_assistant.textutil import clean_ad_text, normalize_account_id

# 编辑器界面可能是中文，但导入表头必须是英文。读取时两种都认。
_ACCOUNT_HEADERS = {"account", "账号", "帐号", "账户"}
_ACCOUNT_ID_HEADERS = {"accountid", "customerid", "客户id", "账号id", "帐号id", "账户id", "客户编号"}
_HEADER_ALIASES = {
    "campaign": "campaign",
    "campaign name": "campaign",
    "广告系列": "campaign",
    "ad group": "ad_group",
    "ad group name": "ad_group",
    "广告组": "ad_group",
    "asset group": "asset_group",
    "asset group name": "asset_group",
    "素材资源组": "asset_group",
    "素材资源组名称": "asset_group",
    "ad type": "ad_type",
    "广告类型": "ad_type",
    "final url": "final_url",
    "final urls": "final_url",
    "最终到达网址": "final_url",
    "headline": "headline",
    "short headline": "headline",
    "标题": "headline",
    "短标题": "headline",
    "long headline": "long_headline",
    "长标题": "long_headline",
    "description": "description",
    "desc": "description",
    "描述": "description",
    "广告描述": "description",
    "广告内容描述": "description",
}


def parse_clipboard(text: str) -> list[AdContext]:
    raw = (text or "").strip().lstrip("\ufeff")
    if not raw:
        return []
    lines = [line for line in raw.splitlines() if line.strip()]
    if not lines:
        return []
    delimiter = "\t" if "\t" in lines[0] else ","
    if _looks_like_header(lines[0], delimiter):
        return _parse_with_header(raw, delimiter)
    contexts: list[AdContext] = []
    for line in lines:
        cells = [clean_ad_text(cell) for cell in next(csv.reader([line], delimiter=delimiter))]
        cells = [cell for cell in cells if cell]
        if not cells:
            continue
        contexts.append(_context_from_loose_cells(cells, line))
    return contexts


def _looks_like_header(line: str, delimiter: str) -> bool:
    cells = [cell.strip().lstrip("\ufeff") for cell in next(csv.reader([line], delimiter=delimiter))]
    hits = 0
    for cell in cells:
        role, _index, _original = _classify_header(cell)
        if role and role != "skip":
            hits += 1
    return hits >= 2


def _parse_with_header(text: str, delimiter: str) -> list[AdContext]:
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    headers = reader.fieldnames or []
    if any(_classify_header(key)[0] in {"account", "account_id"} and headers.count(key) > 1 for key in headers):
        raise ApplyError("复制的数据中有重复的账号列，请只保留一个目标账号 ID 列再读取。")
    contexts: list[AdContext] = []
    for row in reader:
        ctx = AdContext(source="clipboard", raw_text="")
        headlines: dict[int, str] = {}
        long_headlines: dict[int, str] = {}
        descriptions: dict[int, str] = {}
        originals: dict[tuple[str, int], str] = {}
        loose: list[str] = []
        for key, value in row.items():
            if key is None:
                continue
            role, index, is_original = _classify_header(key)
            text = clean_ad_text(value or "")
            if role in {"", "skip"}:
                if role == "" and text:
                    loose.append(text)
                continue
            if is_original:
                originals[(role, index)] = text
                continue
            if role in {"account", "account_id"}:
                # 「账号」也可能只是显示名称，不能当成客户 ID。
                account_id = normalize_account_id(text)
                if role == "account_id" and text and not account_id:
                    raise ApplyError("复制的账号 ID 不是 10 位客户 ID，请核对目标账号列后重新读取。")
                if account_id and ctx.account_id and account_id != ctx.account_id:
                    raise ApplyError("同一行中有不同的账号 ID，请核对目标账号后重新读取。")
                ctx.account_id = account_id or ctx.account_id
            elif role == "campaign":
                ctx.campaign = text
            elif role == "ad_group":
                ctx.ad_group = text
            elif role == "asset_group":
                ctx.asset_group = text
            elif role == "ad_type":
                ctx.kind = _kind_from_type(text, ctx)
            elif role == "final_url":
                ctx.final_url = text.split()[0] if text else ""
            elif role == "headline" and text:
                headlines[index] = text
            elif role == "long_headline" and text:
                long_headlines[index] = text
            elif role == "description" and text:
                descriptions[index] = text
        ctx.headlines = _indexed_values(headlines, originals, "headline")
        ctx.long_headlines = _indexed_values(long_headlines, originals, "long_headline")
        ctx.descriptions = _indexed_values(descriptions, originals, "description")
        ctx.loose_texts = loose
        ctx.kind = _infer_kind(ctx)
        if _row_has_content(ctx):
            contexts.append(ctx)
    return contexts


def _indexed_values(values: dict[int, str], originals: dict[tuple[str, int], str], role: str) -> list[str]:
    """优先用当前列；导出文件里如果只剩 #Original，也把它当成现有文案。"""
    indexes = set(values) | {index for (item_role, index) in originals if item_role == role}
    ordered: list[str] = []
    for index in sorted(indexes):
        current = values.get(index) or originals.get((role, index), "")
        if current:
            ordered.append(current)
    return ordered


def _classify_header(header: str) -> tuple[str, int, bool]:
    text = header.strip().lstrip("\ufeff")
    if "position" in text.casefold():
        return "skip", 0, False
    is_original = bool(re.search(r"(#original|#原始)$", text, flags=re.I))
    text = re.sub(r"\s*(#original|#原始)$", "", text, flags=re.I).strip()
    compact = re.sub(r"[\s_]+", "", text).casefold()
    if compact in _ACCOUNT_ID_HEADERS:
        return "account_id", 0, is_original
    if compact in _ACCOUNT_HEADERS:
        return "account", 0, is_original
    match = re.match(r"^(.*?)[\s_]*(\d+)$", text)
    index = 1
    base = text
    if match and match.group(1).strip():
        base = match.group(1).strip()
        index = int(match.group(2))
    role = _HEADER_ALIASES.get(base.casefold()) or _HEADER_ALIASES.get(base)
    if role is None:
        compact = re.sub(r"[\s_]+", " ", base).strip().casefold()
        role = _HEADER_ALIASES.get(compact, "")
    return role, index, is_original


def _kind_from_type(ad_type: str, ctx: AdContext) -> AdKind:
    lowered = ad_type.casefold()
    if "responsive search" in lowered or "自适应搜索" in ad_type:
        return AdKind.RSA
    if "performance max" in lowered or "效果最大化" in ad_type or ctx.asset_group:
        return AdKind.PMAX
    return ctx.kind


def _infer_kind(ctx: AdContext) -> AdKind:
    if ctx.kind != AdKind.UNKNOWN:
        return ctx.kind
    if ctx.asset_group and not ctx.ad_group:
        return AdKind.PMAX
    if ctx.long_headlines and ctx.asset_group:
        return AdKind.PMAX
    if ctx.ad_group and (ctx.headlines or ctx.descriptions):
        return AdKind.RSA
    if ctx.asset_group:
        return AdKind.PMAX
    return AdKind.UNKNOWN


def _context_from_loose_cells(cells: list[str], raw_line: str) -> AdContext:
    ctx = AdContext(source="clipboard", raw_text=raw_line)
    for cell in cells:
        lowered = cell.casefold()
        if "responsive search" in lowered or cell == "自适应搜索广告":
            ctx.kind = AdKind.RSA
        elif "performance max" in lowered or "效果最大化" in cell:
            ctx.kind = AdKind.PMAX
        elif cell.startswith("http://") or cell.startswith("https://"):
            ctx.final_url = ctx.final_url or cell
        else:
            ctx.loose_texts.append(cell)
    return ctx


def _row_has_content(ctx: AdContext) -> bool:
    return any(
        (
            ctx.campaign,
            ctx.ad_group,
            ctx.asset_group,
            ctx.headlines,
            ctx.long_headlines,
            ctx.descriptions,
            ctx.loose_texts,
        )
    )
