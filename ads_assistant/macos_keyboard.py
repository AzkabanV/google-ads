"""避免 macOS 在后台线程查询输入法时把进程直接打断。

pynput 会在自己的线程里调用 TIS/TSM。macOS 26 要求这些调用发生在主线程，
否则会触发 SIGTRAP，终端里看到的就是 trace trap。
"""

from __future__ import annotations

import contextlib
import sys
import threading

_ready = False
_lock = threading.Lock()


def prepare_macos_keyboard() -> bool:
    """在主线程缓存键盘布局。重复调用是安全的。"""
    global _ready
    if sys.platform != "darwin":
        _ready = True
        return True
    with _lock:
        if _ready:
            return True
        if threading.current_thread() is not threading.main_thread():
            raise RuntimeError("键盘布局必须在主线程初始化。请重新运行 start.py。")
        from pynput._util import darwin as darwin_api
        import pynput.keyboard._darwin as keyboard_darwin

        # 只在主线程读取一次。layout_data 已经是 bytes 副本，离开 with 后仍然有效。
        with darwin_api.keycode_context() as context:
            cached_context = context
        mapping = {
            darwin_api.keycode_to_string(cached_context, keycode): keycode
            for keycode in range(128)
        }

        @contextlib.contextmanager
        def cached_keycode_context():
            yield cached_context

        def cached_keycode_map():
            return mapping

        darwin_api.keycode_context = cached_keycode_context
        darwin_api.get_unicode_to_keycode_map = cached_keycode_map
        keyboard_darwin.keycode_context = cached_keycode_context
        keyboard_darwin.get_unicode_to_keycode_map = cached_keycode_map
        _ready = True
        return True


def macos_keyboard_ready() -> bool:
    return _ready or sys.platform != "darwin"
