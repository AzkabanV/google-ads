"""把按键发给已经打开的 Google Ads Editor。

这里只用编辑器公开的快捷键：复制、从文本导入、保留建议。
不会发送发布快捷键。
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

from ads_assistant.clipboard import Clipboard
from ads_assistant.editor_locator import find_editor_app
from ads_assistant.models import AdContext, ApplyPlan


_EDITOR_NAMES = ("Google Ads Editor", "Google AdWords Editor")


class EditorSession:
    def __init__(self, clipboard: Clipboard | None = None, sleeper=None):
        self.clipboard = clipboard or Clipboard()
        self.sleep = sleeper or time.sleep

    def get_clipboard(self) -> str:
        return self.clipboard.get()

    def set_clipboard(self, text: str) -> None:
        self.clipboard.set(text)

    def wait(self, seconds: float) -> None:
        self.sleep(seconds)

    def is_running(self) -> bool:
        if sys.platform == "darwin":
            return _mac_running()
        if sys.platform == "win32":
            return _win_hwnd() is not None
        return False

    def focus(self) -> bool:
        if sys.platform == "darwin":
            return _mac_activate()
        if sys.platform == "win32":
            return _win_focus()
        return False

    def is_front(self) -> bool:
        title = _front_name().casefold()
        return "google ads editor" in title or "adwords editor" in title

    def send_copy(self) -> None:
        self._chord(self._primary_modifier(), "c")

    def send_paste(self) -> None:
        self._chord(self._primary_modifier(), "v")

    def send_select_all(self) -> None:
        self._chord(self._primary_modifier(), "a")

    def send_import_from_text(self) -> None:
        # Windows: Ctrl+Shift+I ；Mac: Cmd+Shift+I 。官方名称是 Import from text。
        self._chord(self._primary_modifier(), "shift", "i")

    def snapshot_windows(self) -> set[int]:
        return {item["id"] for item in _editor_windows()}

    def wait_for_new_window(self, before: set[int], timeout: float):
        deadline = time.time() + timeout
        while True:
            for item in _editor_windows():
                if item["id"] in before:
                    continue
                if item["width"] < 280 or item["height"] < 160:
                    continue
                return item
            if time.time() >= deadline:
                return None
            self.sleep(0.1)

    def focus_window(self, window: dict) -> None:
        # 点标题栏，让随后的粘贴进导入窗口，而不是广告列表。
        _click(int(window["x"]) + int(window["width"]) // 2, int(window["y"]) + 12)

    def fill_open_ad(self, headlines: list[str], long_headlines: list[str], descriptions: list[str]) -> str:
        from ads_assistant.editor_ui import apply_to_open_editor

        return apply_to_open_editor(headlines, long_headlines, descriptions)

    def read_open_asset_group(self, ctx: AdContext) -> AdContext:
        if sys.platform != "darwin":
            return ctx
        from ads_assistant.pmax_editor import MacAccessibility, read_open_asset_group

        return read_open_asset_group(MacAccessibility(), ctx)

    def fill_open_asset_group(self, ctx: AdContext, plan: ApplyPlan) -> bool:
        if sys.platform != "darwin":
            return False
        from ads_assistant.pmax_editor import MacAccessibility, apply_to_open_asset_group

        apply_to_open_asset_group(MacAccessibility(), self, ctx, plan)
        return True

    def paste_text_menu_state(self) -> str:
        from ads_assistant.editor_ui import paste_text_menu_state

        return paste_text_menu_state()

    def send_confirm(self) -> None:
        self._press_key("enter")

    def send_accept_proposals(self) -> None:
        # 保留建议更改，仍然不会发布到 Google。
        self._chord(self._primary_modifier(), "[")

    def open_app(self) -> str:
        app = find_editor_app()
        if sys.platform == "darwin":
            target = str(app) if app else "Google Ads Editor"
            subprocess.Popen(["open", "-a", target])
            return target
        if app is None:
            raise FileNotFoundError("没有找到 Google Ads Editor，请先安装。")
        subprocess.Popen([str(app)])
        return str(app)

    def _primary_modifier(self) -> str:
        return "cmd" if sys.platform == "darwin" else "ctrl"

    def _chord(self, *parts: str) -> None:
        self._require_keyboard()
        try:
            from pynput.keyboard import Controller, Key
        except ImportError as exc:
            raise RuntimeError(
                f"解释器 {sys.executable} 里没有 pynput，无法向编辑器发送快捷键。请关闭助手后重新运行 start.py。"
            ) from exc
        controller = Controller()
        modifiers = []
        character = parts[-1]
        for name in parts[:-1]:
            modifiers.append(getattr(Key, name))
        for modifier in modifiers:
            controller.press(modifier)
        key = Key.enter if character == "enter" else character
        controller.press(key)
        controller.release(key)
        for modifier in reversed(modifiers):
            controller.release(modifier)

    def _press_key(self, name: str) -> None:
        self._require_keyboard()
        try:
            from pynput.keyboard import Controller, Key
        except ImportError as exc:
            raise RuntimeError("缺少 pynput，无法向编辑器发送快捷键。") from exc
        controller = Controller()
        key = getattr(Key, name)
        controller.press(key)
        controller.release(key)

    def _require_keyboard(self) -> None:
        from ads_assistant.macos_keyboard import macos_keyboard_ready

        if not macos_keyboard_ready():
            raise RuntimeError("键盘监听还没有在主线程完成初始化。请关闭助手后重新运行 start.py。")


def _mac_running() -> bool:
    script = 'tell application "System Events" to get name of every process'
    result = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, check=False)
    names = result.stdout.casefold()
    return any(name.casefold() in names for name in _EDITOR_NAMES)


def _mac_activate() -> bool:
    for name in _EDITOR_NAMES:
        probe = subprocess.run(
            ["osascript", "-e", f'application "{name}" is running'],
            capture_output=True,
            text=True,
            check=False,
        )
        if "true" not in probe.stdout.casefold():
            continue
        subprocess.run(["osascript", "-e", f'tell application "{name}" to activate'], check=False)
        return True
    return False


def _front_name() -> str:
    if sys.platform == "darwin":
        script = 'tell application "System Events" to get name of first application process whose frontmost is true'
        result = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, check=False)
        return result.stdout.strip()
    if sys.platform == "win32":
        return _win_foreground_title()
    return ""


def _win_hwnd():
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        title = buffer.value.casefold()
        if "google ads editor" in title or "adwords editor" in title:
            found.append(hwnd)
        return True

    user32.EnumWindows(callback, 0)
    return found[0] if found else None


def _win_focus() -> bool:
    hwnd = _win_hwnd()
    if not hwnd:
        return False
    import ctypes

    user32 = ctypes.windll.user32
    user32.ShowWindow(hwnd, 9)
    foreground = user32.GetForegroundWindow()
    foreground_thread = user32.GetWindowThreadProcessId(foreground, None)
    target_thread = user32.GetWindowThreadProcessId(hwnd, None)
    user32.AttachThreadInput(foreground_thread, target_thread, True)
    user32.SetForegroundWindow(hwnd)
    user32.BringWindowToTop(hwnd)
    user32.AttachThreadInput(foreground_thread, target_thread, False)
    return True


def _win_foreground_title() -> str:
    import ctypes

    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    length = user32.GetWindowTextLengthW(hwnd)
    buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buffer, length + 1)
    return buffer.value


def _editor_windows() -> list[dict]:
    if sys.platform == "darwin":
        return _mac_windows()
    if sys.platform == "win32":
        return _win_windows()
    return []


def _mac_windows() -> list[dict]:
    try:
        import Quartz
    except ImportError:
        return []
    info = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionAll, Quartz.kCGNullWindowID)
    found = []
    for item in info:
        owner = item.get("kCGWindowOwnerName") or ""
        if not any(name.casefold() in owner.casefold() for name in _EDITOR_NAMES):
            continue
        bounds = item.get("kCGWindowBounds") or {}
        found.append(
            {
                "id": int(item.get("kCGWindowNumber") or 0),
                "x": int(bounds.get("X") or 0),
                "y": int(bounds.get("Y") or 0),
                "width": int(bounds.get("Width") or 0),
                "height": int(bounds.get("Height") or 0),
            }
        )
    return found


def _win_windows() -> list[dict]:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        title = buffer.value.casefold()
        if "google ads editor" not in title and "adwords editor" not in title:
            return True
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        found.append(
            {
                "id": int(hwnd),
                "x": int(rect.left),
                "y": int(rect.top),
                "width": int(rect.right - rect.left),
                "height": int(rect.bottom - rect.top),
            }
        )
        return True

    user32.EnumWindows(callback, 0)
    return found


def _click(x: int, y: int) -> None:
    if sys.platform == "darwin":
        _mac_click(x, y)
    elif sys.platform == "win32":
        _win_click(x, y)


def _mac_click(x: int, y: int) -> None:
    import Quartz

    for kind in (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
        event = Quartz.CGEventCreateMouseEvent(None, kind, (x, y), Quartz.kCGMouseButtonLeft)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
        time.sleep(0.04)


def _win_click(x: int, y: int) -> None:
    import ctypes

    user32 = ctypes.windll.user32
    user32.SetCursorPos(x, y)
    user32.mouse_event(0x0002, 0, 0, 0, 0)
    user32.mouse_event(0x0004, 0, 0, 0, 0)


def editor_install_hint() -> str:
    app = find_editor_app()
    if app:
        return str(Path(app))
    return "未检测到 Google Ads Editor"
