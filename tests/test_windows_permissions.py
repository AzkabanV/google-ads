"""用模拟窗口和只读权限查询验证 Windows 分支，不触碰真实编辑器。"""

import ctypes
import sys
import unittest
from contextlib import contextmanager
from ctypes import wintypes
from unittest.mock import Mock, call, patch

from ads_assistant import windows_permissions as win
from ads_assistant.session import EditorSession


@contextmanager
def simulated_windows(titles):
    """模拟窗口枚举和尺寸，允许测试中动态打开导入对话框。"""
    user = Mock()
    user.EnumWindows.side_effect = lambda callback, param: all(callback(hwnd, param) for hwnd in titles)
    user.IsWindowVisible.return_value = True
    user.GetWindowTextLengthW.side_effect = lambda hwnd: len(titles[hwnd])
    user.GetWindowTextW.side_effect = lambda hwnd, buf, size: setattr(buf, "value", titles[hwnd])

    def rect(hwnd, buffer):
        buffer._obj.right, buffer._obj.bottom = 640, 480
        return True

    user.GetWindowRect.side_effect = rect
    with patch.object(sys, "platform", "win32"), \
            patch.object(ctypes, "WinDLL", create=True, return_value=user), \
            patch.object(ctypes, "WINFUNCTYPE", create=True, return_value=lambda callback: callback), \
            patch.object(win, "_image_path") as image:
        yield image


class WindowsPermissionTests(unittest.TestCase):
    def test_other_platforms_do_not_query_windows(self):
        with patch.object(sys, "platform", "darwin"), patch.object(win, "editor_window") as window:
            self.assertEqual(win.check_permissions(), win.Access.READY)
            self.assertFalse(win.open_editor_properties())
            window.assert_not_called()

    @patch.object(sys, "platform", "win32")
    def test_editor_not_open(self):
        with patch.object(win, "editor_window", return_value=None), patch.object(win, "_integrity_levels") as levels:
            self.assertEqual(win.check_permissions(), win.Access.WAITING)
            levels.assert_not_called()

    def test_localized_editor_and_import_dialog_use_the_same_process_check(self):
        titles = {17: "Google Ads Editor", 20: "Microsoft Advertising Editor", 42: "测试账户 - Google Ads 编辑器"}
        editor = r"C:\Google\google_ads_editor.exe"
        paths = {17: "chrome.exe", 20: "Microsoft.Advertising.Editor.exe", 42: editor, 43: editor}
        with simulated_windows(titles) as image, patch.object(win, "_integrity_levels", return_value=(8192, 8192)) as levels:
            image.side_effect = paths.__getitem__
            self.assertEqual(win.check_permissions(), win.Access.READY)
            levels.assert_called_once_with(42)
            session = EditorSession()
            before = session.snapshot_windows()
            self.assertEqual(before, {42})
            titles[43] = "从文本导入"
            dialog = session.wait_for_new_window(before, 0)
            self.assertEqual(dialog["id"], 43)
            self.assertEqual(dialog["title"], "从文本导入")
            titles[44] = "检查导入设置"
            paths[44] = editor
            result = session.wait_for_new_window(before | {43}, 0)
            self.assertEqual(result["title"], "检查导入设置")

    def test_editor_does_not_require_product_name_in_title(self):
        with simulated_windows({42: "测试账户"}) as image:
            image.return_value = r"C:\Google\Google Ads Editor.exe"
            self.assertEqual(win.editor_window(), 42)

    def test_failed_process_query_only_reports_suspected_editor(self):
        titles = {10: "其他应用", 17: "Google Ads Editor"}
        with simulated_windows(titles) as image:
            image.side_effect = [PermissionError(), r"C:\browser\msedge.exe"]
            self.assertEqual(win.check_permissions(), win.Access.WAITING)
            titles[17] = "测试账户 - Google Ads 编辑器"
            image.side_effect = PermissionError
            with self.assertLogs("ads_assistant", level="ERROR"):
                self.assertEqual(win.check_permissions(), win.Access.UNKNOWN)

    @patch.object(sys, "platform", "win32")
    def test_properties_button_checks_target_before_opening(self):
        path = r"C:\Google\Google Ads Editor.exe"
        with patch.object(win, "editor_window", return_value=42), \
                patch.object(win, "_image_path", side_effect=[r"C:\browser.exe", path]), \
                patch.object(ctypes, "WinDLL", create=True) as dll:
            self.assertFalse(win.open_editor_properties())
            dll.assert_not_called()
            self.assertTrue(win.open_editor_properties())
            dll.return_value.SHObjectProperties.assert_called_once_with(None, 2, path, None)

    @patch.object(sys, "platform", "win32")
    def test_integrity_comparison_and_unknown(self):
        with patch.object(win, "editor_window", return_value=42), patch.object(win, "_integrity_levels") as levels:
            for pair, status in (
                ((8192, 8192), win.Access.READY),
                ((12288, 8192), win.Access.READY),
                ((8192, 12288), win.Access.BLOCKED),
            ):
                levels.return_value = pair
                self.assertEqual(win.check_permissions(), status)
            levels.side_effect = PermissionError()
            with self.assertLogs("ads_assistant", level="ERROR"):
                self.assertEqual(win.check_permissions(), win.Access.UNKNOWN)

    @patch.object(sys, "platform", "win32")
    def test_windows_handles_closed_even_on_second_query_failure(self):
        kernel, user, api = Mock(), Mock(), Mock()
        kernel.OpenProcess.return_value = 100
        kernel.GetCurrentProcess.return_value = -1

        def query(process, _mode, token):
            token._obj.value = 11 if process == -1 else 12
            return True

        def label(token, kind, buffer, _size, length):
            self.assertEqual(kind, 25)
            if token.value == 12:
                raise OSError("编辑器已经关闭")
            length._obj.value = ctypes.sizeof(ctypes.c_void_p)
            if buffer is not None:
                ctypes.c_void_p.from_buffer(buffer).value = 123
            return buffer is not None

        api.OpenProcessToken.side_effect = query
        api.GetTokenInformation.side_effect = label
        api.GetSidSubAuthorityCount.return_value = ctypes.pointer(ctypes.c_ubyte(1))
        api.GetSidSubAuthority.return_value = ctypes.pointer(wintypes.DWORD(8192))
        libraries = {"kernel32": kernel, "user32": user, "advapi32": api}
        with patch.object(ctypes, "WinDLL", create=True, side_effect=lambda name, **kw: libraries[name]), \
                patch.object(win, "editor_window", return_value=42), self.assertLogs("ads_assistant", level="ERROR"):
            self.assertEqual(win.check_permissions(), win.Access.UNKNOWN)
        closed = [args.args[0] for args in kernel.CloseHandle.call_args_list]
        self.assertEqual([closed[0].value, closed[1].value, closed[2]], [11, 12, 100])
        self.assertEqual(api.GetSidSubAuthority.call_args, call(123, 0))
