"""Windows 启动回归：端口冲突、重复双击、句柄释放和错误提示。"""

import ctypes
import logging
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from ads_assistant import APP_TITLE, app, windows_startup as win


class WindowsStartupTests(unittest.TestCase):
    def setUp(self):
        self.kernel = Mock()
        self.kernel.CreateMutexW.return_value = 0x100000123
        self.user = Mock()
        libraries = {"kernel32": self.kernel, "user32": self.user}
        self.last_error = Mock(return_value=0)
        for context in (
            patch.object(sys, "platform", "win32"),
            patch.object(ctypes, "WinDLL", create=True, side_effect=lambda name, **kw: libraries[name]),
            patch.object(ctypes, "set_last_error", create=True),
            patch.object(ctypes, "get_last_error", self.last_error, create=True),
        ):
            context.start()
            self.addCleanup(context.stop)

    def test_windows_never_binds_a_network_port(self):
        def check_lock_held():
            self.kernel.CloseHandle.assert_not_called()

        with patch.object(app, "_configure_logging"), \
                patch.object(app.socket, "socket", side_effect=OSError(10048, "端口被占用")) as socket, \
                patch.object(app, "_run_window", side_effect=check_lock_held) as start:
            app.main()
        socket.assert_not_called()
        start.assert_called_once()
        self.kernel.CreateMutexW.assert_called_once_with(None, False, win._MUTEX_NAME)
        self.kernel.CloseHandle.assert_called_once_with(0x100000123)

    def test_duplicate_restores_existing_window_and_activates_dialog(self):
        self.last_error.return_value = 183
        self.user.FindWindowW.side_effect = [None, 123]
        self.user.IsIconic.return_value = True
        self.user.GetLastActivePopup.return_value = 456
        self.user.IsWindowVisible.return_value = True
        start = Mock()
        with patch.object(win.time, "sleep"):
            win.run_once(start)
        start.assert_not_called()
        self.kernel.CloseHandle.assert_called_once_with(0x100000123)
        self.user.FindWindowW.assert_called_with("TkTopLevel", APP_TITLE)
        self.user.ShowWindowAsync.assert_called_once_with(123, 9)
        self.user.SetForegroundWindow.assert_called_once_with(456)
        self.user.MessageBoxW.assert_not_called()

    def test_duplicate_during_slow_start_is_not_silent(self):
        self.last_error.return_value = 183
        self.user.FindWindowW.return_value = None
        with patch.object(win.time, "sleep"):
            win.run_once(self.fail)
        self.assertIn("已启动", self.user.MessageBoxW.call_args.args[1])

    def test_mutex_failure_is_not_treated_as_duplicate(self):
        self.kernel.CreateMutexW.return_value = None
        self.last_error.return_value = 5
        with patch.object(ctypes, "WinError", create=True, return_value=PermissionError("拒绝访问")):
            with self.assertRaises(PermissionError):
                win.run_once(self.fail)
        self.kernel.CloseHandle.assert_not_called()
        self.user.FindWindowW.assert_not_called()

    def test_window_failure_closes_mutex_and_reports_traceback(self):
        logger = logging.Logger("ads_assistant")
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(app.logging, "getLogger", return_value=logger), \
                patch.object(app, "config_dir", return_value=Path(tmp)), \
                patch.object(app, "_run_window", side_effect=RuntimeError("窗口初始化失败")):
            try:
                with self.assertRaises(SystemExit) as error:
                    app.main()
                self.assertEqual(error.exception.code, 1)
                log = Path(tmp) / "assistant.log"
                self.assertIn("RuntimeError: 窗口初始化失败", log.read_text(encoding="utf-8"))
                message = self.user.MessageBoxW.call_args.args[1]
                self.assertIn("窗口初始化失败", message)
                self.assertIn(str(log), message)
                self.kernel.CloseHandle.assert_called_once_with(0x100000123)
            finally:
                for handler in logger.handlers:
                    handler.close()


@unittest.skipUnless(sys.platform == "win32", "需要 Windows 原生互斥锁")
class NativeMutexTests(unittest.TestCase):
    def test_only_one_instance_and_reopen_after_exit(self):
        with patch.object(win, "_MUTEX_NAME", "Local\\AdsAssistantTest." + uuid4().hex), \
                patch.object(win, "_activate_existing_window", return_value=True) as activate:
            start = Mock()
            win.run_once(lambda: win.run_once(start))
            start.assert_not_called()
            activate.assert_called_once()
            win.run_once(start)
            start.assert_called_once()
