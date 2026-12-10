"""全局快捷键。只监听组合键，不吞掉其他按键。"""

from __future__ import annotations

import re
import time


_ALIASES = {
    "control": "ctrl",
    "option": "alt",
    "opt": "alt",
    "command": "cmd",
    "meta": "cmd",
    "win": "cmd",
    "super": "cmd",
}


def parse_hotkey(spec: str) -> frozenset[str]:
    parts: set[str] = set()
    for raw in (spec or "").lower().replace("<", "").replace(">", "").split("+"):
        part = _ALIASES.get(raw.strip(), raw.strip())
        if not part:
            continue
        if part not in {"ctrl", "alt", "shift", "cmd"} and not re.fullmatch(r"[a-z0-9]", part) and not re.fullmatch(r"f(?:[1-9]|1[0-2])", part):
            raise ValueError(f"无法识别快捷键：{spec}")
        parts.add(part)
    if not parts:
        raise ValueError("快捷键不能为空")
    return frozenset(parts)


def normalize_event(key) -> str:
    """把 pynput 的按键收成和配置里相同的名字。"""
    from pynput import keyboard

    if key in (keyboard.Key.ctrl, keyboard.Key.ctrl_l, keyboard.Key.ctrl_r):
        return "ctrl"
    if key in (keyboard.Key.alt, keyboard.Key.alt_l, keyboard.Key.alt_r, keyboard.Key.alt_gr):
        return "alt"
    if key in (keyboard.Key.shift, keyboard.Key.shift_l, keyboard.Key.shift_r):
        return "shift"
    if key in (keyboard.Key.cmd, keyboard.Key.cmd_l, keyboard.Key.cmd_r):
        return "cmd"
    name = getattr(key, "name", "") or ""
    if re.fullmatch(r"f(?:[1-9]|1[0-2])", name):
        return name
    char = getattr(key, "char", None)
    if char and len(char) == 1 and char.isprintable():
        return char.lower()
    return ""


class HotkeyListener:
    def __init__(self, spec: str, callback):
        self.spec = parse_hotkey(spec)
        self.callback = callback
        self.pressed: set[str] = set()
        self.last_fired = 0.0
        self._listener = None

    def start(self) -> None:
        # 先在当前线程（启动时的主线程）缓存键盘布局，再把监听放到 pynput 的后台线程。
        from ads_assistant.macos_keyboard import prepare_macos_keyboard

        prepare_macos_keyboard()
        from pynput import keyboard

        def on_press(key):
            name = normalize_event(key)
            if not name:
                return
            self.pressed.add(name)
            if self.spec <= self.pressed:
                now = time.monotonic()
                if now - self.last_fired < 1.2:
                    return
                self.last_fired = now
                self.callback()

        def on_release(key):
            name = normalize_event(key)
            if name:
                self.pressed.discard(name)

        self._listener = keyboard.Listener(on_press=on_press, on_release=on_release)
        self._listener.start()

    def stop(self) -> None:
        if self._listener is not None:
            self._listener.stop()
            self._listener = None
