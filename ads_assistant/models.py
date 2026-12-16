"""广告文案的内存模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class AdKind(str, Enum):
    """当前选中对象的类型。"""

    RSA = "rsa"
    PMAX = "pmax"
    UNKNOWN = "unknown"

    @property
    def label(self) -> str:
        return {
            AdKind.RSA: "自适应搜索广告",
            AdKind.PMAX: "PMax 素材资源组",
            AdKind.UNKNOWN: "未识别",
        }[self]


@dataclass
class FieldLimits:
    """某一类文案的条数和字数上限。"""

    min_count: int
    max_count: int
    max_chars: int


# Google Ads 当前的文本素材限制。字数按 Unicode 码位估算，最终以编辑器校验为准。
LIMITS: dict[AdKind, dict[str, FieldLimits]] = {
    AdKind.RSA: {
        "headline": FieldLimits(3, 15, 30),
        "long_headline": FieldLimits(0, 0, 90),
        "description": FieldLimits(2, 4, 90),
    },
    AdKind.PMAX: {
        "headline": FieldLimits(3, 15, 30),
        "long_headline": FieldLimits(1, 5, 90),
        "description": FieldLimits(2, 5, 90),
    },
    AdKind.UNKNOWN: {
        "headline": FieldLimits(1, 15, 30),
        "long_headline": FieldLimits(0, 5, 90),
        "description": FieldLimits(1, 5, 90),
    },
}

FIELD_LABELS = {
    "headline": "短标题",
    "long_headline": "长标题",
    "description": "广告描述",
}


@dataclass
class AdContext:
    """从编辑器选中项或本地库读到的一条广告。"""

    kind: AdKind = AdKind.UNKNOWN
    campaign: str = ""
    ad_group: str = ""
    asset_group: str = ""
    headlines: list[str] = field(default_factory=list)
    long_headlines: list[str] = field(default_factory=list)
    descriptions: list[str] = field(default_factory=list)
    # 剪贴板没带表头时，先把单元格原文放这里，避免猜错槽位。
    loose_texts: list[str] = field(default_factory=list)
    final_url: str = ""
    source: str = ""
    db_path: str = ""
    table: str = ""
    local_id: int | None = None
    raw_text: str = ""
    account_id: str = ""

    def target_name(self) -> str:
        if self.kind == AdKind.PMAX or self.asset_group:
            return self.asset_group or self.ad_group or "未命名素材资源组"
        return self.ad_group or self.asset_group or "未命名广告"

    def summary_text(self) -> str:
        """给界面和模型看的当前文案。"""
        blocks: list[str] = []
        if self.headlines:
            blocks.append("短标题：\n" + "\n".join(f"- {item}" for item in self.headlines))
        if self.long_headlines:
            blocks.append("长标题：\n" + "\n".join(f"- {item}" for item in self.long_headlines))
        if self.descriptions:
            blocks.append("广告描述：\n" + "\n".join(f"- {item}" for item in self.descriptions))
        if self.loose_texts:
            blocks.append("复制到的单元格：\n" + "\n".join(f"- {item}" for item in self.loose_texts))
        if not blocks and self.raw_text and not self.account_id:
            blocks.append(self.raw_text)
        return "\n\n".join(blocks) if blocks else "（没有读到文案）"


@dataclass
class GeneratedCopy:
    headlines: list[str] = field(default_factory=list)
    long_headlines: list[str] = field(default_factory=list)
    descriptions: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class ApplyPlan:
    """一次写回前已经校验过的变更。"""

    kind: AdKind
    tsv: str
    summary: str
    headlines: list[str]
    long_headlines: list[str]
    descriptions: list[str]
    # 自适应搜索广告如果没有原文，编辑器可能当成新广告。
    needs_create_confirm: bool = False
    # 各类文案只写实际变化的槽位，保留原文用于写入前核对。
    slot_changes: dict[str, list[tuple[int, str, str]]] = field(default_factory=dict)
    account_id: str = ""


@dataclass
class ApplyOutcome:
    ok: bool
    message: str
    tsv_path: str = ""
    backup_path: str = ""
    pending_review: bool = False


class ApplyError(ValueError):
    """文案不合法，或缺少定位广告所需的名称。"""
