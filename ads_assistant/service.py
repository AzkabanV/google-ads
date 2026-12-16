"""把读取、生成和写回串起来。界面不直接操作系统。"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

from ads_assistant.ai_client import generate_copy
from ads_assistant.apply_plan import build_plan
from ads_assistant.config import config_dir
from ads_assistant.editor_db import EditorDatabase
from ads_assistant.editor_locator import find_account_databases
from ads_assistant.models import AdContext, AdKind, ApplyError, ApplyOutcome, ApplyPlan
from ads_assistant.parse import parse_clipboard
from ads_assistant.session import EditorSession
from ads_assistant.textutil import normalize_account_id


class AssistantService:
    def __init__(self, config: dict, session: EditorSession | None = None, output_dir: Path | None = None):
        self.config = config
        self.session = session or EditorSession()
        self.output_dir = output_dir or config_dir()

    def databases(self) -> list[Path]:
        return find_account_databases(preferred=self.config.get("account_db") or "")

    def read_selection(self) -> list[AdContext]:
        previous = self.session.get_clipboard()
        copied = previous
        try:
            if not self.session.focus():
                raise ApplyError("找不到正在运行的 Google Ads Editor。请先打开编辑器并进入账户。")
            self.session.wait(float(self.config.get("key_delay_sec") or 0.45))
            if not self.session.is_front():
                if sys.platform == "win32":
                    raise ApplyError("无法切到 Google Ads Editor。请点「检查权限」，再切回编辑器选中广告，按快捷键读取。")
                raise ApplyError(
                    "无法把 Google Ads Editor 切到前台。macOS 请到「系统设置 → 隐私与安全性 → 辅助功能」允许 Google Ads 文案助手（源码运行时允许终端或 Python）。"
                )
            self.session.send_copy()
            self.session.wait(0.35)
            copied = self.session.get_clipboard()
            if copied == previous:
                # 编辑器有时不会在第一次读取前把行放进剪贴板。
                self.session.wait(0.4)
                copied = self.session.get_clipboard()
        finally:
            # 读取只用一次剪贴板，随后把用户原来的内容放回去。
            if copied != previous:
                self.session.set_clipboard(previous)
        if copied == previous:
            raise ApplyError("没有复制到广告内容。请先在编辑器里点选广告或素材资源组那一行。")
        contexts = parse_clipboard(copied)
        if not contexts:
            raise ApplyError("编辑器复制出来的内容无法识别。可以连同英文表头一起复制后再试。")
        for ctx in contexts:
            # 多选时不要把其他行的账号和文案作为当前广告的生成素材。
            if len(contexts) == 1 and not ctx.account_id:
                ctx.raw_text = copied
        contexts = [self._enrich(ctx) for ctx in contexts]
        # 剪贴板和本地库可能缺少右侧尚未同步的文案；单选 PMax 时以当前编辑区为准。
        read_group = getattr(self.session, "read_open_asset_group", None)
        if len(contexts) == 1 and contexts[0].kind == AdKind.PMAX and callable(read_group):
            try:
                contexts[0] = read_group(contexts[0])
            except ApplyError:
                pass
        return contexts

    def list_library(self, limit: int = 300) -> list[AdContext]:
        items: list[AdContext] = []
        for path in self.databases():
            items.extend(EditorDatabase(path).list_contexts(limit=limit))
            if len(items) >= limit:
                break
        return items[:limit]

    def generate(self, ctx: AdContext, kind: AdKind):
        return generate_copy(self.config, ctx, kind)

    def plan(
        self,
        ctx: AdContext,
        chosen_headlines: list[str],
        chosen_long_headlines: list[str],
        chosen_descriptions: list[str],
        mode: str,
        kind: AdKind,
        allow_create: bool,
    ) -> ApplyPlan:
        return build_plan(
            ctx,
            chosen_headlines,
            chosen_long_headlines,
            chosen_descriptions,
            mode,
            kind,
            allow_create,
        )

    def apply(
        self,
        ctx: AdContext,
        chosen_headlines: list[str],
        chosen_long_headlines: list[str],
        chosen_descriptions: list[str],
        mode: str,
        kind: AdKind,
        method: str,
        allow_create: bool,
        auto_keep: bool,
    ) -> ApplyOutcome:
        plan = self.plan(
            ctx,
            chosen_headlines,
            chosen_long_headlines,
            chosen_descriptions,
            mode,
            kind,
            allow_create,
        )
        return self.execute_plan(ctx, plan, method, auto_keep)

    def execute_plan(self, ctx: AdContext, plan: ApplyPlan, method: str, auto_keep: bool) -> ApplyOutcome:
        if sys.platform == "win32" and method in {"editor", "clipboard"}:
            if not plan.account_id or plan.account_id != normalize_account_id(ctx.account_id):
                raise ApplyError("无法确认目标账号，请在「当前广告」中填写或核对 10 位账号 ID 后再应用。")
            if ctx.db_path and EditorDatabase(Path(ctx.db_path)).account_id not in ("", plan.account_id):
                raise ApplyError("账号 ID 与补全文案的本地账号不一致，请在目标账号中重新读取。")
        tsv_path = self._save_tsv(plan.tsv)
        if method == "clipboard":
            self.session.set_clipboard(plan.tsv)
            shortcut = "Cmd+Shift+I" if sys.platform == "darwin" else "Ctrl+Shift+I"
            return ApplyOutcome(
                True,
                f"导入文本已放上剪贴板，并保存到 {tsv_path}。在编辑器中按 {shortcut}，粘贴后确认。助手不会发布。",
                str(tsv_path),
            )
        if method == "sqlite":
            return self._apply_sqlite(ctx, plan, tsv_path)
        if method != "editor":
            raise ApplyError("未知的写回方式。")
        direct = self._push_to_editor(ctx, plan, auto_keep)
        if direct:
            target = "素材资源组" if plan.kind == AdKind.PMAX else "广告"
            return ApplyOutcome(
                True,
                f"已直接修改编辑器中选中的{target}，没有新建。改动还在本地，没有发布。{plan.summary}",
                str(tsv_path),
            )
        if sys.platform == "win32":
            return ApplyOutcome(
                False,
                "已发送导入请求，尚未确认写入。请回到 Google Ads Editor 查看错误或提示，"
                "核对账号和改动后再手动保留建议。助手没有自动保留或发布。\n" + plan.summary,
                str(tsv_path),
                pending_review=True,
            )
        kept = "并已发送「保留建议更改」。" if auto_keep else "请在编辑器里查看建议后自行保留。"
        return ApplyOutcome(
            True,
            f"已向 Google Ads Editor 发送导入请求。{kept}请核对导入结果，助手没有发布。{plan.summary}",
            str(tsv_path),
            pending_review=True,
        )

    def open_editor(self) -> str:
        try:
            return self.session.open_app()
        except FileNotFoundError as exc:
            raise ApplyError(str(exc)) from exc

    def _enrich(self, ctx: AdContext) -> AdContext:
        candidate = None
        # Windows 多账号视图中不能按数据库的修改时间选择目标账号。
        resolve_account = sys.platform == "win32" and not ctx.account_id
        for path in self.databases():
            database = EditorDatabase(path)
            try:
                enriched = database.enrich(ctx, match_account=resolve_account)
            except (OSError, sqlite3.Error):
                if resolve_account:
                    return ctx
                continue
            if not enriched.table:
                continue
            if not resolve_account:
                return enriched
            if candidate is not None:
                return ctx
            candidate = enriched
        return candidate or ctx

    def _apply_sqlite(self, ctx: AdContext, plan: ApplyPlan, tsv_path: Path) -> ApplyOutcome:
        if self.session.is_running():
            raise ApplyError("编辑器正打开着。这时写数据库会被编辑器稍后保存的内容覆盖。请改用「写回编辑器」，或先完全退出编辑器。")
        if not ctx.db_path:
            databases = self.databases()
            if len(databases) == 1:
                ctx.db_path = str(databases[0])
            elif not databases:
                raise ApplyError("没有找到编辑器账户库，无法直接写本地数据。")
            else:
                raise ApplyError("找到多个账户库。请在设置里填写 account_db，指向要修改的 ape_账号.db。")
        result = EditorDatabase(Path(ctx.db_path)).apply_lists(
            ctx, plan.headlines, plan.long_headlines, plan.descriptions
        )
        return ApplyOutcome(
            True,
            f"已写入本地库 {result.table}，备份在 {result.backup_path}。请打开编辑器检查后再决定是否发布。",
            str(tsv_path),
            result.backup_path,
        )

    def _push_to_editor(self, ctx: AdContext, plan: ApplyPlan, auto_keep: bool) -> bool:
        if not self.session.is_running():
            raise ApplyError("Google Ads Editor 没有在运行。请先打开账户。")
        if not self.session.focus():
            raise ApplyError("无法切换到 Google Ads Editor。")
        self.session.wait(float(self.config.get("key_delay_sec") or 0.45))
        if not self.session.is_front():
            raise ApplyError("编辑器不在前台，已取消按键，避免把导入文本粘到别的程序。")
        if plan.kind == AdKind.PMAX:
            fill_group = getattr(self.session, "fill_open_asset_group", None)
            if callable(fill_group) and fill_group(ctx, plan):
                return True
            if sys.platform == "darwin":
                raise ApplyError("无法直接修改选中的 PMax 素材资源组，已停止，未尝试导入或新建。")
        else:
            filler = getattr(self.session, "fill_open_ad", None)
            if callable(filler):
                filled = filler(plan.headlines, plan.long_headlines, plan.descriptions)
                if filled == "OK":
                    return True
                if filled.startswith("MISSING") or filled.startswith("MISMATCH"):
                    raise ApplyError("编辑器里打开了广告，但有的标题或描述没有写进去。请确认右侧编辑区停在原来那条广告上，然后重试。")
        menu_state = getattr(self.session, "paste_text_menu_state", lambda: "missing")()
        if menu_state == "disabled":
            raise ApplyError(
                "编辑器的「粘贴文字」不可用，未执行导入。请在编辑器查看是否有待审核的建议更改，"
                "只处理你确认要保留或拒绝的项目。"
            )
        before = self.session.snapshot_windows()
        self.session.send_import_from_text()
        # 导入窗口没出现就粘贴的话，快捷键会落在广告列表上，编辑器会把选中的广告再复制一条。
        dialog = self.session.wait_for_new_window(before, 2.5)
        if not dialog:
            raise ApplyError("没有打开“从文本导入”窗口，已取消粘贴，避免把当前广告复制成一条新广告。请点选广告，让右侧标题框出现后再试。")
        self.session.focus_window(dialog)
        self.session.wait(0.15)
        if not self.session.is_front(dialog["id"]):
            raise ApplyError("导入窗口已不在前台，取消粘贴。")
        # 只有确认导入窗口出现后才换剪贴板，失败时不覆盖用户原内容。
        self.session.set_clipboard(plan.tsv)
        self.session.send_paste()
        self.session.wait(0.25)
        if not self.session.is_front(dialog["id"]):
            raise ApplyError("导入窗口已不在前台，未发送确认按键。请检查导入窗口。")
        self.session.send_confirm()
        if sys.platform == "win32":
            # 确认按键只会开始校验，不能据此断言导入成功或保留其他待审建议。
            result = self.session.wait_for_new_window(before | {dialog["id"]}, 3.0)
            title = (result or {}).get("title", "").casefold()
            if any(label in title for label in ("检查导入设置", "check import settings", "review import settings")):
                raise ApplyError(
                    "编辑器停在「检查导入设置」，尚未确认写入。请查看其中的错误和警告，"
                    "核对 Account ID 列与目标账号。助手没有自动保留或发布。"
                )
        elif auto_keep:
            self.session.wait(float(self.config.get("after_import_delay_sec") or 1.3))
            if self.session.is_front():
                self.session.send_accept_proposals()
        return False

    def _save_tsv(self, tsv: str) -> Path:
        self.output_dir.mkdir(parents=True, exist_ok=True)
        path = self.output_dir / "last_import.tsv"
        path.write_text(tsv, encoding="utf-8")
        return path
