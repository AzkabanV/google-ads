"""只预检当前进程的权限；由用户决定是否打开对应的系统设置页。"""

from __future__ import annotations

import logging
import subprocess
import sys
from dataclasses import dataclass


ACCESSIBILITY = "辅助功能"
INPUT_MONITORING = "输入监控"
_PANES = {ACCESSIBILITY: "Privacy_Accessibility", INPUT_MONITORING: "Privacy_ListenEvent"}


@dataclass(frozen=True)
class Permissions:
    # None 表示预检失败，不能当作用户已经授权或明确拒绝。
    accessibility: bool | None = True
    input_monitoring: bool | None = True

    @property
    def missing(self) -> list[str]:
        result = []
        if not self.accessibility:
            result.append(ACCESSIBILITY)
        if not self.input_monitoring:
            result.append(INPUT_MONITORING)
        return result


def check_permissions() -> Permissions:
    if sys.platform != "darwin":
        return Permissions()

    try:
        from ApplicationServices import AXIsProcessTrusted

        accessibility = bool(AXIsProcessTrusted())
    except Exception:
        logging.getLogger("ads_assistant").exception("无法检测辅助功能权限")
        accessibility = None
    try:
        import Quartz

        # 旧版 macOS 没有独立的输入监控权限。
        preflight = getattr(Quartz, "CGPreflightListenEventAccess", None)
        monitoring = bool(preflight()) if preflight else True
    except Exception:
        logging.getLogger("ads_assistant").exception("无法检测输入监控权限")
        monitoring = None
    return Permissions(accessibility, monitoring)


def open_settings(permission: str) -> bool:
    if sys.platform != "darwin" or permission not in _PANES:
        return False
    url = "x-apple.systempreferences:com.apple.preference.security?" + _PANES[permission]
    try:
        result = subprocess.run(["/usr/bin/open", url], capture_output=True, timeout=5, check=False)
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False
