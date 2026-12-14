"""启动窗口、快捷键和单实例锁。"""

from __future__ import annotations

import logging
import socket
import sys

from ads_assistant.config import config_dir, load_config, save_config


_LOCK: socket.socket | None = None


def main() -> None:
    if sys.platform != "win32":
        _configure_logging()
        _acquire_lock()
        _run_window()
        return

    from ads_assistant.windows_startup import run_once, show_message

    logger = logging.getLogger("ads_assistant")
    try:
        _configure_logging()
        logger.info("正在启动 Windows 文案助手。")
        run_once(_run_window)
    except Exception as exc:
        logger.exception("Windows 文案助手启动失败")
        message = f"文案助手启动失败：{exc}\n\n请将此提示截图发给负责人。"
        log = next((h.baseFilename for h in logger.handlers if isinstance(h, logging.FileHandler)), None)
        if log:
            message += f"\n详细日志：{log}"
        show_message(message, error=True)
        raise SystemExit(1) from exc


def _run_window() -> None:
    # 在日志和启动异常处理就绪后再加载业务模块，避免无控制台启动时丢失导入错误。
    from ads_assistant.hotkey import HotkeyListener
    from ads_assistant.macos_keyboard import prepare_macos_keyboard
    from ads_assistant.service import AssistantService

    try:
        prepare_macos_keyboard()
    except Exception as exc:
        logging.getLogger("ads_assistant").warning("键盘初始化失败：%s", exc)
    config = load_config()
    service = AssistantService(config)
    try:
        import tkinter as tk
    except ImportError as exc:
        if sys.platform == "win32":
            raise RuntimeError("无法加载图形界面组件，请重新安装文案助手。") from exc
        print("当前 Python 没有 Tk。请用 python.org 或系统自带、已安装 Tcl/Tk 的 Python 运行 start.py。")
        sys.exit(1)
    from ads_assistant.ui import AssistantWindow, install_macos_mouse_fixes

    # 先创建 Tk。提前碰 NSApplication 会让 Tk 找不到自己加上的 macOSVersion，窗口直接起不来。
    root = tk.Tk()
    install_macos_mouse_fixes(root)
    listener = None

    def sync_hotkey(enabled: bool):
        nonlocal listener
        if not enabled:
            if listener is not None:
                listener.stop()
                listener = None
            return
        if listener is not None:
            return
        try:
            # 快捷键和按钮共用主线程上的权限检查，实际读取仍在后台进行。
            hotkey = HotkeyListener(config.get("hotkey") or "ctrl+alt+a", lambda: root.after(0, window.read_selection, True))
            hotkey.start()
            listener = hotkey
        except Exception as exc:
            logging.getLogger("ads_assistant").warning("快捷键不可用：%s", exc)
            window.status_var.set(f"快捷键没有启动：{exc}。仍可以用「读取当前选中」。")

    window = AssistantWindow(root, service, config, sync_hotkey)

    def close():
        sync_hotkey(False)
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", close)
    window.bring_front()
    logging.getLogger("ads_assistant").info("文案助手主窗口已创建。")
    root.after(100, window.start_permission_check)
    root.mainloop()


def _acquire_lock() -> None:
    global _LOCK
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind(("127.0.0.1", 47631))
    except OSError:
        print("文案助手已经在运行。")
        sys.exit(0)
    _LOCK = sock


def _configure_logging() -> None:
    logger = logging.getLogger("ads_assistant")
    if logger.handlers:
        return
    logger.setLevel(logging.INFO)
    handler = logging.FileHandler(config_dir() / "assistant.log", encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)


def remember_config(config: dict) -> None:
    save_config(config)


if __name__ == "__main__":
    main()
