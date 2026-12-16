"""读取并更新 Google Ads Editor 的本地 SQLite。

编辑器打开时，账户数据在它自己的内存里，这时不应该写文件。
写文件只在编辑器已关闭、并且能识别标题列时进行，写之前会先备份。
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from ads_assistant.models import AdContext, AdKind, ApplyError
from ads_assistant.textutil import clean_ad_text, normalize_account_id

# 编辑器里广告组的 parentId = 2^34 + 广告组 localId，广告组的 parentId = 2^33 + 广告系列 localId。
_AD_GROUP_PREFIX = 2**34
_CAMPAIGN_PREFIX = 2**33

_HEADLINE = re.compile(r"^(headline|shortheadline)(?:[ _]?(\d+))?$", re.I)
_LONG = re.compile(r"^long[ _]?headline(?:[ _]?(\d+))?$", re.I)
_DESCRIPTION = re.compile(r"^(description|desc)(?:[ _]?(\d+))?$", re.I)


@dataclass
class ColumnBinding:
    name: str
    role: str
    index: int = 1


@dataclass
class TableSchema:
    name: str
    role: str
    columns: list[ColumnBinding] = field(default_factory=list)
    pk: str = "rowid"
    parent_col: str | None = None
    name_col: str | None = None

    def columns_for(self, role: str) -> list[ColumnBinding]:
        return sorted((item for item in self.columns if item.role == role), key=lambda item: item.index)


@dataclass
class DatabaseUpdate:
    backup_path: str
    table: str
    local_id: int
    updated_columns: list[str]


class EditorDatabase:
    def __init__(self, path: Path):
        self.path = Path(path)
        match = re.fullmatch(r"ape_(.+)\.db", self.path.name, re.I)
        self.account_id = normalize_account_id(match.group(1)) if match else ""

    def connect(self, readonly: bool = True) -> sqlite3.Connection:
        if readonly:
            uri = "file:" + quote(self.path.resolve().as_posix(), safe="/:") + "?mode=ro"
            conn = sqlite3.connect(uri, uri=True)
        else:
            conn = sqlite3.connect(str(self.path))
        conn.row_factory = sqlite3.Row
        return conn

    def inspect(self) -> str:
        with self.connect() as conn:
            schemas = _load_schemas(conn)
        lines = [f"数据库：{self.path}"]
        if not schemas:
            lines.append("没有识别到广告或素材资源组表。")
            return "\n".join(lines)
        for schema in schemas:
            cols = ", ".join(f"{item.name}:{item.role}{item.index}" for item in schema.columns) or "（无文案列）"
            lines.append(f"- {schema.name} [{schema.role or '未知'}] 主键 {schema.pk} | {cols}")
        return "\n".join(lines)

    def list_contexts(self, limit: int = 300) -> list[AdContext]:
        with self.connect() as conn:
            schemas = [item for item in _load_schemas(conn) if item.role in {"rsa", "pmax"}]
            contexts: list[AdContext] = []
            for schema in schemas:
                columns = ["rowid"]
                if schema.pk != "rowid":
                    columns.append(_quote(schema.pk))
                else:
                    columns = ["rowid"]
                for binding in schema.columns:
                    columns.append(_quote(binding.name))
                if schema.parent_col:
                    columns.append(_quote(schema.parent_col))
                if schema.name_col and schema.name_col not in {item.name for item in schema.columns}:
                    columns.append(_quote(schema.name_col))
                sql = f"SELECT {', '.join(dict.fromkeys(columns))} FROM {_quote(schema.name)} LIMIT ?"
                for row in conn.execute(sql, (limit,)):
                    contexts.append(self._context_from_row(conn, schema, row))
                    if len(contexts) >= limit:
                        return contexts
            return contexts

    def enrich(self, ctx: AdContext, *, match_account: bool = False) -> AdContext:
        """用本地库里的完整标题和描述补全剪贴板读到的半行数据。"""
        if ctx.account_id and (not self.account_id or normalize_account_id(ctx.account_id) != self.account_id):
            return ctx
        clues = _clues(ctx)
        if not clues:
            return ctx
        with self.connect() as conn:
            schemas = [item for item in _load_schemas(conn) if item.role in {"rsa", "pmax"}]
            best: tuple[int, AdContext] | None = None
            for schema in schemas:
                for clue in clues[:12]:
                    for row in _rows_matching(conn, schema, clue):
                        found = self._context_from_row(conn, schema, row)
                        if ctx.kind != AdKind.UNKNOWN and found.kind != ctx.kind:
                            continue
                        if any(original and original != actual for original, actual in (
                            (ctx.campaign, found.campaign),
                            (ctx.asset_group, found.asset_group),
                            (ctx.ad_group, found.ad_group),
                        )):
                            continue
                        # 同名组下可能有多条广告，不能用另一条的文案覆盖在编辑器中读到的原文。
                        if (match_account or ctx.account_id) and any(
                            copied and stored and copied != stored[:len(copied)]
                            for copied, stored in (
                                (ctx.headlines, found.headlines),
                                (ctx.long_headlines, found.long_headlines),
                                (ctx.descriptions, found.descriptions),
                            )
                        ):
                            continue
                        score = _match_score(ctx, found, clue)
                        if best is None or score > best[0]:
                            best = (score, found)
                        if score >= 12:
                            return _merge_context(ctx, found, match_account)
            if best and best[0] >= 4:
                return _merge_context(ctx, best[1], match_account)
        return ctx

    def apply_lists(self, ctx: AdContext, headlines: list[str], long_headlines: list[str], descriptions: list[str]) -> DatabaseUpdate:
        if not ctx.table or ctx.local_id is None:
            ctx = self.enrich(ctx)
        if not ctx.table or ctx.local_id is None:
            raise ApplyError("本地库里没有对上这条广告，已停止写入。")
        backup = _backup(self.path)
        with self.connect(readonly=False) as conn:
            schema = next((item for item in _load_schemas(conn) if item.name == ctx.table), None)
            if schema is None:
                raise ApplyError(f"找不到表 {ctx.table}，已停止写入。备份在 {backup}")
            assignments = _assignments(conn, schema, ctx.local_id, headlines, long_headlines, descriptions)
            if not assignments:
                raise ApplyError("文案和库里的现有内容一样，没有写入。")
            sets = ", ".join(f"{_quote(name)} = ?" for name in assignments)
            pk = schema.pk
            sql = f"UPDATE {_quote(schema.name)} SET {sets} WHERE {_quote(pk)} = ?"
            values = list(assignments.values()) + [ctx.local_id]
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(sql, values)
                conn.commit()
            except sqlite3.Error as exc:
                conn.rollback()
                raise ApplyError(f"写入本地库失败：{exc}。备份在 {backup}") from exc
        return DatabaseUpdate(str(backup), schema.name, int(ctx.local_id), list(assignments))

    def _context_from_row(self, conn: sqlite3.Connection, schema: TableSchema, row: sqlite3.Row) -> AdContext:
        kind = AdKind.RSA if schema.role == "rsa" else AdKind.PMAX if schema.role == "pmax" else AdKind.UNKNOWN
        ctx = AdContext(kind=kind, source="database", db_path=str(self.path), table=schema.name, account_id=self.account_id)
        ctx.local_id = _pk_value(row, schema.pk)
        ctx.headlines = _read_field(row, schema, "headline")
        ctx.long_headlines = _read_field(row, schema, "long_headline")
        ctx.descriptions = _read_field(row, schema, "description")
        ctx.final_url = _first_text(row, schema, "final_url")
        if schema.role == "pmax":
            ctx.asset_group = _first_text(row, schema, "asset_group") or _named(row, schema.name_col)
        elif schema.role == "rsa":
            ctx.ad_group = _first_text(row, schema, "ad_group")
        ctx.campaign = _first_text(row, schema, "campaign")
        parent = _parent_id(row, schema)
        if parent is not None:
            _fill_parents(conn, ctx, parent)
        return ctx


def decode_parent(parent_id: int) -> tuple[str, int] | None:
    if parent_id >= _AD_GROUP_PREFIX:
        return "ad_group", parent_id - _AD_GROUP_PREFIX
    if parent_id >= _CAMPAIGN_PREFIX:
        return "campaign", parent_id - _CAMPAIGN_PREFIX
    return None


def classify_column(name: str) -> ColumnBinding | None:
    compact = re.sub(r"[^A-Za-z0-9]", "", name).lower()
    spaced = re.sub(r"[\s_]+", " ", name).strip().lower()
    if spaced in {"campaign", "campaign name"} or compact in {"campaign", "campaignname"}:
        return ColumnBinding(name, "campaign")
    if spaced in {"ad group", "ad group name"} or compact in {"adgroup", "adgroupname"}:
        return ColumnBinding(name, "ad_group")
    if spaced in {"asset group", "asset group name"} or compact in {"assetgroup", "assetgroupname"}:
        return ColumnBinding(name, "asset_group")
    if compact in {"finalurl", "finalurls"}:
        return ColumnBinding(name, "final_url")
    if compact in {"headlines", "shortheadlines"}:
        return ColumnBinding(name, "headlines_json", 0)
    if compact in {"longheadlines"}:
        return ColumnBinding(name, "long_headlines_json", 0)
    if compact in {"descriptions"}:
        return ColumnBinding(name, "descriptions_json", 0)
    long_match = _LONG.match(compact)
    if long_match:
        return ColumnBinding(name, "long_headline", int(long_match.group(1) or 1))
    # 长标题必须先于短标题判断，否则 longheadline1 会被收成 headline。
    headline_match = _HEADLINE.match(compact)
    if headline_match:
        return ColumnBinding(name, "headline", int(headline_match.group(2) or 1))
    description_match = _DESCRIPTION.match(compact)
    if description_match:
        return ColumnBinding(name, "description", int(description_match.group(2) or 1))
    return None


def table_role(name: str, columns: list[ColumnBinding]) -> str:
    """表名优先，列内容用来兜底。避免把广告系列表误当成素材资源组。"""
    compact = re.sub(r"[^a-z0-9]", "", name.lower())
    roles = {item.role for item in columns}
    if compact in {"campaign", "campaigns"}:
        return "campaign"
    if compact in {"adgroup", "adgroups"}:
        return "ad_group"
    if "responsivesearch" in compact or compact in {"rsa", "responsivesearchad"}:
        return "rsa"
    if "assetgroup" in compact:
        return "pmax"
    if "long_headline" in roles or "long_headlines_json" in roles:
        return "pmax"
    if {"headline", "headlines_json", "description", "descriptions_json"} & roles:
        return "rsa"
    return ""


def _load_schemas(conn: sqlite3.Connection) -> list[TableSchema]:
    tables = [
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")
    ]
    schemas: list[TableSchema] = []
    for table in tables:
        info = list(conn.execute(f"PRAGMA table_info({_quote(table)})"))
        names = [item[1] for item in info]
        bindings = []
        for name in names:
            binding = classify_column(name)
            if binding:
                bindings.append(binding)
        role = table_role(table, bindings)
        if role not in {"rsa", "pmax", "campaign", "ad_group"} and not bindings:
            continue
        if role == "" and not any(item.role.startswith("headline") or item.role.startswith("description") or item.role.startswith("long") for item in bindings):
            continue
        schema = TableSchema(name=table, role=role or table_role(table, bindings), columns=bindings)
        schema.pk = _pick(names, ("localid", "id")) or "rowid"
        schema.parent_col = _pick(names, ("parentid", "parent_id"))
        schema.name_col = _pick(names, ("name", "assetgroupname", "adgroupname"))
        schemas.append(schema)
    return schemas


def _rows_matching(conn: sqlite3.Connection, schema: TableSchema, clue: str) -> list[sqlite3.Row]:
    searchable = [
        item.name
        for item in schema.columns
        if item.role in {"headline", "long_headline", "description", "campaign", "ad_group", "asset_group", "headlines_json", "long_headlines_json", "descriptions_json"}
    ]
    if schema.name_col and schema.name_col not in searchable:
        searchable.append(schema.name_col)
    found: list[sqlite3.Row] = []
    for column in searchable:
        sql = f"SELECT rowid, * FROM {_quote(schema.name)} WHERE {_quote(column)} = ? LIMIT 5"
        try:
            found.extend(conn.execute(sql, (clue,)))
        except sqlite3.Error:
            continue
        if found:
            break
    return found


def _assignments(conn, schema: TableSchema, local_id: int, headlines, long_headlines, descriptions) -> dict[str, object]:
    pk_sql = f"SELECT rowid, * FROM {_quote(schema.name)} WHERE {_quote(schema.pk)} = ?"
    row = conn.execute(pk_sql, (local_id,)).fetchone()
    if row is None:
        raise ApplyError("要更新的广告行已经不在本地库里。")
    mapping = {
        "headline": headlines,
        "long_headline": long_headlines,
        "description": descriptions,
    }
    json_roles = {
        "headline": "headlines_json",
        "long_headline": "long_headlines_json",
        "description": "descriptions_json",
    }
    labels = {"headline": "短标题", "long_headline": "长标题", "description": "广告描述"}
    assignments: dict[str, object] = {}
    for role, texts in mapping.items():
        numbered = schema.columns_for(role)
        if numbered:
            indexes = {binding.index: binding for binding in numbered}
            missing = [index for index in range(1, len(texts) + 1) if index not in indexes]
            if missing:
                raise ApplyError(
                    f"表 {schema.name} 没有第 {missing[0]} 个{labels[role]}列，无法写入全部 {len(texts)} 条。"
                )
            for binding in numbered:
                new_text = texts[binding.index - 1] if binding.index - 1 < len(texts) else ""
                current = _decode(row[binding.name])
                if clean_ad_text(current) == clean_ad_text(new_text):
                    continue
                assignments[binding.name] = _encode_like(row[binding.name], new_text)
            continue
        json_binding = next((item for item in schema.columns if item.role == json_roles[role]), None)
        if json_binding is None:
            if any(clean_ad_text(item) for item in texts):
                raise ApplyError(f"表 {schema.name} 没有{labels[role]}列，已停止写入。")
            continue
        payload = json.dumps(list(texts), ensure_ascii=False)
        current_payload = _decode(row[json_binding.name])
        if current_payload.strip() == payload:
            continue
        assignments[json_binding.name] = _encode_like(row[json_binding.name], payload)
    return assignments


def _read_field(row: sqlite3.Row, schema: TableSchema, role: str) -> list[str]:
    numbered = schema.columns_for(role)
    if numbered:
        values = []
        for binding in numbered:
            text = clean_ad_text(_decode(row[binding.name]) if binding.name in row.keys() else "")
            if text:
                values.append(text)
        return values
    json_role = {"headline": "headlines_json", "long_headline": "long_headlines_json", "description": "descriptions_json"}[role]
    binding = next((item for item in schema.columns if item.role == json_role), None)
    if binding is None or binding.name not in row.keys():
        return []
    return _read_json_list(row[binding.name])


def _read_json_list(value) -> list[str]:
    text = _decode(value)
    if not text:
        return []
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return [clean_ad_text(text)] if clean_ad_text(text) else []
    if isinstance(data, list):
        return [clean_ad_text(str(item)) for item in data if clean_ad_text(str(item))]
    return []


def _fill_parents(conn: sqlite3.Connection, ctx: AdContext, parent_id: int) -> None:
    decoded = decode_parent(int(parent_id))
    if decoded is None:
        return
    kind, local_id = decoded
    if kind == "ad_group":
        ad_group = _named_row(conn, ("AdGroup", "ad_group", "adgroup"), local_id)
        if ad_group:
            ctx.ad_group = ctx.ad_group or ad_group[0]
            if ad_group[1] is not None:
                _fill_parents(conn, ctx, ad_group[1])
        return
    campaign = _named_row(conn, ("Campaign", "campaign", "campaigns"), local_id)
    if campaign:
        ctx.campaign = ctx.campaign or campaign[0]


def _named_row(conn: sqlite3.Connection, table_names: tuple[str, ...], local_id: int) -> tuple[str, int | None] | None:
    existing = {row[0].lower(): row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    for candidate in table_names:
        actual = existing.get(candidate.lower())
        if not actual:
            continue
        info = [item[1] for item in conn.execute(f"PRAGMA table_info({_quote(actual)})")]
        pk = _pick(info, ("localid", "id")) or "rowid"
        name_col = _pick(info, ("name",))
        parent_col = _pick(info, ("parentid", "parent_id"))
        if not name_col:
            continue
        selected = _quote(name_col)
        if parent_col:
            selected += ", " + _quote(parent_col)
        row = conn.execute(
            f"SELECT {selected} FROM {_quote(actual)} WHERE {_quote(pk)} = ?",
            (local_id,),
        ).fetchone()
        if row:
            parent = row[1] if parent_col else None
            return str(row[0] or ""), int(parent) if parent is not None else None
    return None


def _backup(path: Path) -> Path:
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    target = path.with_name(f"{path.name}.bak-{stamp}")
    shutil.copy2(path, target)
    return target


def _clues(ctx: AdContext) -> list[str]:
    ordered = [ctx.asset_group, ctx.ad_group, ctx.campaign, *ctx.headlines, *ctx.long_headlines, *ctx.descriptions, *ctx.loose_texts]
    result: list[str] = []
    for item in ordered:
        text = clean_ad_text(item)
        if len(text) < 2 or text in result:
            continue
        result.append(text)
    return result


def _match_score(origin: AdContext, found: AdContext, clue: str) -> int:
    score = 0
    if origin.campaign and origin.campaign == found.campaign:
        score += 6
    if origin.ad_group and origin.ad_group == found.ad_group:
        score += 6
    if origin.asset_group and origin.asset_group == found.asset_group:
        score += 6
    if clue and clue in {found.asset_group, found.ad_group, found.campaign, *found.headlines, *found.descriptions, *found.long_headlines}:
        score += 4
    return score


def _merge_context(origin: AdContext, found: AdContext, match_account: bool) -> AdContext:
    """库里的结构化文案优先，剪贴板里已经填好的系列名保留。"""
    merged = AdContext(**{**found.__dict__})
    # 校验原始数据，不能拿补全后的文案反过来证明账号匹配。
    merged.account_id = origin.account_id
    if (match_account and not origin.account_id and origin.campaign
            and (origin.asset_group or origin.ad_group)
            and origin.headlines and origin.headlines == found.headlines
            and (not origin.long_headlines or origin.long_headlines == found.long_headlines)
            and (not origin.descriptions or origin.descriptions == found.descriptions)):
        merged.account_id = found.account_id
    merged.campaign = origin.campaign or found.campaign
    merged.ad_group = origin.ad_group or found.ad_group
    merged.asset_group = origin.asset_group or found.asset_group
    merged.kind = origin.kind if origin.kind != AdKind.UNKNOWN else found.kind
    merged.headlines = found.headlines or origin.headlines
    merged.long_headlines = found.long_headlines or origin.long_headlines
    merged.descriptions = found.descriptions or origin.descriptions
    merged.final_url = origin.final_url or found.final_url
    merged.loose_texts = origin.loose_texts
    merged.raw_text = origin.raw_text
    merged.source = "clipboard+database" if origin.source == "clipboard" else found.source
    return merged


def _encode_like(current, text: str):
    if isinstance(current, bytes):
        if len(current) >= 2 and current[1:2] == b"\x00":
            return text.encode("utf-16-le")
        return text.encode("utf-8")
    return text


def _decode(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bytes):
        if len(value) >= 2 and value[1:2] == b"\x00":
            return value.decode("utf-16-le", errors="replace").rstrip("\x00")
        return value.decode("utf-8", errors="replace")
    return str(value)


def _parent_id(row: sqlite3.Row, schema: TableSchema) -> int | None:
    if not schema.parent_col or schema.parent_col not in row.keys():
        return None
    value = row[schema.parent_col]
    if value is None:
        return None
    return int(value)


def _pk_value(row: sqlite3.Row, pk: str) -> int:
    if pk in row.keys():
        return int(row[pk])
    return int(row["rowid"])


def _first_text(row: sqlite3.Row, schema: TableSchema, role: str) -> str:
    for binding in schema.columns:
        if binding.role == role and binding.name in row.keys():
            return clean_ad_text(_decode(row[binding.name]))
    return ""


def _named(row: sqlite3.Row, column: str | None) -> str:
    if not column or column not in row.keys():
        return ""
    return clean_ad_text(_decode(row[column]))


def _pick(names: list[str], options: tuple[str, ...]) -> str | None:
    lookup = {name.lower().replace("_", ""): name for name in names}
    for option in options:
        found = lookup.get(option.replace("_", "").lower())
        if found:
            return found
    return None


def _quote(name: str) -> str:
    if name == "rowid":
        return "rowid"
    if "\x00" in name:
        raise ApplyError("列名不合法")
    return '"' + name.replace('"', '""') + '"'
