"""用模拟窗口和只读权限查询验证 Windows 分支，不触碰真实编辑器。"""

import ctypes
import sys
import unittest
from ctypes import wintypes
from unittest.mock import Mock, call, patch

from ads_assistant import windows_permissions as win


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

    def test_skip_browser_and_find_actual_editor(self):
        with patch.object(win, "_image_path", side_effect=[r"C:\Google\chrome.exe", r"C:\Google\google_ads_editor.exe"]):
            self.assertEqual(win._select_editor([17, 42]), 42)
        with patch.object(win, "_image_path", return_value=r"C:\browser\msedge.exe"):
            self.assertIsNone(win._select_editor([17]))
        with patch.object(win, "_image_path", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                win._select_editor([17])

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
