import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ads_assistant.apply_plan import build_plan
from ads_assistant.models import AdContext, AdKind, ApplyError
from ads_assistant.pmax_editor import apply_to_open_asset_group, read_open_asset_group
from ads_assistant.service import AssistantService
from tests.test_database import FakeSession


class Node:
    def __init__(self, role, value=None, children=(), **attrs):
        self.attrs = {"AXRole": role, "AXValue": value, "AXChildren": children, **attrs}


class FakeAccessibility:
    def __init__(self, group="跑鞋", campaign="品牌", selected=True):
        self.name = Node("AXTextField", group, AXEnabled=True)
        self.headlines = [Node("AXTextField", text, AXEnabled=True) for text in ("旧一", "旧二", "旧三", "")]
        self.long_headline = Node("AXTextField", "旧长标题", AXEnabled=True)
        self.descriptions = [Node("AXTextField", text, AXEnabled=True) for text in ("旧说明一", "旧说明二")]
        self.row = Node("AXRow", children=[Node("AXCell", campaign), Node("AXCell", group)])
        self.table = Node("AXTable", AXRows=[self.row], AXSelectedRows=[self.row] if selected else None)
        form = Node("AXSplitGroup", children=[
            Node("AXStaticText", "素材资源组名称"), self.name,
            Node("AXStaticText", "标题"), Node("AXButton", "生成标题"), *self.headlines,
            Node("AXStaticText", "长标题"), Node("AXButton", "生成长标题"), self.long_headline,
            Node("AXStaticText", "广告内容描述"), Node("AXButton", "生成广告内容描述"), *self.descriptions,
            Node("AXStaticText", "商家名称"), Node("AXTextField", "不应修改", AXEnabled=True),
            Node("AXSplitGroup", children=[Node("AXGroup", children=[self.table])]),
        ])
        self.window = Node("AXWindow", children=[Node("AXSplitGroup", children=[Node("AXGroup", children=[form])])])
        self.root = Node("AXApplication", AXFocusedWindow=self.window)
        self.focused = None

    def get(self, node, key):
        return node.attrs.get(key)

    def is_active(self):
        return True

    def focus(self, node):
        self.focused = node
        return True

    def is_focused(self, node):
        return self.focused is node


class TypingSession(FakeSession):
    def __init__(self, ax):
        super().__init__()
        self.ax = ax
        self.fail_on = None

    def send_select_all(self):
        self.calls.append("select-all")

    def send_paste(self):
        super().send_paste()
        if self.calls.count("paste") != self.fail_on:
            self.ax.focused.attrs["AXValue"] = self.clip


def context():
    return AdContext(
        kind=AdKind.PMAX, campaign="品牌", asset_group="跑鞋",
        headlines=["旧一", "旧二", "旧三"], long_headlines=["旧长标题"],
        descriptions=["旧说明一", "旧说明二"],
    )


class PMaxEditorTest(unittest.TestCase):
    def setUp(self):
        self.ctx = context()
        self.plan = build_plan(self.ctx, ["新标题"], ["新长标题"], ["新说明"], "replace", AdKind.PMAX)
        self.ax = FakeAccessibility(selected=False)
        self.session = TypingSession(self.ax)

    def test_replace_unnumbered_sections_and_preserve_unmodified_slots(self):
        apply_to_open_asset_group(self.ax, self.session, self.ctx, self.plan)
        self.assertEqual([self.ax.get(node, "AXValue") for node in self.ax.headlines], ["新标题", "旧二", "旧三", ""])
        self.assertEqual(self.ax.get(self.ax.long_headline, "AXValue"), "新长标题")
        self.assertEqual([self.ax.get(node, "AXValue") for node in self.ax.descriptions], ["新说明", "旧说明二"])
        self.assertIs(self.ax.focused, self.ax.name)
        self.assertEqual(self.session.calls.count("paste"), 3)
        self.assertEqual(self.session.clip, "before")

    def test_append_to_empty_slot_without_rewriting_originals(self):
        plan = build_plan(self.ctx, ["新增标题"], [], [], "append", AdKind.PMAX)
        apply_to_open_asset_group(self.ax, self.session, self.ctx, plan)
        self.assertEqual([self.ax.get(node, "AXValue") for node in self.ax.headlines], ["旧一", "旧二", "旧三", "新增标题"])
        self.assertEqual(self.session.calls.count("paste"), 1)

    def test_read_uses_current_form_instead_of_stale_clipboard_copy(self):
        def copy_row():
            self.session.clip = "Campaign\tAsset group\tHeadline 1\n品牌\t跑鞋\t剪贴板里的旧值\n"

        self.ax.headlines[0].attrs["AXValue"] = "编辑器里的新值"
        self.session.send_copy = copy_row
        self.session.read_open_asset_group = lambda ctx: read_open_asset_group(self.ax, ctx)
        service = AssistantService({}, self.session)
        service.databases = lambda: []
        targets = service.read_selection()
        self.assertEqual(targets[0].headlines, ["编辑器里的新值", "旧二", "旧三"])
        self.assertEqual(targets[0].long_headlines, ["旧长标题"])
        self.assertEqual(self.session.clip, "before")

    def test_different_campaign_with_same_group_is_not_changed(self):
        ax = FakeAccessibility(campaign="另一个系列")
        with self.assertRaisesRegex(ApplyError, "无法确认当前选中"):
            apply_to_open_asset_group(ax, self.session, self.ctx, self.plan)
        self.assertEqual(self.session.calls, [])

    def test_multiple_selected_rows_are_not_changed(self):
        self.ax.table.attrs["AXSelectedRows"] = [self.ax.row, Node("AXRow")]
        with self.assertRaisesRegex(ApplyError, "无法确认当前选中"):
            apply_to_open_asset_group(self.ax, self.session, self.ctx, self.plan)
        self.assertEqual(self.session.calls, [])

    def test_preflight_checks_later_fields_before_first_paste(self):
        self.ax.descriptions[0].attrs["AXValue"] = "编辑器中另有修改"
        with self.assertRaisesRegex(ApplyError, "与读取时的原文不同"):
            apply_to_open_asset_group(self.ax, self.session, self.ctx, self.plan)
        self.assertEqual(self.session.calls, [])

    def test_does_not_send_keys_when_target_field_is_not_focused(self):
        self.ax.is_focused = lambda _node: False
        with self.assertRaisesRegex(ApplyError, "没有取得焦点"):
            apply_to_open_asset_group(self.ax, self.session, self.ctx, self.plan)
        self.assertNotIn("select-all", self.session.calls)
        self.assertNotIn("paste", self.session.calls)
        self.assertEqual(self.session.clip, "before")

    def test_partial_failure_restores_clipboard_and_can_retry(self):
        self.session.fail_on = 2
        with self.assertRaisesRegex(ApplyError, "可能已有部分文案写入"):
            apply_to_open_asset_group(self.ax, self.session, self.ctx, self.plan)
        self.assertEqual(self.session.clip, "before")
        self.assertEqual(self.ax.get(self.ax.headlines[0], "AXValue"), "新标题")
        self.session.fail_on = None
        apply_to_open_asset_group(self.ax, self.session, self.ctx, self.plan)
        self.assertEqual(self.session.calls.count("paste"), 4)
        self.assertEqual(self.ax.get(self.ax.descriptions[0], "AXValue"), "新说明")

    @patch("ads_assistant.service.sys.platform", "darwin")
    def test_service_bypasses_disabled_import_menu_for_pmax(self):
        def fill(ctx, plan):
            self.session.calls.append("pmax")
            apply_to_open_asset_group(self.ax, self.session, ctx, plan)
            return True

        self.session.fill_open_asset_group = fill
        self.session.paste_text_menu_state = lambda: "disabled"
        with tempfile.TemporaryDirectory() as tmp:
            service = AssistantService({}, self.session, Path(tmp))
            result = service.execute_plan(self.ctx, self.plan, "editor", True)
        self.assertTrue(result.ok)
        self.assertIn("没有新建", result.message)
        self.assertNotIn("import", self.session.calls)
        self.assertNotIn("keep", self.session.calls)

    def test_mac_pmax_does_not_fall_back_to_import_when_editor_is_unavailable(self):
        self.session.fill_open_asset_group = lambda _ctx, _plan: False
        with tempfile.TemporaryDirectory() as tmp, patch("ads_assistant.service.sys.platform", "darwin"):
            service = AssistantService({}, self.session, Path(tmp))
            with self.assertRaisesRegex(ApplyError, "未尝试导入或新建"):
                service.execute_plan(self.ctx, self.plan, "editor", True)
        self.assertEqual(self.session.calls, ["focus", "wait"])
        self.assertEqual(self.session.clip, "before")
