"""只读比较助手与 Google Ads Editor 的 Windows 完整性级别。"""

from __future__ import annotations

import ctypes
import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from ctypes import wintypes
from enum import Enum
from pathlib import PureWindowsPath


class Access(Enum):
    READY = ""
    WAITING = "尚未找到 Google Ads Editor 窗口。请打开编辑器，读取前会自动复查。"
    BLOCKED = "Google Ads Editor 的运行权限高于助手，请用普通方式重新打开编辑器。"
    UNKNOWN = "无法确认 Google Ads Editor 的运行权限，请重新打开编辑器后点「检查权限」。"


def _is_editor_executable(path: str) -> bool:
    # 兼容新旧版本及带空格、下划线的文件名；同名网页不能作为权限检查或按键目标。
    name = PureWindowsPath(path).name.casefold().translate(str.maketrans("", "", " _-"))
    return name in {"googleadseditor.exe", "googleadwordseditor.exe", "adwordseditor.exe", "adseditor.exe"}


def editor_window() -> int | None:
    return next(editor_windows(), None)


def editor_windows() -> Iterator[int]:
    """按窗口前后顺序返回已核实进程的编辑器窗口，包括本地化的导入对话框。"""
    user = ctypes.WinDLL("user32", use_last_error=True)
    windows = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def collect(hwnd, _param):
        # 跳过隐藏窗口和无标题的辅助窗口，不要求标题中出现英文产品名。
        if user.IsWindowVisible(hwnd) and user.GetWindowTextLengthW(hwnd) > 0:
            windows.append(hwnd)
        return True

    user.IsWindowVisible.argtypes = [wintypes.HWND]
    user.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    if not user.EnumWindows(collect, 0):
        raise ctypes.WinError(ctypes.get_last_error())

    # 在回调外核实进程。其他程序可能拒绝查询，标题仅用于判断是否需要报告检查失败。
    found = False
    error = None
    for hwnd in windows:
        try:
            path = _image_path(hwnd)
        except OSError as exc:
            title = ctypes.create_unicode_buffer(user.GetWindowTextLengthW(hwnd) + 1)
            user.GetWindowTextW(hwnd, title, len(title))
            if any(name in title.value.casefold() for name in ("google ads editor", "adwords editor", "google ads 编辑器")):
                error = exc
            continue
        if _is_editor_executable(path):
            found = True
            yield hwnd
    if not found and error is not None:
        raise error


def check_permissions() -> Access:
    if sys.platform != "win32":
        return Access.READY
    try:
        hwnd = editor_window()
        if not hwnd:
            return Access.WAITING
        assistant, editor = _integrity_levels(hwnd)
        # Windows 仅允许向相同或更低完整性级别的窗口发送模拟按键。
        return Access.BLOCKED if editor > assistant else Access.READY
    except OSError:
        logging.getLogger("ads_assistant").exception("无法核对 Windows 编辑器运行权限")
        return Access.UNKNOWN


def open_editor_properties() -> bool:
    """打开正在运行的编辑器的属性窗口，由用户检查「兼容性」选项。"""
    if sys.platform != "win32":
        return False
    try:
        hwnd = editor_window()
        if not hwnd:
            return False
        path = _image_path(hwnd)
        if not _is_editor_executable(path):
            return False
        show = ctypes.WinDLL("shell32").SHObjectProperties
        show.argtypes = [wintypes.HWND, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR]
        show.restype = wintypes.BOOL
        return bool(show(None, 0x00000002, path, None))  # 通过文件路径打开属性
    except (AttributeError, OSError):
        return False


def _image_path(hwnd: int) -> str:
    with _editor_process(hwnd) as (kernel, process):
        kernel.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
        ]
        path = ctypes.create_unicode_buffer(32768)
        length = wintypes.DWORD(len(path))
        if not kernel.QueryFullProcessImageNameW(process, 0, path, ctypes.byref(length)):
            raise ctypes.WinError(ctypes.get_last_error())
        return path.value


def _integrity_levels(hwnd: int) -> tuple[int, int]:
    with _editor_process(hwnd) as (kernel, process):
        return _integrity(kernel, kernel.GetCurrentProcess()), _integrity(kernel, process)


@contextmanager
def _editor_process(hwnd: int):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowThreadProcessId.restype = wintypes.DWORD
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    pid = wintypes.DWORD()
    if not user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)):
        raise ctypes.WinError(ctypes.get_last_error())
    # 仅申请有限查询权限，不操作编辑器进程，也不请求管理员权限。
    process = kernel.OpenProcess(0x1000, False, pid.value)
    if not process:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield kernel, process
    finally:
        kernel.CloseHandle(process)


def _integrity(kernel, process) -> int:
    api = ctypes.WinDLL("advapi32", use_last_error=True)
    api.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    api.GetTokenInformation.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
    ]
    api.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
    api.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
    api.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    api.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)

    token = wintypes.HANDLE()
    if not api.OpenProcessToken(process, 0x0008, ctypes.byref(token)):  # 仅查询
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        # TokenIntegrityLevel 返回的强制标签以 SID 指针开头，最后一个子标识符为级别。
        size = wintypes.DWORD()
        api.GetTokenInformation(token, 25, None, 0, ctypes.byref(size))
        if not size.value:
            raise ctypes.WinError(ctypes.get_last_error())
        label = ctypes.create_string_buffer(size.value)
        if not api.GetTokenInformation(token, 25, label, size.value, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        sid = ctypes.c_void_p.from_buffer(label).value
        count = api.GetSidSubAuthorityCount(sid)[0]
        return api.GetSidSubAuthority(sid, count - 1)[0]
    finally:
        kernel.CloseHandle(token)
