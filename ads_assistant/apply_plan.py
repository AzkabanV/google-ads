"""把运营勾选的文案合并成编辑器可导入的表格。"""

from __future__ import annotations

from ads_assistant.models import LIMITS, FIELD_LABELS, AdContext, AdKind, ApplyError, ApplyPlan
from ads_assistant.textutil import char_count, clean_ad_text, dedupe_keep_order, normalize_account_id


def build_plan(
    ctx: AdContext,
    chosen_headlines: list[str],
    chosen_long_headlines: list[str],
    chosen_descriptions: list[str],
    mode: str,
    kind: AdKind,
    allow_create: bool = False,
) -> ApplyPlan:
    if kind == AdKind.UNKNOWN:
        raise ApplyError("请先选择广告类型：自适应搜索广告，或 PMax 素材资源组。")
    if mode not in {"replace", "append"}:
        raise ApplyError("未知的应用方式。")
    _require_identity(ctx, kind)
    account_id = normalize_account_id(ctx.account_id)
    if ctx.account_id and not account_id:
        raise ApplyError("账号 ID 应为 10 位数字，例如 123-456-7890。请核对目标广告账号。")

    limits = LIMITS[kind]
    headlines, headline_changes = _resolve_field(
        ctx.headlines, chosen_headlines, mode, limits["headline"], "headline", kind
    )
    if kind == AdKind.RSA:
        long_headlines: list[str] = []
        long_changes: list[tuple[int, str, str]] = []
        if any(clean_ad_text(item) for item in chosen_long_headlines):
            raise ApplyError("自适应搜索广告没有长标题，请只选择短标题和广告描述。")
    else:
        long_headlines, long_changes = _resolve_field(
            ctx.long_headlines,
            chosen_long_headlines,
            mode,
            limits["long_headline"],
            "long_headline",
            kind,
        )
    descriptions, description_changes = _resolve_field(
        ctx.descriptions, chosen_descriptions, mode, limits["description"], "description", kind
    )
    if not headline_changes and not long_changes and not description_changes:
        raise ApplyError("没有需要写入的变更。请勾选至少一条新文案，或改用「替换」。")

    needs_create = kind == AdKind.RSA and not ctx.headlines and not ctx.descriptions
    if needs_create and not allow_create:
        raise ApplyError(
            "没有读到这条自适应搜索广告的原文，直接导入可能被编辑器当成新广告。请重新读取后再应用。"
        )

    # 必须带上全部原文。编辑器靠这些原文找到同一条广告；只提交新文案或用 [] 清空，会被当成新广告。
    tsv = _render_tsv(ctx, kind, account_id, headlines, long_headlines, descriptions)
    summary = _summary(ctx, kind, headlines, long_headlines, descriptions, mode)
    if account_id:
        summary = f"账号 ID：{account_id}\n{summary}"
    return ApplyPlan(
        kind=kind,
        account_id=account_id,
        tsv=tsv,
        summary=summary,
        headlines=headlines,
        long_headlines=long_headlines,
        descriptions=descriptions,
        needs_create_confirm=needs_create,
        slot_changes={
            "headline": headline_changes,
            "long_headline": long_changes,
            "description": description_changes,
        },
    )


def _require_identity(ctx: AdContext, kind: AdKind) -> None:
    if not clean_ad_text(ctx.campaign):
        raise ApplyError("缺少广告系列名称。编辑器靠它定位要修改的广告，请先读取或手工填上。")
    if kind == AdKind.PMAX and not clean_ad_text(ctx.asset_group):
        raise ApplyError("缺少素材资源组名称。")
    if kind == AdKind.RSA and not clean_ad_text(ctx.ad_group):
        raise ApplyError("缺少广告组名称。")


def _resolve_field(existing, chosen, mode, limits, field: str, kind: AdKind):
    label = FIELD_LABELS[field]
    cleaned_chosen = []
    for item in chosen:
        text = clean_ad_text(item)
        if not text:
            continue
        if text == "[]":
            raise ApplyError(f"{label}不能使用 []，编辑器会把它当成清空标记。")
        count = char_count(text)
        if count > limits.max_chars:
            raise ApplyError(f"{label}「{text}」有 {count} 个字符，超过 {limits.max_chars}。")
        cleaned_chosen.append(text)
    cleaned_chosen = dedupe_keep_order(cleaned_chosen)
    current = dedupe_keep_order(existing)
    if not cleaned_chosen:
        return current, []
    if mode == "append":
        merged = dedupe_keep_order(current + cleaned_chosen)
    else:
        # 只换掉前面的槽位。后面的原文必须留着，清空会被编辑器看成另一条广告。
        merged = list(cleaned_chosen)
        if len(current) > len(merged):
            merged.extend(current[len(merged) :])
    if len(merged) > limits.max_count:
        raise ApplyError(f"{label}最多 {limits.max_count} 条，当前会变成 {len(merged)} 条。")
    if limits.min_count and len(merged) < limits.min_count:
        raise ApplyError(f"{_kind_name(kind)}的{label}至少需要 {limits.min_count} 条，当前只有 {len(merged)} 条。")
    changes = _slot_changes(current if mode == "replace" else current, merged, mode)
    return merged, changes


def _slot_changes(existing: list[str], merged: list[str], mode: str) -> list[tuple[int, str, str]]:
    """返回有变化的槽位：(序号, 原文, 新文案)。新文案为空表示清空。"""
    if mode == "append":
        start = len(existing) + 1
        return [(start + offset, "", text) for offset, text in enumerate(merged[len(existing) :])]
    width = max(len(existing), len(merged))
    changes: list[tuple[int, str, str]] = []
    for index in range(1, width + 1):
        old = existing[index - 1] if index - 1 < len(existing) else ""
        new = merged[index - 1] if index - 1 < len(merged) else ""
        if old != new:
            changes.append((index, old, new))
    return changes


def _render_tsv(
    ctx,
    kind,
    account_id,
    headlines,
    long_headlines,
    descriptions,
) -> str:
    columns: list[str] = ["Campaign"]
    values: list[str] = [ctx.campaign]
    if account_id:
        columns.insert(0, "Account ID")
        values.insert(0, account_id)
    if kind == AdKind.RSA:
        columns.append("Ad group")
        values.append(ctx.ad_group)
        columns.append("Ad type")
        values.append("Responsive search ad")
    else:
        columns.append("Asset group")
        values.append(ctx.asset_group)
    columns, values = _write_field(columns, values, "Headline", ctx.headlines, headlines)
    if kind != AdKind.RSA:
        columns, values = _write_field(columns, values, "Long headline", ctx.long_headlines, long_headlines)
    columns, values = _write_field(columns, values, "Description", ctx.descriptions, descriptions)
    return "\t".join(columns) + "\n" + "\t".join(values) + "\n"


def _write_field(columns, values, prefix, existing, merged):
    """每个已有槽位都写「原文 + 新文案」。新文案和原文相同时，编辑器只用来认出原广告。"""
    width = max(len(existing), len(merged))
    for index in range(1, width + 1):
        old = existing[index - 1] if index - 1 < len(existing) else ""
        new = merged[index - 1] if index - 1 < len(merged) else old
        if not old and not new:
            continue
        # 不写 []。清空会被编辑器看成另一条广告，从而新建而不是修改。
        if old:
            columns.append(f"{prefix} {index}#Original")
            values.append(old)
        columns.append(f"{prefix} {index}")
        values.append(new or old)
    return columns, values


def _summary(ctx, kind, headlines, long_headlines, descriptions, mode) -> str:
    action = "替换" if mode == "replace" else "追加"
    where = ctx.asset_group if kind == AdKind.PMAX else ctx.ad_group
    parts = [
        f"{action}「{ctx.campaign} / {where}」",
        f"短标题 {len(headlines)} 条",
    ]
    if kind != AdKind.RSA:
        parts.append(f"长标题 {len(long_headlines)} 条")
    parts.append(f"描述 {len(descriptions)} 条")
    parts.append("保留未更改的文案")
    return "，".join(parts)


def _kind_name(kind: AdKind) -> str:
    return "自适应搜索广告" if kind == AdKind.RSA else "PMax 素材资源组"
