"""桌面交互回归测试：在有图形会话的环境中设置 ADS_ASSISTANT_TEST_GUI=1。"""

import os
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch


class WindowsAccountTests(unittest.TestCase):
    @patch.object(sys, "platform", "win32")
    def test_switching_rows_clears_previous_account_and_allows_manual_input(self):
        from ads_assistant.models import AdContext
        from ads_assistant.ui import AssistantWindow

        window = Mock()
        window.account_var.get.return_value = ""
        with patch("ads_assistant.ui._set_text"):
            AssistantWindow._show_context(window, AdContext(account_id="1234567890"))
            window.account_var.set.assert_called_with("1234567890")
            window.account_entry.configure.assert_called_with(state="readonly")
            AssistantWindow._show_context(window, AdContext())
            window.account_var.set.assert_called_with("")
            window.account_entry.configure.assert_called_with(state="normal")
        window.account_var.get.return_value = " 987-654-3210 "
        self.assertEqual(AssistantWindow._context_from_form(window).account_id, "987-654-3210")
        self.assertEqual(window.context.account_id, "")

    def test_pending_import_is_never_reported_as_written(self):
        from ads_assistant.models import ApplyOutcome
        from ads_assistant.ui import AssistantWindow

        window = Mock()
        AssistantWindow._on_applied(window, ApplyOutcome(False, "请核对", pending_review=True))
        self.assertEqual(window._prompt.call_args.args[0], "请核对导入结果")


class WindowSizeTests(unittest.TestCase):
    def test_windows_physical_work_area_uses_tk_coordinates(self):
        import ctypes

        from ads_assistant.ui import _work_area

        def work_area(action, param, rect, flags):
            rect._obj.right, rect._obj.bottom = 1920, 1020
            return True

        root = Mock()
        root.winfo_screenwidth.return_value = 1280
        root.winfo_screenheight.return_value = 720
        with patch.object(sys, "platform", "win32"), patch.object(ctypes, "windll", create=True) as dll:
            dll.user32.SystemParametersInfoW.side_effect = work_area
            self.assertEqual(_work_area(root), (0, 0, 1280, 680))

    def test_initial_size_fits_scaled_desktop_and_taskbar(self):
        from ads_assistant.ui import _fit_window

        for width, height in ((1920, 1040), (1280, 680), (1024, 560), (800, 440), (540, 390)):
            with self.subTest(width=width, height=height), \
                    patch("ads_assistant.ui._work_area", return_value=(10, 30, width, height)):
                root = Mock()
                _fit_window(root)
                size, x, y = root.geometry.call_args.args[0].split("+")
                w, h = map(int, size.split("x"))
                self.assertLessEqual(int(x) + w, 10 + width)
                self.assertLessEqual(int(y) + h + 32, 30 + height)
                self.assertLessEqual(root.minsize.call_args.args[0], w)
                self.assertLessEqual(root.minsize.call_args.args[1], h)


@unittest.skipUnless(os.environ.get("ADS_ASSISTANT_TEST_GUI") == "1", "需要图形会话")
class LayoutTests(unittest.TestCase):
    def test_small_window_keeps_actions_and_last_candidate_reachable(self):
        import tkinter as tk

        from ads_assistant.models import AdContext, GeneratedCopy
        from ads_assistant.ui import AssistantWindow

        root = tk.Tk()
        self.addCleanup(root.destroy)
        window = AssistantWindow(root, None, {}, None)
        root.update_idletasks()
        canvas = window.scroll.canvas
        for width, height in ((1080, 640), (800, 480), (560, 360), (1000, 600)):
            with self.subTest(width=width, height=height):
                root.geometry(f"{width}x{height}")
                root.update_idletasks()
                window.set_contexts([AdContext(headlines=["原文"] * 15)])
                root.update_idletasks()
                self.assertEqual(canvas.yview()[0], 0)
                self.assertLess(window.current_text.yview()[1], 1)
                window._on_generated(GeneratedCopy(["标题"] * 15, ["长标题"] * 5, ["描述"] * 5, ["警告" * 300]))
                self.assertGreater(canvas.yview()[0], 0)
                canvas.yview_moveto(1)
                root.update_idletasks()
                self.assertGreater(canvas.winfo_height(), 50)
                last = window.descriptions.frame.winfo_children()[-1]
                self.assertLessEqual(last.winfo_rooty() + last.winfo_height(), canvas.winfo_rooty() + canvas.winfo_height())
                for control in window.apply_button.master.winfo_children():
                    self.assertTrue(control.winfo_ismapped())
                    self.assertLessEqual(control.winfo_rootx() + control.winfo_width(), root.winfo_rootx() + root.winfo_width())
                    self.assertLessEqual(control.winfo_rooty() + control.winfo_height(), root.winfo_rooty() + root.winfo_height())


@unittest.skipUnless(os.environ.get("ADS_ASSISTANT_TEST_GUI") == "1", "需要图形会话")
class ClickTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk

        from ads_assistant.ui import AssistantWindow, install_macos_mouse_fixes

        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        install_macos_mouse_fixes(self.root)
        self.window = AssistantWindow(self.root, None, {}, None)
        self.window.bring_front()
        self.root.update()

    def click(self, widget, x=5, y=5):
        self.root.tk.call("event", "generate", str(widget), "<ButtonPress-1>", "-x", x, "-y", y)
        self.root.tk.call("event", "generate", str(widget), "<ButtonRelease-1>", "-x", x, "-y", y)
        self.root.update()

    @unittest.skipUnless(sys.platform == "darwin", "需要 macOS")
    def test_permission_prompt_and_recheck_after_return(self):
        from ads_assistant import macos_permissions as permissions

        self.window.sync_hotkey = Mock()
        with patch.object(permissions, "check_permissions") as check, patch.object(permissions, "open_settings") as open_page:
            check.return_value = permissions.Permissions(False, True)
            with patch.object(self.window, "_prompt", return_value="辅助功能") as prompt:
                self.window.start_permission_check()
                self.assertEqual(prompt.call_args.args[2], [("稍后设置", None), ("打开辅助功能", "辅助功能")])
                open_page.assert_called_once_with("辅助功能")
                self.window.sync_hotkey.assert_called_once_with(False)
                check.return_value = permissions.Permissions()
                self.root.event_generate("<FocusIn>")
                self.root.update()
                self.window.sync_hotkey.assert_called_with(True)
                self.assertNotIn("辅助功能", self.window.guide.cget("text"))
                prompt.assert_called_once()

    @patch.object(sys, "platform", "darwin")
    def test_denied_accessibility_stops_buttons_and_hotkey_before_copy(self):
        from ads_assistant import macos_permissions as permissions

        with patch.object(permissions, "check_permissions", return_value=permissions.Permissions(False, True)), \
                patch.object(self.window, "_prompt", return_value=None) as prompt, \
                patch.object(self.window, "_run_worker") as run:
            self.window.read_selection()
            self.window.read_selection(autogenerate=True)
            self.window.apply_changes()
            run.assert_not_called()
            self.assertEqual(prompt.call_count, 3)

    @patch.object(sys, "platform", "darwin")
    def test_manual_read_works_without_input_monitoring(self):
        from ads_assistant import macos_permissions as permissions

        self.window.service = Mock()
        self.window.sync_hotkey = Mock()
        with patch.object(permissions, "check_permissions", return_value=permissions.Permissions(True, False)), \
                patch.object(self.window, "_prompt") as prompt, patch.object(self.window, "_run_worker") as run:
            self.window.read_selection()
            self.window.sync_hotkey.assert_called_once_with(False)
            prompt.assert_not_called()
            run.assert_called_once()

    @patch.object(sys, "platform", "darwin")
    def test_permissions_ready_only_prompts_on_manual_check(self):
        from ads_assistant import macos_permissions as permissions

        self.window.sync_hotkey = Mock()
        with patch.object(permissions, "check_permissions", return_value=permissions.Permissions()), \
                patch.object(self.window, "_prompt") as prompt:
            self.window.start_permission_check()
            prompt.assert_not_called()
            self.window.check_permissions()
            self.window.sync_hotkey.assert_called_once_with(True)
            prompt.assert_called_once()
            self.assertIn("权限已配置成功", prompt.call_args.args[1])

    @patch.object(sys, "platform", "win32")
    def test_windows_waits_for_editor_then_rechecks_on_hotkey(self):
        from ads_assistant import windows_permissions as win

        self.window.service = Mock()
        self.window.sync_hotkey = Mock()
        with patch.object(win, "check_permissions", return_value=win.Access.WAITING) as check, \
                patch.object(self.window, "_prompt") as prompt, patch.object(self.window, "_run_worker") as run:
            self.window.start_permission_check()
            self.window.sync_hotkey.assert_called_once_with(True)
            self.assertIn("尚未找到", self.window.status_var.get())
            prompt.assert_not_called()
            check.return_value = win.Access.READY
            self.window.read_selection(autogenerate=True)
            run.assert_called_once()
            prompt.assert_not_called()
            self.window.check_permissions()
            self.assertIn("检查通过", self.window.status_var.get())
            prompt.assert_called_once()
            self.assertIn("权限已配置成功", prompt.call_args.args[1])
            self.window.check_permissions()
            self.assertEqual(prompt.call_count, 2)

    @patch.object(sys, "platform", "win32")
    def test_windows_blocked_guides_without_copy_or_apply(self):
        from ads_assistant import windows_permissions as win

        with patch.object(win, "check_permissions", return_value=win.Access.BLOCKED) as check, \
                patch.object(win, "open_editor_properties", return_value=True) as properties, \
                patch.object(self.window, "_prompt", return_value=True) as prompt, \
                patch.object(self.window, "_run_worker") as run:
            self.window.start_permission_check()
            self.assertIn("Windows", prompt.call_args.args[0])
            properties.assert_called_once()
            prompt.return_value = False
            self.window.read_selection()
            self.window.read_selection(autogenerate=True)
            self.window.apply_changes()
            run.assert_not_called()
            check.return_value = win.Access.READY
            self.root.event_generate("<FocusIn>")
            self.root.update()
            self.assertEqual(self.window.permissions, win.Access.READY)

    @patch.object(sys, "platform", "win32")
    def test_windows_unavailable_is_not_reported_as_denied(self):
        from ads_assistant import windows_permissions as win

        with patch.object(win, "check_permissions", return_value=win.Access.UNKNOWN), \
                patch.object(self.window, "_prompt") as prompt, patch.object(self.window, "_run_worker") as run:
            self.window.read_selection()
            run.assert_not_called()
            self.assertIn("无法确认", prompt.call_args.args[1])
            self.assertNotIn("权限高于", prompt.call_args.args[1])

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

    def test_ai_settings_can_save_offline_example_without_key(self):
        from ads_assistant.config import load_config

        def fill():
            dialog = self.root.grab_current()
            if dialog is None:
                self.root.after(10, fill)
                return
            dialog.fields["model"].delete(0, "end")
            dialog.fields["model"].insert(0, "mock")
            dialog.ok()

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, ADS_AI_CONFIG_DIR=tmp):
            self.root.after(10, fill)
            self.assertTrue(self.window.open_settings())
            self.assertEqual(self.window.config["model"], "mock")
            self.assertEqual(load_config()["model"], "mock")
            self.assertIn("离线示例", self.window.guide.cget("text"))

    def test_changed_address_clears_key_and_cancel_keeps_original(self):
        self.window.config.update(api_key="old-key", model="model")
        keys = []

        def edit():
            dialog = self.root.grab_current()
            if dialog is None:
                self.root.after(10, edit)
                return
            dialog.fields["api_base"].delete(0, "end")
            keys.append(dialog.fields["api_key"].get())
            dialog.cancel()

        self.root.after(10, edit)
        self.window.open_settings()
        self.assertEqual(keys, [""])
        self.assertEqual(self.window.config["api_key"], "old-key")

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

    @unittest.skipUnless(sys.platform == "darwin", "需要 macOS")
    def test_macos_content_click_clears_stale_resize_state_but_edge_click_does_not(self):
        import tkinter as tk

        from AppKit import NSApplication, NSEvent, NSEventTypeLeftMouseDown, NSEventTypeLeftMouseUp

        dialog = tk.Toplevel(self.root)
        dialog.title("鼠标路由回归")
        dialog.transient(self.root)
        self.addCleanup(dialog.destroy)
        self.root.update()
        app = NSApplication.sharedApplication()
        native_window = next(window for window in app.windows() if str(window.title()) == dialog.title())
        if not native_window.respondsToSelector_(b"setMouseInResizeArea:"):
            self.skipTest("此版本 Tk 不使用旧缩放标记")

        def native_event(event_type, x, y):
            return NSEvent.mouseEventWithType_location_modifierFlags_timestamp_windowNumber_context_eventNumber_clickCount_pressure_(
                event_type, (x, y), 0, 0, native_window.windowNumber(), None, 1, 1, 0.0,
            )

        view = native_window.contentView().frame()
        y = view.origin.y + view.size.height / 2
        x = view.origin.x
        native_window.setMouseInResizeArea_(True)
        app.tkProcessMouseEvent_(native_event(NSEventTypeLeftMouseDown, x + 1, y))
        self.assertTrue(native_window.mouseInResizeArea())
        app.tkProcessMouseEvent_(native_event(NSEventTypeLeftMouseUp, x + 1, y))

        x += view.size.width / 2
        app.tkProcessMouseEvent_(native_event(NSEventTypeLeftMouseDown, x, y))
        self.assertFalse(native_window.mouseInResizeArea())
        app.tkProcessMouseEvent_(native_event(NSEventTypeLeftMouseUp, x, y))
