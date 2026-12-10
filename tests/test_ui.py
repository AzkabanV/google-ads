"""桌面交互回归测试：在有图形会话的环境中设置 ADS_ASSISTANT_TEST_GUI=1。"""

import os
import sys
import unittest


@unittest.skipUnless(os.environ.get("ADS_ASSISTANT_TEST_GUI") == "1", "需要图形会话")
class ClickTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk

        from ads_assistant.ui import AssistantWindow, enable_macos_first_click

        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        enable_macos_first_click(self.root)
        self.window = AssistantWindow(self.root, None, {}, None)
        self.window.bring_front()
        self.root.update()

    def click(self, widget, x=5, y=5):
        self.root.tk.call("event", "generate", str(widget), "<ButtonPress-1>", "-x", x, "-y", y)
        self.root.tk.call("event", "generate", str(widget), "<ButtonRelease-1>", "-x", x, "-y", y)
        self.root.update()

    def test_button_checkbox_and_radio_respond_to_first_click(self):
        calls = []
        button = self.window.apply_button
        button.configure(command=lambda: calls.append("clicked"))
        self.click(button)
        self.assertEqual(calls, ["clicked"])
        button.state(["disabled"])
        self.click(button)
        self.assertEqual(calls, ["clicked"])

        group = self.window.headlines
        group.set_items(["候选标题"], 0)
        self.root.update_idletasks()
        checkbox = group.frame.winfo_children()[0].winfo_children()[0]
        self.click(checkbox)
        self.assertEqual(group.checked_texts(), ["候选标题"])
        self.click(checkbox)
        self.assertEqual(group.checked_texts(), [])

        radio = next(widget for widget in button.master.winfo_children() if widget.cget("text").startswith("替换"))
        self.click(radio)
        self.assertEqual(self.window.mode_var.get(), "replace")

    def test_candidate_entry_gets_focus_on_first_click(self):
        group = self.window.headlines
        group.set_items(["候选标题"], 0)
        self.root.update_idletasks()
        entry = group.frame.winfo_children()[0].winfo_children()[1]
        self.click(entry)
        self.assertIs(self.root.focus_get(), entry)

    def test_dropdown_opens_and_accepts_selection_on_first_click(self):
        from ads_assistant.models import AdContext

        first = AdContext(campaign="第一个系列")
        second = AdContext(campaign="第二个系列")
        self.window.set_contexts([first, second])
        box = self.window.target_box
        popdown = f"{box}.popdown"
        self.click(box)
        self.assertEqual(self.root.tk.call("winfo", "ismapped", popdown), 1)
        listbox = f"{popdown}.f.l"
        x, y, _width, height = self.root.tk.splitlist(self.root.tk.call(listbox, "bbox", 1))
        self.click(listbox, int(x) + 2, int(y) + int(height) // 2)
        self.assertIs(self.window.context, second)
        self.assertEqual(self.root.tk.call("winfo", "ismapped", popdown), 0)
        self.assertIsNone(self.root.grab_current())

    def test_dialog_can_be_confirmed_and_releases_grab(self):
        result = []
        self.window.apply_button.configure(
            command=lambda: result.append(self.window._prompt("确认应用", "确认文案", [("应用", True)])),
        )
        self.confirm_dialog_while(lambda: self.click(self.window.apply_button))
        self.assertEqual(result, [True])

    def test_dialog_dismisses_open_dropdown(self):
        box = self.window.target_box
        box.configure(values=("甲", "乙"))
        self.click(box)
        popdown = f"{box}.popdown"
        self.assertEqual(self.root.tk.call("winfo", "ismapped", popdown), 1)

        result = self.confirm_dialog_while(
            lambda: self.window._prompt("操作没有完成", "测试后台操作提示", [("知道了", True)]),
        )
        self.assertIs(result, True)
        self.assertEqual(self.root.tk.call("winfo", "ismapped", popdown), 0)

    def confirm_dialog_while(self, action):
        def confirm():
            dialog = self.root.grab_current()
            if dialog is None:
                pending[0] = self.root.after(10, confirm)
                return
            row = dialog.winfo_children()[-1]
            self.click(row.winfo_children()[0])

        def close_if_stuck():
            for widget in self.root.winfo_children():
                if widget.winfo_class() == "Toplevel":
                    widget.destroy()

        pending = [self.root.after(10, confirm)]
        timeout = self.root.after(1000, close_if_stuck)
        try:
            result = action()
        finally:
            self.root.after_cancel(pending[0])
            self.root.after_cancel(timeout)
        self.assertIsNone(self.root.grab_current())
        return result

    @unittest.skipUnless(sys.platform == "darwin", "需要 macOS")
    def test_macos_content_view_accepts_activation_click(self):
        from AppKit import NSApplication

        native_window = next(
            window for window in NSApplication.sharedApplication().windows()
            if str(window.title()) == self.root.title()
        )
        self.assertTrue(native_window.contentView().acceptsFirstMouse_(None))
        self.assertFalse(self.root.attributes("-topmost"))
