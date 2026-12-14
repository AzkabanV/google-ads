"""Windows 单实例启动和不依赖 Tk 的启动提示。"""

from __future__ import annotations

import ctypes
import logging
import time
from ctypes import wintypes
from typing import Callable

from ads_assistant import APP_TITLE


_MUTEX_NAME = r"Local\com.adsassistant.copywriter.MainWindow"
_ERROR_ALREADY_EXISTS = 183


def run_once(start: Callable[[], None]) -> None:
    """仅在当前 Windows 登录会话中限制单实例，不使用网络端口。"""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL

    # 只利用命名对象的存在性，不获取互斥锁所有权；最后一个句柄关闭后系统自动清理。
    ctypes.set_last_error(0)
    handle = kernel.CreateMutexW(None, False, _MUTEX_NAME)
    error = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(error)
    if error == _ERROR_ALREADY_EXISTS:
        kernel.CloseHandle(handle)
        logging.getLogger("ads_assistant").info("助手已运行，尝试唤醒已有窗口。")
        if not _activate_existing_window():
            show_message("文案助手已启动。请稍候，或在任务栏中切换到已有窗口。")
        return
    try:
        start()
    finally:
        kernel.CloseHandle(handle)


def _activate_existing_window() -> bool:
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user.FindWindowW.restype = wintypes.HWND
    user.IsIconic.argtypes = [wintypes.HWND]
    user.IsWindowVisible.argtypes = [wintypes.HWND]
    user.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
    user.GetLastActivePopup.argtypes = [wintypes.HWND]
    user.GetLastActivePopup.restype = wintypes.HWND
    user.SetForegroundWindow.argtypes = [wintypes.HWND]

    # 连续双击时，第一个进程可能还在加载 Tk。只在第二个进程中短暂等待。
    for _ in range(20):
        hwnd = user.FindWindowW("TkTopLevel", APP_TITLE)
        if hwnd:
            if user.IsIconic(hwnd):
                user.ShowWindowAsync(hwnd, 9)  # 还原最小化窗口
            elif not user.IsWindowVisible(hwnd):
                user.ShowWindowAsync(hwnd, 5)  # 显示隐藏窗口
            # 若正在配置 AI 或确认应用，优先唤醒对应的对话框。
            popup = user.GetLastActivePopup(hwnd)
            target = popup if popup and user.IsWindowVisible(popup) else hwnd
            return bool(user.SetForegroundWindow(target))
        time.sleep(0.1)
    return False


def show_message(text: str, *, error: bool = False) -> None:
    """即使 Tk 尚未加载，双击启动的用户也能看到提示。"""
    message_box = ctypes.WinDLL("user32").MessageBoxW
    message_box.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
    message_box(None, text, APP_TITLE, 0x10 if error else 0x40)
