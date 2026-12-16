"""运营人员使用的桌面窗口。"""

from __future__ import annotations

import logging
import sys
import threading
import tkinter as tk
from tkinter import simpledialog, ttk
from urllib.parse import urlsplit

from ads_assistant import APP_TITLE, macos_permissions, windows_permissions
from ads_assistant.config import DEFAULT_CONFIG, save_config
from ads_assistant.models import LIMITS, AdContext, AdKind, ApplyError
from ads_assistant.textutil import char_count


_KIND_OPTIONS = (
    ("自适应搜索广告", AdKind.RSA),
    ("PMax 素材资源组", AdKind.PMAX),
)
_MACOS_MOUSE_FIXES_INSTALLED = False


def font_family() -> str:
    return "PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"


def _work_area(root: tk.Tk) -> tuple[int, int, int, int]:
    """用 Tk 所在的逻辑坐标系计算主屏工作区，避开任务栏、菜单栏和程序坞。"""
    width, height = root.winfo_screenwidth(), root.winfo_screenheight()
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            rect = wintypes.RECT()
            if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
                # Windows 可能返回物理像素，而 Tk 在 150% 缩放下只看到 1280×720。
                scale = max(1.0, rect.right / width, rect.bottom / height)
                return (int(rect.left / scale), int(rect.top / scale),
                        int((rect.right - rect.left) / scale), int((rect.bottom - rect.top) / scale))
        elif sys.platform == "darwin":
            from AppKit import NSScreen

            screen = NSScreen.screens()[0]
            frame = screen.visibleFrame()
            top = screen.frame().size.height - frame.origin.y - frame.size.height
            return int(frame.origin.x), int(top), int(frame.size.width), int(frame.size.height)
    except Exception as exc:
        logging.getLogger("ads_assistant").debug("无法获取桌面工作区：%s", exc)
    return 0, 0, width, int(height * 0.9)


def _fit_window(root: tk.Tk) -> None:
    left, top, width, height = _work_area(root)
    # 预留标题栏和边框的空间；最小尺寸不能反过来撑出工作区。
    w, h = min(1080, width - 32), min(820, height - 64)
    root.minsize(min(560, w), min(360, h))
    root.geometry(f"{w}x{h}+{left + (width - w) // 2}+{top + (height - h) // 2}")


def _read_only_text(parent, **options) -> tk.Text:
    """限制文本占用的高度，放不下时显示独立的滚动条。"""
    parent.columnconfigure(0, weight=1)
    parent.rowconfigure(0, weight=1)
    text = tk.Text(parent, wrap="word", relief="flat", highlightthickness=0, takefocus=False,
                   state="disabled", **options)
    text.grid(row=0, column=0, sticky="nsew")
    scrollbar = ttk.Scrollbar(parent, command=text.yview)

    def update_scrollbar(first, last):
        if float(first) <= 0 and float(last) >= 1:
            scrollbar.grid_remove()
        else:
            scrollbar.grid(row=0, column=1, sticky="ns")
            scrollbar.set(first, last)

    text.configure(yscrollcommand=update_scrollbar)
    return text


def _set_text(widget: tk.Text, text: str) -> None:
    widget.configure(state="normal")
    widget.delete("1.0", "end")
    widget.insert("1.0", text)
    widget.yview_moveto(0)
    widget.configure(state="disabled")


def install_macos_mouse_fixes(root: tk.Tk) -> None:
    """修正 Aqua 窗口的点击转发，保留 Tk 自带的控件行为。"""
    global _MACOS_MOUSE_FIXES_INSTALLED
    if _MACOS_MOUSE_FIXES_INSTALLED or sys.platform != "darwin" or root.tk.call("tk", "windowingsystem") != "aqua":
        return
    try:
        import objc

        view_class = objc.lookUpClass("TKContentView")

        def acceptsFirstMouse_(self, _event):
            return True

        method = objc.selector(acceptsFirstMouse_, signature=b"Z@:@")
        # 兼容直接实现和继承自 NSView 的两种情况。
        objc.classAddMethods(view_class, [method])
        _fix_aqua_resize_tracking(objc)
        _MACOS_MOUSE_FIXES_INSTALLED = True
    except Exception as exc:
        logging.getLogger("ads_assistant").debug("无法修正 macOS 鼠标事件：%s", exc)


def _fix_aqua_resize_tracking(objc) -> None:
    from AppKit import NSApplication, NSEventTypeLeftMouseDown
    from Foundation import NSInsetRect, NSPointInRect

    application = NSApplication.sharedApplication()
    selector = b"tkProcessMouseEvent:"
    if not application.respondsToSelector_(selector):
        return
    original = application.methodForSelector_(selector)

    def tkProcessMouseEvent_(app, event):
        try:
            if event.type() == NSEventTypeLeftMouseDown:
                window = event.window()
                if (
                    window is not None
                    and window.respondsToSelector_(b"mouseInResizeArea")
                    and window.respondsToSelector_(b"setMouseInResizeArea:")
                    and window.mouseInResizeArea()
                ):
                    view = window.contentView()
                    point = view.convertPoint_fromView_(event.locationInWindow(), None)
                    # Tk 8.6 有时把内容区标为缩放区，只清除明确落在内容内部的陈旧状态。
                    if NSPointInRect(point, NSInsetRect(view.bounds(), 8, 8)):
                        window.setMouseInResizeArea_(False)
        except Exception as exc:
            logging.getLogger("ads_assistant").debug("无法核对 macOS 点击位置：%s", exc)
        return original(app, event)

    method = objc.selector(tkProcessMouseEvent_, selector=selector, signature=b"@@:@")
    objc.classAddMethods(type(application), [method])


def _show_window(widget: tk.Tk) -> None:
    if widget.state() in {"iconic", "withdrawn"}:
        widget.deiconify()
    if sys.platform == "darwin":
        try:
            from AppKit import NSApplication, NSApplicationActivationPolicyRegular

            widget.update_idletasks()
            application = NSApplication.sharedApplication()
            if application.activationPolicy() != NSApplicationActivationPolicyRegular:
                application.setActivationPolicy_(NSApplicationActivationPolicyRegular)
            if not application.isActive():
                # 从编辑器切回来时，activate() 只请求激活，编辑器不让出前台就不会切换。
                application.activateIgnoringOtherApps_(True)
            for window in application.windows():
                if window.isVisible() and str(window.title()) == widget.title():
                    if not window.isKeyWindow():
                        window.makeKeyAndOrderFront_(None)
                    return
        except Exception as exc:
            logging.getLogger("ads_assistant").debug("无法通过 Cocoa 激活窗口：%s", exc)
    widget.lift()


class SuggestionGroup:
    """一类文案的可勾选、可修改列表。"""

    def __init__(self, master, title: str, max_chars: int):
        self.max_chars = max_chars
        self.frame = ttk.LabelFrame(master, text=title, padding=8)
        self.rows: list[tuple[tk.BooleanVar, tk.StringVar]] = []
        self.empty = ttk.Label(self.frame, text="还没有候选。")
        self.empty.pack(anchor="w")

    def set_items(self, texts: list[str], checked: int) -> None:
        for child in self.frame.winfo_children():
            child.destroy()
        self.rows = []
        if not texts:
            self.empty = ttk.Label(self.frame, text="这一类没有候选。")
            self.empty.pack(anchor="w")
            return
        for index, text in enumerate(texts):
            checked_var = tk.BooleanVar(value=index < checked)
            text_var = tk.StringVar(value=text)
            row = ttk.Frame(self.frame)
            row.pack(fill="x", pady=2)
            ttk.Checkbutton(row, variable=checked_var).pack(side="left")
            entry = ttk.Entry(row, textvariable=text_var)
            entry.pack(side="left", fill="x", expand=True, padx=6)
            counter = tk.Label(row, width=8, anchor="e", font=(font_family(), 11))
            counter.pack(side="right")

            def refresh(*_args, variable=text_var, label=counter, limit=self.max_chars):
                count = char_count(variable.get())
                label.configure(text=f"{count}/{limit}", fg="#a12626" if count > limit else "#444444")

            text_var.trace_add("write", refresh)
            refresh()
            self.rows.append((checked_var, text_var))

    def checked_texts(self) -> list[str]:
        return [text.get() for checked, text in self.rows if checked.get()]


class AISettings(simpledialog.Dialog):
    """直接在窗口里配置模型，不需要手动编辑配置文件。"""

    def __init__(self, parent, config):
        self.config = config
        super().__init__(parent, "AI 设置")

    def body(self, master):
        self.fields = {}
        for row, (key, label) in enumerate(
            [("api_base", "接口地址"), ("model", "模型名称"), ("api_key", "API Key（密钥）")]
        ):
            ttk.Label(master, text=label).grid(row=row, column=0, sticky="w", padx=8, pady=6)
            entry = ttk.Entry(master, width=43, show="*" if key == "api_key" else "")
            entry.insert(0, self.config.get(key, DEFAULT_CONFIG[key]))
            entry.grid(row=row, column=1, padx=8, pady=6)
            self.fields[key] = entry
        # 更换服务地址后不沿用旧密钥，避免把它误发给另一家服务商。
        address = tk.StringVar(master, value=self.fields["api_base"].get())
        self.fields["api_base"].configure(textvariable=address)
        address.trace_add("write", lambda *_: self.fields["api_key"].delete(0, "end"))
        self.address = address
        ttk.Label(
            master, text="请向负责人获取以上信息。密钥保存在本机，生成时会将广告内容发送到该接口。\n"
            "仅试用：将模型名称填为 mock，密钥可留空，不会联网。",
            wraplength=470,
        ).grid(row=3, columnspan=2, padx=8, pady=6, sticky="w")
        self.error = ttk.Label(master, foreground="#b42318")
        self.error.grid(row=4, columnspan=2, sticky="w", padx=8)
        return self.fields["api_key"]

    def buttonbox(self):
        row = ttk.Frame(self)
        row.pack(pady=(0, 12))
        ttk.Button(row, text="取消", command=self.cancel).pack(side="left", padx=6)
        ttk.Button(row, text="保存", command=self.ok).pack(side="left", padx=6)
        self.bind("<Escape>", self.cancel)
        self.bind("<Return>", self.ok)

    def validate(self):
        values = {key: field.get().strip() for key, field in self.fields.items()}
        try:
            if values["model"] != "mock":
                if not values["model"] or not values["api_key"]:
                    raise ValueError("请填写模型名称和密钥，或将模型名称设为 mock。")
                url = urlsplit(values["api_base"])
                if not url.hostname or not (
                    url.scheme == "https" or (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"})
                ):
                    raise ValueError("请填写完整的 HTTPS 接口地址，例如 https://api.openai.com/v1。")
            save_config({**self.config, **values})
        except (ValueError, OSError) as exc:
            self.error.configure(text=str(exc))
            return False
        # 窗口与服务共享同一个配置对象，保存成功后立即生效。
        self.config.update(values)
        self.result = True
        return True


class AssistantWindow:
    def __init__(self, root: tk.Tk, service, config: dict, sync_hotkey):
        self.root = root
        self.service = service
        self.config = config
        self.sync_hotkey = sync_hotkey
        self.permissions = None
        self.contexts: list[AdContext] = []
        self.context = AdContext()
        self._busy = False
        self._build()

    def _build(self) -> None:
        self.root.title(APP_TITLE)
        _fit_window(self.root)
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(1, weight=1)
        style = ttk.Style()
        if "clam" in style.theme_names():
            style.theme_use("clam")
        base = font_family()
        self.root.option_add("*Font", (base, 12))

        bar = ttk.Frame(self.root, padding=(12, 10, 12, 0))
        bar.grid(row=0, column=0, sticky="ew")
        ttk.Button(bar, text="AI 设置", command=self.open_settings).pack(side="right")
        if sys.platform in ("darwin", "win32"):
            ttk.Button(bar, text="检查权限", command=self.check_permissions).pack(side="right", padx=8)
        self.guide = ttk.Label(bar, anchor="w")
        self.guide.pack(side="left", fill="x", expand=True)
        self.guide.bind("<Configure>", lambda event: self.guide.configure(wraplength=max(1, event.width - 4)))
        self._update_guide()

        # 中间区域独立伸缩，当前广告和候选一起滚动，操作栏不随内容移出窗口。
        self.scroll = _ScrollArea(self.root)
        self.scroll.grid(row=1, column=0, sticky="nsew", padx=12, pady=4)
        identity = ttk.LabelFrame(self.scroll.inner, text="当前广告", padding=10)
        identity.pack(fill="x", pady=4)
        grid = ttk.Frame(identity)
        grid.pack(fill="x")
        self.campaign_var = tk.StringVar()
        self.ad_group_var = tk.StringVar()
        self.asset_group_var = tk.StringVar()
        self.account_var = tk.StringVar()
        self.kind_var = tk.StringVar(value=_KIND_OPTIONS[1][0])
        self.target_var = tk.StringVar()
        self._field(grid, 0, "广告系列", self.campaign_var)
        self._field(grid, 1, "广告组", self.ad_group_var)
        self._field(grid, 2, "素材资源组", self.asset_group_var)
        if sys.platform == "win32":
            self.account_entry = self._field(grid, 3, "账号 ID", self.account_var)
        kind_label = ttk.Label(grid, text="类型")
        kind_box = ttk.Combobox(grid, textvariable=self.kind_var, state="readonly", width=22, values=[label for label, _kind in _KIND_OPTIONS])
        kind_box.bind("<<ComboboxSelected>>", lambda _event: self._refresh_limits())
        target_label = ttk.Label(grid, text="读取结果")
        self.target_box = ttk.Combobox(grid, textvariable=self.target_var, state="readonly")
        self.target_box.bind("<<ComboboxSelected>>", lambda _event: self._select_context_by_label())
        grid.columnconfigure(1, weight=1)

        def layout_fields(event):
            # 根据控件的实际字体宽度切换单双栏，兼容系统放大文字。
            compact = event.width < 2 * (target_label.winfo_reqwidth() + kind_box.winfo_reqwidth() + 32)
            field_count = 4 if sys.platform == "win32" else 3
            row, col = (field_count, 0) if compact else (0, 2)
            grid.columnconfigure(3, weight=0 if compact else 1)
            for label, box in ((kind_label, kind_box), (target_label, self.target_box)):
                label.grid(row=row, column=col, sticky="w", padx=(0 if compact else 16, 4))
                box.grid(row=row, column=col + 1, sticky="ew", pady=2)
                row += 1

        grid.bind("<Configure>", layout_fields)

        actions = ttk.Frame(identity)
        actions.pack(fill="x", pady=(8, 0))
        ttk.Button(actions, text="读取当前选中", command=self.read_selection).pack(side="left")
        ttk.Button(actions, text="生成文案", command=self.generate).pack(side="right")

        preview = ttk.Frame(identity)
        preview.pack(fill="x", pady=(8, 0))
        self.current_text = _read_only_text(preview, width=1, height=5, background="#f6f7f8")

        limits = LIMITS[AdKind.PMAX]
        self.headlines = SuggestionGroup(self.scroll.inner, "短标题候选", limits["headline"].max_chars)
        self.long_headlines = SuggestionGroup(self.scroll.inner, "长标题候选", limits["long_headline"].max_chars)
        self.descriptions = SuggestionGroup(self.scroll.inner, "广告描述候选", limits["description"].max_chars)
        self.headlines.frame.pack(fill="x", pady=4)
        self.long_headlines.frame.pack(fill="x", pady=4)
        self.descriptions.frame.pack(fill="x", pady=4)

        footer = ttk.Frame(self.root, padding=(12, 4, 12, 6))
        footer.grid(row=2, column=0, sticky="ew")
        self.mode_var = tk.StringVar(value="append")
        append = ttk.Radiobutton(footer, text="追加到现有文案", variable=self.mode_var, value="append")
        append.grid(row=0, column=0, sticky="w")
        replace = ttk.Radiobutton(footer, text="替换对应文案，保留其余原文", variable=self.mode_var, value="replace")
        self.apply_button = ttk.Button(footer, text="应用", command=self.apply_changes)
        self.apply_button.grid(row=0, column=2, sticky="e", padx=(12, 0))
        footer.columnconfigure(2, weight=1)

        def layout_footer(event):
            compact = event.width < sum(w.winfo_reqwidth() for w in (append, replace, self.apply_button)) + 48
            replace.grid(row=int(compact), column=0 if compact else 1, sticky="w", padx=(0 if compact else 12, 0))
            self.apply_button.grid_configure(rowspan=2 if compact else 1)

        footer.bind("<Configure>", layout_footer)

        self.status_var = tk.StringVar(value=self._idle_status())
        status = ttk.Frame(self.root)
        status.grid(row=3, column=0, sticky="ew", padx=12, pady=(0, 8))
        status_text = _read_only_text(status, width=1, height=2, foreground="#333333",
                                      background=style.lookup("TFrame", "background"))
        _set_text(status_text, self.status_var.get())
        self.status_var.trace_add("write", lambda *_: _set_text(status_text, self.status_var.get()))

    def _field(self, master, column: int, label: str, variable: tk.StringVar) -> ttk.Entry:
        ttk.Label(master, text=label).grid(row=column, column=0, sticky="w", pady=2)
        entry = ttk.Entry(master, textvariable=variable)
        entry.grid(row=column, column=1, sticky="we", pady=2)
        return entry

    def _idle_status(self) -> str:
        if isinstance(self.permissions, windows_permissions.Access):
            if self.permissions.value:
                return self.permissions.value
        elif self.permissions and self.permissions.missing:
            if not self.permissions.accessibility:
                return "读取和应用需要「辅助功能」权限。点右上角「检查权限」查看设置方法。"
            return "全局快捷键暂不可用，仍可点击「读取当前选中」。"
        hotkey = self.config.get("hotkey") or "ctrl+alt+a"
        shortcut = "Control+Option+A" if sys.platform == "darwin" and hotkey == "ctrl+alt+a" else hotkey
        return f"快捷键 {shortcut} 。应用只修改编辑器本地数据，不会发布。"

    def _update_guide(self):
        if "mock" in (self.config.get("model"), self.config.get("api_key")):
            text = "离线示例模式：仅供试用，不会调用 AI。正式使用请修改「AI 设置」。"
        elif self.permissions in (windows_permissions.Access.BLOCKED, windows_permissions.Access.UNKNOWN):
            text = "暂时无法操作编辑器，请点右侧「检查权限」查看解决方法。"
        elif isinstance(self.permissions, macos_permissions.Permissions) and self.permissions.missing:
            text = "请检查「" + "、".join(self.permissions.missing) + "」权限。授权后如未生效，请退出并重新打开助手。"
        elif not self.config.get("api_key"):
            text = "首次使用请点击右侧「AI 设置」，填写密钥或试用离线示例。"
        else:
            text = "在 Google Ads Editor 中选中广告或素材资源组，按快捷键读取，核对文案后再应用。"
        self.guide.configure(text=text)

    def start_permission_check(self):
        if sys.platform in ("darwin", "win32"):
            # 从系统设置或编辑器切回来时静默复查，避免每次切换窗口都弹窗。
            self.root.bind("<FocusIn>", self._on_focus, add="+")
        self.check_permissions(startup=True)

    def _on_focus(self, event):
        if event.widget is self.root:
            self._refresh_permissions()

    def _refresh_permissions(self):
        state = windows_permissions.check_permissions() if sys.platform == "win32" else macos_permissions.check_permissions()
        if self.permissions != state:
            self.permissions = state
            self._update_guide()
            if not self._busy:
                self.status_var.set(self._idle_status())
            if self.sync_hotkey:
                # Windows 可以先启动助手再打开编辑器，快捷键触发时会重新检查目标窗口。
                self.sync_hotkey(isinstance(state, windows_permissions.Access) or not state.missing)
        return state

    def check_permissions(self, startup=False):
        state = self._refresh_permissions()
        if isinstance(state, windows_permissions.Access):
            if state != windows_permissions.Access.READY:
                if not startup or state != windows_permissions.Access.WAITING:
                    self._guide_windows_permissions(state)
                return
        elif state.missing:
            self._guide_permissions(state)
            return
        if not startup:
            self.status_var.set("权限检查通过。" + self._idle_status())
            self._prompt("检查权限", "权限已配置成功。\n请在 Google Ads Editor 中选中广告或素材资源组，\n然后点击「读取当前选中」。", [("知道了", True)])

    def _guide_windows_permissions(self, state):
        if state == windows_permissions.Access.WAITING:
            self._prompt("等待打开编辑器", state.value + "\n这不表示权限不足。打开账户后也可点「检查权限」。", [("知道了", True)])
            return
        if state == windows_permissions.Access.UNKNOWN:
            self._prompt("暂时无法检查 Windows 权限", state.value + "\n如仍无法检查，请联系电脑管理员。", [("知道了", True)])
            return
        message = (
            "Google Ads Editor 的运行权限高于助手，\nWindows 会阻止助手发送复制和粘贴按键。\n\n"
            "请保存工作并退出编辑器，再双击正常打开，\n不要选择「以管理员身份运行」。\n\n"
            "若每次都以管理员身份启动，请在编辑器属性的\n「兼容性」中检查「以管理员身份运行此程序」。\n"
            "重新打开编辑器后，回到助手会自动复查。"
        )
        choice = self._prompt("检查 Windows 权限", message, [("知道了", False), ("打开编辑器属性", True)])
        if choice and not windows_permissions.open_editor_properties():
            self._prompt("请手动打开编辑器属性", "右键点击 Google Ads Editor 图标，\n选择「属性 → 兼容性」。", [("知道了", True)])

    def _guide_permissions(self, state):
        target = "Google Ads 文案助手" if getattr(sys, "frozen", False) else "运行助手的终端或 Python"
        lines = []
        if not state.accessibility:
            lines.append("辅助功能：用于复制选中的广告和写回文案。")
        if not state.input_monitoring:
            lines.append("输入监控：用于全局快捷键。")
            if state.accessibility:
                lines.append("也可稍后设置，先点「读取当前选中」。")
        if state.accessibility is None or state.input_monitoring is None:
            lines.append("部分权限无法自动检测，请手动核对。")
        lines.extend([
            "",
            "请在「系统设置 → 隐私与安全性」中打开",
            f"「{target}」的对应开关。",
            "若列表中没有，请点「+」添加。",
            "返回后会自动复查，未生效请重启助手。",
        ])
        buttons = [("稍后设置", None)] + [(f"打开{item}", item) for item in state.missing]
        choice = self._prompt("检查 Mac 权限", "\n".join(lines), buttons)
        if choice and not macos_permissions.open_settings(choice):
            self._prompt("请手动打开系统设置", f"前往「系统设置 → 隐私与安全性 → {choice}」，\n允许「{target}」。",
                         [("知道了", True)])

    def _can_control_editor(self):
        state = self._refresh_permissions()
        if isinstance(state, windows_permissions.Access):
            if state == windows_permissions.Access.READY:
                return True
            self._guide_windows_permissions(state)
            return False
        if not state.accessibility:
            self._guide_permissions(state)
            return False
        return True

    def open_settings(self):
        if self._busy:
            self.status_var.set("操作完成后再修改 AI 设置。")
            return
        if AISettings(self.root, self.config).result:
            self._update_guide()
            self.status_var.set("设置已保存。" + self._idle_status())
            return True

    def show_capture(self, contexts: list[AdContext], error: str, autogenerate: bool) -> None:
        if error:
            self.status_var.set(error)
            self._prompt("没有读到广告", error, [("知道了", True)])
            return
        self.bring_front()
        self.set_contexts(contexts)
        self.status_var.set(f"已读取 {len(contexts)} 条。请核对目标账号、系列和广告组名称，再生成或选择文案。")
        if autogenerate and (self.config.get("api_key") or "").strip():
            self.generate()

    def bring_front(self) -> None:
        _show_window(self.root)

    def set_contexts(self, contexts: list[AdContext]) -> None:
        self.contexts = contexts or [AdContext()]
        labels = [self._context_label(item, index) for index, item in enumerate(self.contexts)]
        self.target_box.configure(values=labels)
        self.target_var.set(labels[0])
        self._show_context(self.contexts[0])

    def read_selection(self, autogenerate=False) -> None:
        if autogenerate and (self._busy or self.root.tk.call("grab", "current", self.root)):
            return
        if not self._can_control_editor():
            return
        self._run_worker(self.service.read_selection, lambda items: self.show_capture(items, "", autogenerate),
                         "正在读取编辑器里选中的广告…")

    def generate(self) -> None:
        if not self.config.get("api_key") and self.config.get("model") != "mock":
            if not self.open_settings():
                return
        ctx = self._context_from_form()
        kind = ctx.kind
        if kind == AdKind.UNKNOWN:
            self._prompt("请选择类型", "请先选择自适应搜索广告或 PMax 素材资源组。", [("知道了", True)])
            return
        self._run_worker(lambda: self.service.generate(ctx, kind), self._on_generated, "正在生成短标题、长标题和广告描述…")

    def apply_changes(self) -> None:
        if self._busy:
            self.status_var.set("上一个操作还没结束，请稍候再点应用。")
            return
        if not self._can_control_editor():
            return
        self.status_var.set("正在检查勾选的文案…")
        ctx = self._context_from_form()
        try:
            if sys.platform == "win32" and not ctx.account_id:
                self.scroll.canvas.yview_moveto(0)
                self.account_entry.focus_set()
                raise ApplyError("未读到账号 ID。请在「当前广告」中填写目标广告账号的 10 位客户 ID，不要填经理账号 ID。")
            plan = self.service.plan(
                ctx,
                self.headlines.checked_texts(),
                self.long_headlines.checked_texts(),
                self.descriptions.checked_texts(),
                self.mode_var.get(),
                ctx.kind,
                False,
            )
        except ApplyError as exc:
            self.status_var.set(str(exc))
            self._prompt("无法应用", str(exc), [("知道了", True)])
            return
        if sys.platform == "win32":
            note = "请核对上方账号 ID。导入后请在编辑器检查结果并手动保留本次建议。"
        elif plan.kind == AdKind.PMAX and sys.platform == "darwin":
            note = "将直接修改右侧已选中的素材资源组，不使用「粘贴文字」，不处理其他建议。"
        else:
            note = "若需要文本导入，请先在编辑器处理其他待审核的建议。"
        confirmed = self._prompt(
            "确认应用",
            plan.summary + "\n\n这只会修改 Google Ads Editor 里的本地数据，不会发布到 Google。\n\n" + note,
            [("取消", False), ("应用", True)],
        )
        if not confirmed:
            self.status_var.set("已取消应用。")
            return
        self._run_worker(
            lambda: self.service.execute_plan(ctx, plan, "editor", True),
            self._on_applied,
            "正在把改动贴进编辑器，这几秒先不要点编辑器…",
        )

    def _run_worker(self, work, done, status: str) -> None:
        if self._busy:
            self.status_var.set("上一个操作还没结束，请稍候。")
            return
        self._busy = True
        self.apply_button.state(["disabled"])
        self.status_var.set(status)

        def runner():
            try:
                result = work()
                error = ""
            except Exception as exc:  # 界面要接住编辑器、网络和校验错误。
                result = None
                error = str(exc)
                logging.getLogger("ads_assistant").info("操作失败：%s", exc)
            self.root.after(0, lambda: self._finish_worker(done, result, error))

        threading.Thread(target=runner, daemon=True).start()

    def _finish_worker(self, done, result, error: str) -> None:
        self._busy = False
        self.apply_button.state(["!disabled"])
        if error:
            self.status_var.set(error)
            self._prompt("操作没有完成", error, [("知道了", True)])
            return
        done(result)

    def _on_generated(self, generated) -> None:
        kind = self._selected_kind()
        limits = LIMITS[kind]
        self.headlines.set_items(generated.headlines, min(5, len(generated.headlines)))
        long_checked = 0 if kind == AdKind.RSA else min(1, len(generated.long_headlines))
        self.long_headlines.set_items(generated.long_headlines, long_checked)
        self.descriptions.set_items(generated.descriptions, min(max(limits["description"].min_count, 2), len(generated.descriptions)))
        self._refresh_limits()
        extra = " ".join(generated.warnings)
        self.status_var.set(("已生成候选。" + extra).strip())
        self.scroll.show_section(self.headlines.frame)

    def _on_applied(self, outcome) -> None:
        self.status_var.set(outcome.message)
        title = "请核对导入结果" if outcome.pending_review else "已写入本地"
        self._prompt(title, outcome.message, [("知道了", True)])

    def _prompt(self, title: str, message: str, buttons: list[tuple[str, object]]):
        """用贴在主窗口上的对话框，避免 macOS 把系统弹窗藏到主窗口后面。"""
        # 后台操作可能在下拉列表打开时弹出提示。先收起列表，再交接鼠标抓取。
        tk_app = self.root.tk
        grab = tk_app.call("grab", "current", self.root)
        if grab and tk_app.call("winfo", "class", grab) == "ComboboxPopdown":
            tk_app.call("ttk::combobox::Unpost", tk_app.call("winfo", "parent", grab))
        self.bring_front()
        dialog = tk.Toplevel(self.root)
        dialog.withdraw()
        dialog.title(title)
        dialog.transient(self.root)
        dialog.resizable(False, False)
        dialog.columnconfigure(0, weight=1)
        dialog.rowconfigure(0, weight=1)
        body = ttk.Frame(dialog)
        body.grid(row=0, column=0, padx=16, pady=(16, 8), sticky="nsew")
        text = _read_only_text(body, width=54, height=max(4, min(14, message.count("\n") + 3)),
                               font=(font_family(), 13), background=dialog.cget("background"))
        _set_text(text, message)
        result: dict[str, object] = {"value": None}
        row = ttk.Frame(dialog)
        row.grid(row=1, column=0, pady=(0, 16))

        def close(value: object) -> None:
            if result.get("done"):
                return
            result["done"] = True
            result["value"] = value
            try:
                dialog.grab_release()
            except tk.TclError:
                pass
            try:
                dialog.destroy()
            except tk.TclError:
                pass

        for label, value in buttons:
            ttk.Button(row, text=label, command=lambda chosen=value: close(chosen)).pack(side="left", padx=6)
        dialog.protocol("WM_DELETE_WINDOW", lambda: close(None))
        dialog.update_idletasks()
        parent_x = self.root.winfo_rootx()
        parent_y = self.root.winfo_rooty()
        parent_w = self.root.winfo_width()
        parent_h = self.root.winfo_height()
        width = min(parent_w, dialog.winfo_reqwidth())
        height = min(parent_h - 32, dialog.winfo_reqheight())
        dialog.geometry(f"{width}x{height}+{parent_x + (parent_w - width) // 2}+{parent_y + (parent_h - height) // 3}")
        # 显示后再接管点击，不抢占仍在处理的主窗口鼠标事件。
        dialog.deiconify()
        dialog.wait_visibility()
        dialog.grab_set()
        dialog.focus_set()
        self.root.wait_window(dialog)
        return result["value"]

    def _select_context_by_label(self) -> None:
        label = self.target_var.get()
        for index, ctx in enumerate(self.contexts):
            if self._context_label(ctx, index) == label:
                self._show_context(ctx)
                return

    def _show_context(self, ctx: AdContext) -> None:
        self.context = ctx
        self.account_var.set(ctx.account_id)
        if sys.platform == "win32":
            self.account_entry.configure(state="readonly" if ctx.account_id else "normal")
        self.campaign_var.set(ctx.campaign)
        self.ad_group_var.set(ctx.ad_group)
        self.asset_group_var.set(ctx.asset_group)
        if ctx.kind in {AdKind.RSA, AdKind.PMAX}:
            self.kind_var.set(_label_of(ctx.kind))
        _set_text(self.current_text, ctx.summary_text())
        self.headlines.set_items([], 0)
        self.long_headlines.set_items([], 0)
        self.descriptions.set_items([], 0)
        self._refresh_limits()
        self.scroll.canvas.yview_moveto(0)

    def _context_from_form(self) -> AdContext:
        ctx = AdContext(**{**self.context.__dict__})
        ctx.account_id = self.account_var.get().strip()
        ctx.campaign = self.campaign_var.get().strip()
        ctx.ad_group = self.ad_group_var.get().strip()
        ctx.asset_group = self.asset_group_var.get().strip()
        ctx.kind = self._selected_kind()
        return ctx

    def _selected_kind(self) -> AdKind:
        for label, kind in _KIND_OPTIONS:
            if self.kind_var.get() == label:
                return kind
        return AdKind.UNKNOWN

    def _refresh_limits(self) -> None:
        kind = self._selected_kind()
        limits = LIMITS[kind]
        self.headlines.frame.configure(text=f"短标题候选（最多 {limits['headline'].max_count} 条，每条 {limits['headline'].max_chars} 字）")
        if kind == AdKind.RSA:
            self.long_headlines.frame.configure(text="长标题（自适应搜索广告不使用）")
        else:
            self.long_headlines.frame.configure(
                text=f"长标题候选（最多 {limits['long_headline'].max_count} 条，每条 {limits['long_headline'].max_chars} 字）"
            )
        self.descriptions.frame.configure(
            text=f"广告描述候选（{limits['description'].min_count}-{limits['description'].max_count} 条，每条 {limits['description'].max_chars} 字）"
        )

    def _context_label(self, ctx: AdContext, index: int) -> str:
        target = ctx.asset_group or ctx.ad_group or "未命名"
        account = f"{ctx.account_id} · " if ctx.account_id else ""
        return f"{index + 1}. {account}{ctx.kind.label} · {ctx.campaign or '未填系列'} / {target}"


def _label_of(kind: AdKind) -> str:
    for label, item in _KIND_OPTIONS:
        if item == kind:
            return label
    return _KIND_OPTIONS[0][0]


class _ScrollArea(ttk.Frame):
    def __init__(self, master):
        super().__init__(master)
        self.canvas = tk.Canvas(self, width=1, height=1, highlightthickness=0, background="#ffffff")
        self.inner = ttk.Frame(self.canvas)
        scroll = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        window = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda _event: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda event: self.canvas.itemconfigure(window, width=event.width))
        self._wheel_step = 0
        self._wheel_job = None
        self.canvas.configure(takefocus=False)
        # 只接收主窗口内的事件，动态新增的候选行也能滚动，不干扰弹窗。
        master.bind("<MouseWheel>", self._on_mousewheel, add="+")
        master.bind("<FocusIn>", self._show_focused, add="+")

    def show_section(self, section):
        # 等候选行的尺寸和滚动范围更新后再定位。
        self.update_idletasks()
        self.canvas.yview_moveto(section.winfo_y() / self.inner.winfo_height())

    def _show_focused(self, event):
        # 用 Tab 切换到屏幕外的输入框时，将其滚到可见范围。
        widget = event.widget
        if not str(widget).startswith(f"{self.inner}.") or isinstance(widget, (ttk.Frame, ttk.LabelFrame)):
            return
        top = widget.winfo_rooty() - self.canvas.winfo_rooty()
        bottom = top + widget.winfo_height() - self.canvas.winfo_height()
        offset = min(0, top) or max(0, bottom)
        if offset:
            self.canvas.yview_moveto((self.canvas.canvasy(0) + offset) / self.inner.winfo_height())

    def _on_mousewheel(self, event):
        if event.state & 0x100 or not event.delta:
            return
        hovered = self.winfo_containing(event.x_root, event.y_root)
        if not str(hovered).startswith(f"{self}.") or isinstance(hovered, ttk.Combobox):
            return
        if isinstance(hovered, tk.Text) and hovered.yview() != (0.0, 1.0):
            return
        step = -1 * int(event.delta / 120) if abs(event.delta) >= 120 else (-1 if event.delta > 0 else 1)
        self._wheel_step += step
        if self._wheel_job is None:
            self._wheel_job = self.after(16, self._flush_wheel)

    def _flush_wheel(self) -> None:
        self._wheel_job = None
        step = self._wheel_step
        self._wheel_step = 0
        if step:
            self.canvas.yview_scroll(step, "units")
