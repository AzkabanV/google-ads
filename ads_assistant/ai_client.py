"""调用 OpenAI 兼容接口生成短标题、长标题和描述。"""

from __future__ import annotations

import json
import os
import re
import ssl
import urllib.error
import urllib.request

from ads_assistant.copy_templates import TEMPLATES, TEMPLATES_BY_ID
from ads_assistant.models import FIELD_LABELS, LIMITS, AdContext, AdKind, ApplyError, GeneratedCopy
from ads_assistant.textutil import char_count, clean_ad_text, dedupe_keep_order, extract_json_object


_PROMOTION_TEXT = re.compile(
    r"\b(?:silk[\s-]*20|sleep[\s-]*50|coupons?|discounts?|promo(?:tional)?\s+codes?|"
    r"free\s+shipping|bogo|half[\s-]+price)\b"
    r"|\b\d+(?:\.\d+)?\s*%\s*(?:off|discount|savings?)\b"
    r"|\b(?:save|take|extra)\s+\d+(?:\.\d+)?\s*%"
    r"|折扣|优惠|立减",
    re.IGNORECASE,
)
_TEMPLATE_CATALOG = "\n".join(
    f"- {template.id}（{template.label}）：{template.product}。{template.direction}优惠：{template.offer}"
    for template in TEMPLATES
)


def generate_copy(config: dict, ctx: AdContext, kind: AdKind) -> GeneratedCopy:
    if kind == AdKind.UNKNOWN:
        raise ApplyError("请先确定广告类型，再生成文案。")
    api_key = (config.get("api_key") or "").strip()
    model = (config.get("model") or "").strip()
    if api_key == "mock" or model == "mock":
        return mock_generate(ctx, kind)
    if not api_key:
        raise ApplyError("还没有填写 API Key。请在配置文件里填写 api_key，或把 model 设为 mock。")
    payload = _request_json(config, _messages(ctx, kind))
    return _from_payload(payload, kind)


def mock_generate(ctx: AdContext, kind: AdKind) -> GeneratedCopy:
    """不联网的示例生成，方便检查字数和勾选流程。"""
    seed = clean_ad_text(
        ctx.asset_group or ctx.ad_group or ctx.campaign or (ctx.loose_texts[0] if ctx.loose_texts else "这款产品")
    )
    if char_count(seed) > 10:
        seed = seed[:10]
    headlines = dedupe_keep_order(
        [
            f"{seed}官方",
            f"了解{seed}",
            f"选购{seed}",
            f"{seed}详情",
            f"查看{seed}",
            f"{seed}上新",
        ]
    )
    long_headlines = []
    if kind != AdKind.RSA:
        long_headlines = dedupe_keep_order(
            [
                f"{seed}：查看规格、场景和购买方式",
                f"进一步了解{seed}的主要特点",
            ]
        )
    descriptions = dedupe_keep_order(
        [
            f"了解{seed}的核心信息和适用场景，按你的需求比较后再决定。",
            f"打开页面查看{seed}的详细说明，选择适合自己的方案。",
        ]
    )
    return _from_payload(
        {"headlines": headlines, "long_headlines": long_headlines, "descriptions": descriptions},
        kind,
    )


def _messages(ctx: AdContext, kind: AdKind) -> list[dict]:
    limits = LIMITS[kind]
    kind_name = "PMax 素材资源组" if kind == AdKind.PMAX else "自适应搜索广告"
    long_rule = "需要长标题。" if kind == AdKind.PMAX else "不要输出长标题，long_headlines 设为空数组。"
    system = (
        "你是 Google Ads 文案编辑。只输出一个 JSON 对象，不要写解释。"
        "不要承诺第一名、百分百、保本或具体收益。不要编造原文里没有的价格、折扣、排名和时效。"
        "同一类文案之间不要只换一两个字。短标题、长标题、描述都要能单独读懂。\n"
        "先结合广告系列、广告组、素材资源组、最终到达网址和现有文案，自行判断是否适用下列 LILYSILK 模板。"
        "品类和品牌明确匹配时只选一个模板，template_id 原样填写它的 ID；"
        "无法确认、品类混合或不是该品牌时，填写 JSON null，不要硬套模板。\n"
        "选用模板时按其创作方向生成自然英文，兼顾 LILYSILK 品牌认知与购买吸引力，只写当前品类。"
        "不要把集合涉及的多种面料说成每件产品都具备。生成 3 条非促销描述；标题和描述都不要写促销，"
        "程序会按所选模板补入唯一一条优惠描述。\n"
        "不选模板时按通用规则生成 4 条描述，文案语言跟现有广告保持一致，不套用任何模板的优惠。\n\n"
        f"模板目录（ID、品类、创作方向、可用优惠）：\n{_TEMPLATE_CATALOG}"
    )
    counts = "短标题请给 8 条。"
    if kind == AdKind.PMAX:
        counts += "长标题请给 3 条。"
    user = f"""
广告类型：{kind_name}
广告系列：{ctx.campaign or "未知"}
广告组：{ctx.ad_group or "无"}
素材资源组：{ctx.asset_group or "无"}
最终到达网址：{ctx.final_url or "无"}

当前文案：
{ctx.summary_text()}

请按系统提示判断是否使用模板，再生成可替换或追加的文案。严格使用下面的 JSON 键：
{{
  "template_id": null,
  "headlines": ["短标题，最多 {limits["headline"].max_count} 条，每条不超过 {limits["headline"].max_chars} 个字符"],
  "long_headlines": ["长标题，最多 {limits["long_headline"].max_count} 条，每条不超过 {limits["long_headline"].max_chars} 个字符"],
  "descriptions": ["广告描述，每条不超过 {limits["description"].max_chars} 个字符"]
}}
template_id 请填你实际选中的模板 ID；不用模板时才保留 null。
{long_rule}
{counts}宁缺毋滥，超字数的不要输出。
""".strip()
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _ssl_context() -> ssl.SSLContext:
    """优先用 certifi，其次用 macOS 自带的根证书包。"""
    candidates = []
    try:
        import certifi

        candidates.append(certifi.where())
    except ImportError:
        pass
    candidates.append("/etc/ssl/cert.pem")
    for path in candidates:
        if path and os.path.isfile(path):
            return ssl.create_default_context(cafile=path)
    return ssl.create_default_context()


def _request_json(config: dict, messages: list[dict]) -> dict:
    base = (config.get("api_base") or "https://api.openai.com/v1").rstrip("/")
    body = {
        "model": config.get("model") or "gpt-4o-mini",
        "temperature": 0.7,
        "messages": messages,
    }
    request = urllib.request.Request(
        base + "/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": "Bearer " + config["api_key"].strip(),
            "Content-Type": "application/json",
            # urllib 默认的 Python-urllib 会被 Cloudflare 按浏览器签名拦截，返回 403 / error 1010。
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
        },
        method="POST",
    )
    try:
        # python.org 的 Python 在 macOS 上默认不用系统根证书，会报 CERTIFICATE_VERIFY_FAILED。
        with urllib.request.urlopen(request, timeout=90, context=_ssl_context()) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise ApplyError(f"模型接口返回 {exc.code}：{detail}") from exc
    except urllib.error.URLError as exc:
        raise ApplyError(f"无法连接模型接口：{exc.reason}") from exc
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ApplyError("模型响应里没有文案内容。") from exc
    try:
        return extract_json_object(content)
    except (json.JSONDecodeError, ValueError) as exc:
        raise ApplyError("模型没有返回可解析的 JSON。") from exc


def _from_payload(payload: dict, kind: AdKind) -> GeneratedCopy:
    limits = LIMITS[kind]
    warnings: list[str] = []
    template_id = payload.get("template_id")
    # 只接受模型明确返回的有效 ID，不根据广告内容二次匹配。
    template = TEMPLATES_BY_ID.get(template_id) if isinstance(template_id, str) else None

    def take(key: str, field: str) -> list[str]:
        raw_items = payload.get(key) or []
        if isinstance(raw_items, str):
            raw_items = [raw_items]
        if not isinstance(raw_items, list):
            warnings.append(f"{FIELD_LABELS[field]}格式不正确，已忽略。")
            return []
        accepted: list[str] = []
        max_chars = limits[field].max_chars
        max_count = limits[field].max_count
        if max_count <= 0:
            return []
        for item in raw_items:
            text = clean_ad_text(str(item))
            if not text or text == "[]":
                continue
            if template and _PROMOTION_TEXT.search(text):
                continue
            if char_count(text) > max_chars:
                warnings.append(f"已丢弃超长{FIELD_LABELS[field]}：{text}")
                continue
            accepted.append(text)
        return dedupe_keep_order(accepted)[:max_count]

    headlines = take("headlines", "headline")
    long_headlines = take("long_headlines", "long_headline")
    descriptions = take("descriptions", "description")
    if template:
        # 固定促销用词，并放进现有界面默认勾选的前两条描述里。
        descriptions = descriptions[:3]
        descriptions.insert(1, template.offer)
    return GeneratedCopy(headlines=headlines, long_headlines=long_headlines, descriptions=descriptions, warnings=warnings)
