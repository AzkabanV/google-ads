"""使用各系统的原生 Unicode 剪贴板，避免依赖终端语言环境。"""

from __future__ import annotations

import sys


def _mac_pasteboard():
    from AppKit import NSPasteboard

    return NSPasteboard.generalPasteboard()


class Clipboard:
    def get(self) -> str:
        if sys.platform == "darwin":
            import objc
            from AppKit import NSPasteboardTypeString

            # 读取和写回在后台线程执行，及时释放原生剪贴板对象。
            with objc.autorelease_pool():
                value = _mac_pasteboard().stringForType_(NSPasteboardTypeString)
                return str(value) if value is not None else ""
        if sys.platform == "win32":
            return _windows_get()
        raise OSError("当前系统没有可用的剪贴板实现")

    def set(self, text: str) -> None:
        if sys.platform == "darwin":
            import objc
            from AppKit import NSPasteboardTypeString

            with objc.autorelease_pool():
                board = _mac_pasteboard()
                board.clearContents()
                if not board.setString_forType_(text, NSPasteboardTypeString):
                    raise OSError("无法写入 Mac 剪贴板，已停止粘贴。请重试。")
            return
        if sys.platform == "win32":
            _windows_set(text)
            return
        raise OSError("当前系统没有可用的剪贴板实现")


def _windows_get() -> str:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.GetClipboardData.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    if not user32.OpenClipboard(None):
        return ""
    try:
        handle = user32.GetClipboardData(13)
        if not handle:
            return ""
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            return ""
        try:
            return ctypes.wstring_at(pointer)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def _windows_set(text: str) -> None:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    if not user32.OpenClipboard(None):
        raise OSError("无法打开 Windows 剪贴板")
    try:
        user32.EmptyClipboard()
        data = text.encode("utf-16-le") + b"\x00\x00"
        handle = kernel32.GlobalAlloc(0x0002, len(data))
        if not handle:
            raise OSError("无法分配剪贴板内存")
        pointer = kernel32.GlobalLock(handle)
        ctypes.memmove(pointer, data, len(data))
        kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(13, handle):
            raise OSError("写入 Windows 剪贴板失败")
    finally:
        user32.CloseClipboard()
