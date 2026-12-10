"""直接修改 macOS Google Ads Editor 中已选中的 PMax 素材资源组。"""

from __future__ import annotations

from dataclasses import replace

from ads_assistant.models import AdContext, ApplyError, ApplyPlan, FIELD_LABELS
from ads_assistant.textutil import clean_ad_text


_NAME_LABELS = {"素材资源组名称", "素材资源组", "asset group name", "asset group"}
_SECTION_LABELS = {
    "headline": {"标题", "短标题", "headline", "headlines", "short headlines"},
    "long_headline": {"长标题", "long headline", "long headlines"},
    "description": {"广告内容描述", "广告描述", "描述", "说明", "description", "descriptions"},
}
_TEXT_ROLES = {"AXTextField", "AXTextArea"}


class MacAccessibility:
    def __init__(self):
        try:
            import ApplicationServices as ax
            from AppKit import NSWorkspace
        except ImportError as exc:
            raise ApplyError("缺少 macOS 辅助功能组件，请重新运行 start.py 安装依赖后再试。") from exc

        self.api = ax
        self.app = next(
            (
                app for app in NSWorkspace.sharedWorkspace().runningApplications()
                if app.bundleIdentifier() == "com.google.googleadseditor"
            ),
            None,
        )
        if self.app is None or not ax.AXIsProcessTrusted():
            raise ApplyError("无法读取 Google Ads Editor 编辑区。请检查 macOS「辅助功能」权限。")
        self.root = ax.AXUIElementCreateApplication(self.app.processIdentifier())
        ax.AXUIElementSetMessagingTimeout(self.root, 1.0)

    def get(self, element, attribute):
        error, value = self.api.AXUIElementCopyAttributeValue(element, attribute, None)
        if attribute == "AXValue" and error == self.api.kAXErrorNoValue:
            return ""
        return value if error == 0 else None

    def is_active(self) -> bool:
        return bool(self.app.isActive())

    def focus(self, element) -> bool:
        return self.api.AXUIElementSetAttributeValue(element, "AXFocused", True) == 0

    def is_focused(self, element) -> bool:
        return self.get(self.root, "AXFocusedUIElement") == element or bool(self.get(element, "AXFocused"))


def _children(ax, node):
    return ax.get(node, "AXChildren") or ()


def _text(ax, node) -> str:
    for attribute in ("AXValue", "AXTitle", "AXDescription"):
        value = ax.get(node, attribute)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _value(ax, node) -> str | None:
    value = ax.get(node, "AXValue")
    return str(value) if isinstance(value, str) else None


def _cell_text(ax, node) -> str:
    return _text(ax, node) or next((text for child in _children(ax, node) if (text := _text(ax, child))), "")


def _groups(ax, node, depth):
    yield node
    if depth and ax.get(node, "AXRole") in {"AXWindow", "AXSplitGroup", "AXGroup", "AXScrollArea"}:
        for child in _children(ax, node):
            yield from _groups(ax, child, depth - 1)


def _sections(ax, form):
    name = None
    sections = {field: [] for field in _SECTION_LABELS}
    section = None
    for node in _children(ax, form):
        role = ax.get(node, "AXRole")
        if role == "AXStaticText":
            label = _text(ax, node).casefold().rstrip("：:")
            section = next((field for field, labels in _SECTION_LABELS.items() if label in labels), None)
            if label in _NAME_LABELS:
                section = "name"
        elif role in _TEXT_ROLES and section == "name":
            name, section = node, None
        elif role in _TEXT_ROLES and section:
            sections[section].append(node)
    return name, sections


def _selected_target_matches(ax, form, ctx: AdContext) -> bool:
    # Qt 版本不一定公开 AXSelectedRows。此时只在表格里组名唯一时使用右侧组名对照。
    tables = [node for node in _groups(ax, form, 4) if ax.get(node, "AXRole") == "AXTable"]
    if len(tables) != 1:
        return False
    table = tables[0]
    selected = ax.get(table, "AXSelectedRows")
    if selected is not None:
        if len(selected) != 1:
            return False
        rows = selected
    else:
        rows = ax.get(table, "AXRows") or ()
        marked = [row for row in rows if ax.get(row, "AXSelected")]
        if len(marked) > 1:
            return False
        rows = marked or rows
    matched = False
    for row in rows:
        cells = [_cell_text(ax, cell) for cell in _children(ax, row)]
        if ctx.asset_group in cells:
            cells.remove(ctx.asset_group)
            if matched or ctx.campaign not in cells:
                return False
            matched = True
    return matched


def _focused_window(ax):
    return ax.get(ax.root, "AXFocusedWindow") or ax.get(ax.root, "AXMainWindow")


def _target_form(ax, ctx: AdContext):
    window = _focused_window(ax)
    forms = []
    if window is not None and ax.is_active():
        for node in _groups(ax, window, 5):
            if ax.get(node, "AXRole") not in {"AXSplitGroup", "AXGroup"}:
                continue
            name, sections = _sections(ax, node)
            if name is not None and any(sections.values()):
                forms.append((node, name, sections))
    if len(forms) != 1:
        raise ApplyError("没有找到 PMax 编辑区。请在原广告系列的「素材资源组」列表中只选中目标组，并打开右侧编辑区。")
    form, name, sections = forms[0]
    if _value(ax, name) != ctx.asset_group or not _selected_target_matches(ax, form, ctx):
        raise ApplyError(
            f"无法确认当前选中的是「{ctx.campaign} / {ctx.asset_group}」。"
            "请在编辑器列表显示「广告系列」列，筛选到该系列并只选中原素材资源组后重试。"
        )
    return window, name, sections


def read_open_asset_group(ax, ctx: AdContext) -> AdContext:
    """优先读取右侧的最新文案，包含尚未同步到本地库的修改。"""
    _window, _name, sections = _target_form(ax, ctx)

    def texts(fields):
        return [text for field in fields if (text := clean_ad_text(_value(ax, field) or ""))]

    return replace(
        ctx,
        headlines=texts(sections["headline"]) if sections["headline"] else ctx.headlines,
        long_headlines=texts(sections["long_headline"]) if sections["long_headline"] else ctx.long_headlines,
        descriptions=texts(sections["description"]) if sections["description"] else ctx.descriptions,
    )


def apply_to_open_asset_group(ax, session, ctx: AdContext, plan: ApplyPlan) -> None:
    """先校验选中的组及全部变更槽位，再逐条写入并核对。"""
    window, name, sections = _target_form(ax, ctx)

    def still_on_target() -> bool:
        return ax.is_active() and _focused_window(ax) == window and _value(ax, name) == ctx.asset_group

    pending = []
    for category, slots in plan.slot_changes.items():
        for index, original, desired in slots:
            label = f"{FIELD_LABELS[category]} {index}"
            fields = sections[category]
            if not 1 <= index <= len(fields):
                raise ApplyError(f"右侧编辑区未显示{label}，没有写入。请展开对应文案区域后重试。")
            field = fields[index - 1]
            current = _value(ax, field)
            if current == desired:
                continue
            if current is None or not ax.get(field, "AXEnabled"):
                raise ApplyError(f"右侧的{label}当前不可编辑，没有写入。请展开或启用该文案槽位后重试。")
            if clean_ad_text(current) != original:
                raise ApplyError(f"右侧的{label}与读取时的原文不同，没有写入。请重新读取该素材资源组再应用。")
            pending.append((field, current, desired, label))
    if not pending:
        return

    saved = session.get_clipboard()
    touched = False
    try:
        for field, original, desired, label in pending:
            if not still_on_target() or _value(ax, field) != original or not ax.focus(field):
                raise ApplyError(f"无法聚焦或核对{label}。")
            session.wait(0.08)
            if not still_on_target() or not ax.is_focused(field):
                raise ApplyError(f"{label}没有取得焦点。")
            session.set_clipboard(desired)
            touched = True
            session.send_select_all()
            if not still_on_target() or not ax.is_focused(field):
                raise ApplyError(f"{label}已失去焦点。")
            session.send_paste()
            session.wait(0.12)
            if not still_on_target() or _value(ax, field) != desired:
                raise ApplyError(f"写入后无法确认{label}。")
        # 离开最后一个文本框，使编辑器提交本地编辑；不会触发导入或发布。
        if not still_on_target() or not ax.focus(name):
            raise ApplyError("最后一个输入框没有完成本地提交。")
        session.wait(0.1)
        if not still_on_target() or not ax.is_focused(name) or any(
            _value(ax, field) != desired for field, _original, desired, _label in pending
        ):
            raise ApplyError("提交后无法核对全部文案。")
    except ApplyError as exc:
        status = "可能已有部分文案写入，请检查右侧内容后重试。" if touched else "没有写入文案。"
        raise ApplyError(f"{exc}{status}") from exc
    finally:
        if touched:
            session.set_clipboard(saved)
