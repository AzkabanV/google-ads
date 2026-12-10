"""运营人员使用的桌面窗口。"""

from __future__ import annotations

import logging
import sys
import threading
import tkinter as tk
from tkinter import ttk

from ads_assistant.models import LIMITS, AdContext, AdKind, ApplyError
from ads_assistant.textutil import char_count


_KIND_OPTIONS = (
    ("自适应搜索广告", AdKind.RSA),
    ("PMax 素材资源组", AdKind.PMAX),
)
_MACOS_MOUSE_FIXES_INSTALLED = False


def font_family() -> str:
    return "PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"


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


class AssistantWindow:
    def __init__(self, root: tk.Tk, service, config: dict, on_config_saved):
        self.root = root
        self.service = service
        self.config = config
        self.on_config_saved = on_config_saved
        self.contexts: list[AdContext] = []
        self.context = AdContext()
        self._busy = False
        self._build()

    def _build(self) -> None:
        self.root.title("Google Ads 文案助手")
        self.root.geometry("1080x820")
        self.root.minsize(860, 640)
        style = ttk.Style()
        if "clam" in style.theme_names():
            style.theme_use("clam")
        base = font_family()
        self.root.option_add("*Font", (base, 12))

        bar = ttk.Frame(self.root, padding=(12, 10, 12, 0))
        bar.pack(fill="x")
        ttk.Label(bar, text="在编辑器中选中广告或素材资源组，按快捷键读取。勾选文案后应用，只改本地数据，不发布。").pack(side="left")

        identity = ttk.LabelFrame(self.root, text="当前广告", padding=10)
        identity.pack(fill="x", padx=12, pady=8)
        grid = ttk.Frame(identity)
        grid.pack(fill="x")
        self.campaign_var = tk.StringVar()
        self.ad_group_var = tk.StringVar()
        self.asset_group_var = tk.StringVar()
        self.kind_var = tk.StringVar(value=_KIND_OPTIONS[1][0])
        self.target_var = tk.StringVar()
        self._field(grid, 0, "广告系列", self.campaign_var)
        self._field(grid, 1, "广告组", self.ad_group_var)
        self._field(grid, 2, "素材资源组", self.asset_group_var)
        ttk.Label(grid, text="类型").grid(row=0, column=2, sticky="w", padx=(16, 4))
        kind_box = ttk.Combobox(grid, textvariable=self.kind_var, state="readonly", width=22, values=[label for label, _kind in _KIND_OPTIONS])
        kind_box.grid(row=0, column=3, sticky="we")
        kind_box.bind("<<ComboboxSelected>>", lambda _event: self._refresh_limits())
        ttk.Label(grid, text="读取结果").grid(row=1, column=2, sticky="w", padx=(16, 4))
        self.target_box = ttk.Combobox(grid, textvariable=self.target_var, state="readonly")
        self.target_box.grid(row=1, column=3, sticky="we")
        self.target_box.bind("<<ComboboxSelected>>", lambda _event: self._select_context_by_label())
        grid.columnconfigure(1, weight=1)
        grid.columnconfigure(3, weight=1)

        actions = ttk.Frame(identity)
        actions.pack(fill="x", pady=(8, 0))
        ttk.Button(actions, text="读取当前选中", command=self.read_selection).pack(side="left")
        ttk.Button(actions, text="生成文案", command=self.generate).pack(side="right")

        self.current_text = tk.Text(identity, height=7, wrap="word", relief="flat", background="#f6f7f8")
        self.current_text.pack(fill="x", pady=(8, 0))
        self.current_text.configure(state="disabled")

        self.scroll = _ScrollArea(self.root)
        self.scroll.pack(fill="both", expand=True, padx=12, pady=4)
        limits = LIMITS[AdKind.PMAX]
        self.headlines = SuggestionGroup(self.scroll.inner, "短标题候选", limits["headline"].max_chars)
        self.long_headlines = SuggestionGroup(self.scroll.inner, "长标题候选", limits["long_headline"].max_chars)
        self.descriptions = SuggestionGroup(self.scroll.inner, "广告描述候选", limits["description"].max_chars)
        self.headlines.frame.pack(fill="x", pady=4)
        self.long_headlines.frame.pack(fill="x", pady=4)
        self.descriptions.frame.pack(fill="x", pady=4)

        footer = ttk.Frame(self.root, padding=(12, 4, 12, 12))
        footer.pack(fill="x")
        self.mode_var = tk.StringVar(value="append")
        ttk.Radiobutton(footer, text="追加到现有文案", variable=self.mode_var, value="append").grid(row=0, column=0, sticky="w")
        ttk.Radiobutton(footer, text="替换对应文案，保留其余原文", variable=self.mode_var, value="replace").grid(row=0, column=1, sticky="w", padx=12)
        self.apply_button = ttk.Button(footer, text="应用", command=self.apply_changes)
        self.apply_button.grid(row=0, column=3, sticky="e", padx=(12, 0))
        footer.columnconfigure(3, weight=1)

        self.status_var = tk.StringVar(value=self._idle_status())
        ttk.Label(self.root, textvariable=self.status_var, padding=(12, 0, 12, 10), foreground="#333333").pack(fill="x")

    def _field(self, master, column: int, label: str, variable: tk.StringVar) -> None:
        ttk.Label(master, text=label).grid(row=column, column=0, sticky="w", pady=2)
        ttk.Entry(master, textvariable=variable).grid(row=column, column=1, sticky="we", pady=2)

    def _idle_status(self) -> str:
        hotkey = self.config.get("hotkey") or "ctrl+alt+a"
        shortcut = "Control+Option+A" if sys.platform == "darwin" and hotkey == "ctrl+alt+a" else hotkey
        return f"快捷键 {shortcut} 。应用只修改编辑器本地数据，不会发布。"

    def show_capture(self, contexts: list[AdContext], error: str, autogenerate: bool) -> None:
        if error:
            self.status_var.set(error)
            self._prompt("没有读到广告", error, [("知道了", True)])
            return
        self.bring_front()
        self.set_contexts(contexts)
        self.status_var.set(f"已读取 {len(contexts)} 条。请核对系列和广告组名称，再生成或选择文案。")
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

    def read_selection(self) -> None:
        self._run_worker(self.service.read_selection, self._on_read, "正在读取编辑器里选中的广告…")

    def generate(self) -> None:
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
        self.status_var.set("正在检查勾选的文案…")
        ctx = self._context_from_form()
        try:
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
        note = (
            "将直接修改右侧已选中的素材资源组，不使用「粘贴文字」，不处理其他建议。"
            if plan.kind == AdKind.PMAX and sys.platform == "darwin"
            else "若需要文本导入，请先在编辑器处理其他待审核的建议。"
        )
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

    def _on_read(self, contexts) -> None:
        self.show_capture(contexts, "", autogenerate=False)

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

    def _on_applied(self, outcome) -> None:
        self.status_var.set(outcome.message)
        self._prompt("已写入本地", outcome.message, [("知道了", True)])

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
        text = tk.Text(dialog, width=54, height=max(4, min(14, message.count("\n") + 3)), wrap="word", relief="flat", font=(font_family(), 13))
        text.insert("1.0", message)
        text.configure(state="disabled", background=dialog.cget("background"))
        text.pack(padx=16, pady=(16, 8), fill="both")
        result: dict[str, object] = {"value": None}
        row = ttk.Frame(dialog)
        row.pack(pady=(0, 16))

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
        dialog.geometry(f"+{parent_x + max(0, (parent_w - dialog.winfo_reqwidth()) // 2)}+{parent_y + max(0, (parent_h - dialog.winfo_reqheight()) // 3)}")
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
        self.campaign_var.set(ctx.campaign)
        self.ad_group_var.set(ctx.ad_group)
        self.asset_group_var.set(ctx.asset_group)
        if ctx.kind in {AdKind.RSA, AdKind.PMAX}:
            self.kind_var.set(_label_of(ctx.kind))
        self._set_current_text(ctx.summary_text())
        self.headlines.set_items([], 0)
        self.long_headlines.set_items([], 0)
        self.descriptions.set_items([], 0)
        self._refresh_limits()

    def _set_current_text(self, text: str) -> None:
        self.current_text.configure(state="normal")
        self.current_text.delete("1.0", "end")
        self.current_text.insert("1.0", text)
        self.current_text.configure(state="disabled")

    def _context_from_form(self) -> AdContext:
        ctx = AdContext(**{**self.context.__dict__})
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
        return f"{index + 1}. {ctx.kind.label} · {ctx.campaign or '未填系列'} / {target}"


def _label_of(kind: AdKind) -> str:
    for label, item in _KIND_OPTIONS:
        if item == kind:
            return label
    return _KIND_OPTIONS[0][0]


class _ScrollArea(ttk.Frame):
    def __init__(self, master):
        super().__init__(master)
        self.canvas = tk.Canvas(self, highlightthickness=0, background="#ffffff")
        self.inner = ttk.Frame(self.canvas)
        scroll = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scroll.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        window = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda _event: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda event: self.canvas.itemconfigure(window, width=event.width))
        self._wheel_step = 0
        self._wheel_job = None
        self._wheel_unbind_job = None
        self._wheel_armed = False
        self.canvas.configure(takefocus=False)
        if sys.platform == "darwin":
            # 全局滚轮绑定在 macOS 上会把按钮点击吃掉，所以只绑在候选列表内部。
            self._bind_wheel_tree(self.canvas)
            self.inner.bind("<Configure>", lambda _event: self._bind_wheel_tree(self.canvas), add="+")
        else:
            # 只在指针进入候选列表时才挂上全局滚轮，离开后再卸掉。
            for widget in (self, self.canvas, self.inner):
                widget.bind("<Enter>", self._arm_wheel, add="+")
                widget.bind("<Leave>", self._disarm_wheel, add="+")

    def _bind_wheel_tree(self, widget) -> None:
        self._bind_wheel_widget(widget)
        for child in widget.winfo_children():
            self._bind_wheel_tree(child)

    def _bind_wheel_widget(self, widget) -> None:
        if getattr(widget, "_wheel_bound", False):
            return
        widget._wheel_bound = True
        widget.bind("<MouseWheel>", self._on_mousewheel, add="+")

    def _arm_wheel(self, _event=None) -> None:
        if self._wheel_unbind_job is not None:
            self.after_cancel(self._wheel_unbind_job)
            self._wheel_unbind_job = None
        if self._wheel_armed:
            return
        self.canvas.bind_all("<MouseWheel>", self._on_mousewheel)
        self._wheel_armed = True

    def _disarm_wheel(self, _event=None) -> None:
        # 移到子控件上会先离开父控件。等一小会儿再看指针还在不在列表里。
        if self._wheel_unbind_job is not None:
            self.after_cancel(self._wheel_unbind_job)
        self._wheel_unbind_job = self.after(30, self._unbind_wheel_if_outside)

    def _unbind_wheel_if_outside(self) -> None:
        self._wheel_unbind_job = None
        hovered = self.winfo_containing(self.winfo_pointerx(), self.winfo_pointery())
        widget = hovered
        while widget is not None:
            if widget == self:
                return
            widget = getattr(widget, "master", None)
        if self._wheel_armed:
            self.canvas.unbind_all("<MouseWheel>")
            self._wheel_armed = False

    def _on_mousewheel(self, event):
        if event.state & 0x100:
            return
        hovered = self.winfo_containing(self.winfo_pointerx(), self.winfo_pointery())
        if not self._pointer_over_list(hovered):
            return
        step = -1 * int(event.delta / 120) if abs(event.delta) >= 120 else (-1 if event.delta > 0 else 1)
        self._wheel_step += step
        if self._wheel_job is None:
            self._wheel_job = self.after(16, self._flush_wheel)

    def _pointer_over_list(self, widget) -> bool:
        leaf = widget
        inside = False
        while widget is not None:
            if widget == self:
                inside = True
                break
            widget = getattr(widget, "master", None)
        if not inside or leaf is None:
            return False
        try:
            kind = leaf.winfo_class()
        except tk.TclError:
            return False
        # 点在输入框、勾选框或按钮上时不滚动，否则触控板会把控件从光标下挪走。
        if kind in {"TEntry", "Entry", "Text", "TButton", "Button", "TCheckbutton", "Checkbutton", "TCombobox", "TRadiobutton"}:
            return False
        return True

    def _flush_wheel(self) -> None:
        self._wheel_job = None
        step = self._wheel_step
        self._wheel_step = 0
        if step:
            self.canvas.yview_scroll(step, "units")
