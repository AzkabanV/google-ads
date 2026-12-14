"""权限预检测试不修改本机授权，也不真正打开系统设置。"""

import sys
import unittest
from unittest.mock import Mock, patch

from ads_assistant import macos_permissions as permissions


class PermissionTests(unittest.TestCase):
    def test_non_mac_skips_checks_and_settings(self):
        with patch.object(sys, "platform", "win32"), patch("subprocess.run") as run:
            self.assertFalse(permissions.check_permissions().missing)
            self.assertFalse(permissions.open_settings(permissions.ACCESSIBILITY))
            run.assert_not_called()

    def test_mac_checks_accessibility_separately_from_keyboard_monitoring(self):
        ax, quartz = Mock(), Mock()
        with patch.object(sys, "platform", "darwin"), patch.dict(sys.modules, ApplicationServices=ax, Quartz=quartz):
            for access, listen, missing in (
                (False, True, ["辅助功能"]),
                (True, False, ["输入监控"]),
                (False, False, ["辅助功能", "输入监控"]),
                (True, True, []),
            ):
                ax.AXIsProcessTrusted.return_value = access
                quartz.CGPreflightListenEventAccess.return_value = listen
                self.assertEqual(permissions.check_permissions().missing, missing)

    def test_settings_use_correct_privacy_panes(self):
        with patch.object(sys, "platform", "darwin"), patch("subprocess.run") as run:
            run.return_value.returncode = 0
            for name, pane in (("辅助功能", "Privacy_Accessibility"), ("输入监控", "Privacy_ListenEvent")):
                self.assertTrue(permissions.open_settings(name))
                self.assertEqual(run.call_args.args[0], [
                    "/usr/bin/open", f"x-apple.systempreferences:com.apple.preference.security?{pane}",
                ])
            run.side_effect = OSError
            self.assertFalse(permissions.open_settings("辅助功能"))
