import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ads_assistant.editor_db import EditorDatabase, classify_column, decode_parent
from ads_assistant.models import AdContext, AdKind, ApplyError
from ads_assistant.service import AssistantService


_AD_GROUP_PREFIX = 2**34
_CAMPAIGN_PREFIX = 2**33


def build_database(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE Campaign (localId INTEGER, name TEXT, state INTEGER, status INTEGER);
        CREATE TABLE AdGroup (localId INTEGER, parentId INTEGER, name TEXT, state INTEGER);
        CREATE TABLE ResponsiveSearchAd (
            localId INTEGER,
            parentId INTEGER,
            state INTEGER,
            headline1 TEXT,
            headline2 TEXT,
            headline3 TEXT,
            description1 TEXT,
            description2 TEXT
        );
        CREATE TABLE AssetGroup (
            localId INTEGER,
            parentId INTEGER,
            name TEXT,
            headline1 TEXT,
            headline2 TEXT,
            headline3 TEXT,
            longheadline1 TEXT,
            description1 TEXT,
            description2 TEXT
        );
        CREATE TABLE JsonAsset (localId INTEGER, name TEXT, headlines TEXT, descriptions TEXT);
        """
    )
    conn.execute("INSERT INTO Campaign VALUES (1, '品牌', 0, 1)")
    conn.execute("INSERT INTO AdGroup VALUES (7, ?, '分组', 0)", (_CAMPAIGN_PREFIX + 1,))
    conn.execute(
        "INSERT INTO ResponsiveSearchAd VALUES (9, ?, 0, '旧一', '旧二', '旧三', '描述一', '描述二')",
        (_AD_GROUP_PREFIX + 7,),
    )
    conn.execute(
        "INSERT INTO AssetGroup VALUES (4, ?, '夏季跑鞋', '轻盈跑鞋', '夏季新配色', '', '适合日常训练的夏季跑鞋', '描述一', '描述二')",
        (_CAMPAIGN_PREFIX + 1,),
    )
    conn.execute(
        "INSERT INTO JsonAsset VALUES (3, '分组', ?, ?)",
        ('["甲标题", "乙标题", "丙标题"]', '["描述甲", "描述乙"]'),
    )
    conn.commit()
    conn.close()


class SchemaTest(unittest.TestCase):
    def test_classify_numbered_and_long_headline(self):
        self.assertEqual(classify_column("headline1").role, "headline")
        self.assertEqual(classify_column("Headline 2").index, 2)
        self.assertEqual(classify_column("long_headline_1").role, "long_headline")
        self.assertEqual(classify_column("longheadline1").index, 1)
        self.assertEqual(classify_column("desc2").role, "description")
        self.assertEqual(decode_parent(_AD_GROUP_PREFIX + 7), ("ad_group", 7))
        self.assertEqual(decode_parent(_CAMPAIGN_PREFIX + 1), ("campaign", 1))

    def test_read_parents_and_update_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ape_1.db"
            build_database(path)
            database = EditorDatabase(path)
            contexts = database.list_contexts()
            rsa = next(item for item in contexts if item.table == "ResponsiveSearchAd")
            self.assertEqual(rsa.campaign, "品牌")
            self.assertEqual(rsa.ad_group, "分组")
            self.assertEqual(rsa.headlines, ["旧一", "旧二", "旧三"])
            asset = next(item for item in contexts if item.asset_group == "夏季跑鞋")
            self.assertEqual(asset.kind, AdKind.PMAX)
            self.assertEqual(asset.campaign, "品牌")
            self.assertEqual(asset.long_headlines, ["适合日常训练的夏季跑鞋"])

            loose = AdContext(loose_texts=["轻盈跑鞋"])
            enriched = database.enrich(loose)
            self.assertEqual(enriched.asset_group, "夏季跑鞋")
            self.assertEqual(enriched.local_id, 4)

            asset.headlines = ["新一", "新二", "新三"]
            updated = database.apply_lists(asset, ["新一", "新二"], asset.long_headlines, asset.descriptions)
            self.assertTrue(Path(updated.backup_path).exists())
            reread = EditorDatabase(path).enrich(AdContext(asset_group="夏季跑鞋"))
            self.assertEqual(reread.headlines, ["新一", "新二"])

    def test_json_column_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ape_json.db"
            build_database(path)
            database = EditorDatabase(path)
            found = next(item for item in database.list_contexts() if item.table == "JsonAsset")
            self.assertEqual(found.headlines, ["甲标题", "乙标题", "丙标题"])
            database.apply_lists(found, ["甲标题", "乙标题", "丁标题"], [], ["描述甲", "描述乙"])
            again = next(item for item in EditorDatabase(path).list_contexts() if item.table == "JsonAsset")
            self.assertEqual(again.headlines, ["甲标题", "乙标题", "丁标题"])


class FakeSession:
    def __init__(self):
        self.clip = "before"
        self.front = True
        self.running = True
        self.calls = []

    def get_clipboard(self):
        return self.clip

    def set_clipboard(self, text):
        self.calls.append("set")
        self.clip = text

    def focus(self):
        self.calls.append("focus")
        return True

    def is_front(self, expected_window=None):
        if expected_window is not None and expected_window != 1:
            return False
        return self.front

    def is_running(self):
        return self.running

    def wait(self, _seconds):
        self.calls.append("wait")

    def send_copy(self):
        self.calls.append("copy")
        self.clip = "Campaign\tAd group\tAd type\tHeadline 1\tDescription 1\tDescription 2\n品牌\t分组\tResponsive search ad\t旧一\t描述一\t描述二\n"

    def send_import_from_text(self):
        self.calls.append("import")

    def snapshot_windows(self):
        self.calls.append("snapshot")
        return set()

    def wait_for_new_window(self, _before, _timeout):
        self.calls.append("dialog")
        if 1 in _before:
            return getattr(self, "result_dialog", None)
        return {"id": 1, "x": 0, "y": 0, "width": 400, "height": 300}

    def focus_window(self, _window):
        self.calls.append("dialog-focus")

    def send_paste(self):
        self.calls.append("paste")

    def send_confirm(self):
        self.calls.append("confirm")

    def send_accept_proposals(self):
        self.calls.append("keep")

    def open_app(self):
        return "Google Ads Editor"


class ServiceFlowTest(unittest.TestCase):
    @patch.object(sys, "platform", "darwin")
    def test_read_then_import_without_posting(self):
        with tempfile.TemporaryDirectory() as tmp:
            session = FakeSession()
            service = AssistantService({"key_delay_sec": 0, "after_import_delay_sec": 0, "account_db": ""}, session, Path(tmp))
            with patch.object(service, "databases", return_value=[]):
                contexts = service.read_selection()
            self.assertEqual(contexts[0].campaign, "品牌")
            self.assertEqual(contexts[0].headlines, ["旧一"])
            self.assertEqual(session.clip, "before")
            outcome = service.apply(
                contexts[0],
                ["新一", "新二", "新三"],
                [],
                [],
                "replace",
                AdKind.RSA,
                "editor",
                False,
                True,
            )
            self.assertTrue(outcome.ok)
            self.assertIn("import", session.calls)
            self.assertLess(session.calls.index("import"), session.calls.index("dialog"))
            self.assertLess(session.calls.index("dialog"), session.calls.index("paste"))
            self.assertLess(session.calls.index("paste"), session.calls.index("confirm"))
            self.assertIn("keep", session.calls)
            self.assertNotIn("post", session.calls)
            self.assertIn("Headline 1#Original", session.clip)
            self.assertTrue((Path(tmp) / "last_import.tsv").exists())

    @patch.object(sys, "platform", "darwin")
    def test_direct_edit_does_not_paste_or_accept(self):
        session = FakeSession()

        def fill(headlines, _long, descriptions):
            session.calls.append("fill")
            session.filled = (headlines, descriptions)
            return "OK"

        session.fill_open_ad = fill
        with tempfile.TemporaryDirectory() as tmp:
            service = AssistantService({"key_delay_sec": 0, "after_import_delay_sec": 0}, session, Path(tmp))
            ctx = AdContext(
                kind=AdKind.RSA,
                campaign="品牌",
                ad_group="分组",
                headlines=["旧一", "旧二", "旧三"],
                descriptions=["描述一", "描述二"],
            )
            outcome = service.apply(ctx, ["新一", "新二", "新三"], [], [], "replace", AdKind.RSA, "editor", False, True)
        self.assertIn("没有新建", outcome.message)
        self.assertEqual(session.calls, ["focus", "wait", "fill"])
        self.assertEqual(session.filled[0][0], "新一")
        self.assertNotIn("paste", session.calls)
        self.assertNotIn("keep", session.calls)

    def test_sqlite_is_refused_while_editor_is_open(self):
        session = FakeSession()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        service = AssistantService({}, session, Path(tmp.name))
        ctx = AdContext(kind=AdKind.PMAX, campaign="品牌", asset_group="夏季跑鞋", headlines=["一", "二", "三"], descriptions=["描述一", "描述二"], long_headlines=["足够长的标题"])
        with self.assertRaises(ApplyError):
            service.apply(ctx, ["全新短标题"], [], [], "append", AdKind.PMAX, "sqlite", False, False)

    def test_sqlite_updates_when_editor_is_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ape_9.db"
            build_database(path)
            session = FakeSession()
            session.running = False
            service = AssistantService({"account_db": str(path), "key_delay_sec": 0}, session, Path(tmp))
            ctx = AdContext(asset_group="夏季跑鞋", loose_texts=["轻盈跑鞋"])
            enriched = service._enrich(ctx)
            outcome = service.apply(
                enriched,
                ["新一", "新二", "新三"],
                [],
                [],
                "replace",
                AdKind.PMAX,
                "sqlite",
                False,
                False,
            )
            self.assertTrue(outcome.ok)
            self.assertTrue(outcome.backup_path)
            stored = EditorDatabase(path).enrich(AdContext(asset_group="夏季跑鞋"))
            self.assertEqual(stored.headlines, ["新一", "新二", "新三"])


@patch.object(sys, "platform", "win32")
class WindowsImportTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.session = FakeSession()
        self.service = AssistantService({}, self.session, self.folder)
        self.ctx = AdContext(kind=AdKind.PMAX, campaign="品牌", asset_group="夏季跑鞋",
                             headlines=["轻盈跑鞋", "夏季新配色"], account_id="123-456-7890")

    def apply(self):
        return self.service.apply(self.ctx, ["新标题"], [], [], "append", AdKind.PMAX, "editor", False, True)

    def test_windows_pmax_import_needs_review_and_never_keeps_unrelated_changes(self):
        def copy_rows():
            self.session.clip = (
                "客户 ID\t广告系列\t素材资源组\t标题 1\t标题 2\n"
                "987-654-3210\t品牌\t夏季跑鞋\t轻盈跑鞋\t夏季新配色\n"
                "123-456-7890\t品牌\t夏季跑鞋\t轻盈跑鞋\t夏季新配色\n"
            )

        self.session.send_copy = copy_rows
        with patch.object(self.service, "databases", return_value=[]):
            self.ctx = self.service.read_selection()[1]
        self.assertEqual(self.session.clip, "before")
        result = self.apply()
        self.assertFalse(result.ok)
        self.assertTrue(result.pending_review)
        self.assertIn("尚未确认写入", result.message)
        self.assertIn("confirm", self.session.calls)
        self.assertNotIn("keep", self.session.calls)
        self.assertEqual(self.session.clip, Path(result.tsv_path).read_text(encoding="utf-8"))
        header, values = self.session.clip.splitlines()
        self.assertEqual(header.split("\t")[:3], ["Account ID", "Campaign", "Asset group"])
        self.assertEqual(values.split("\t")[:3], ["1234567890", "品牌", "夏季跑鞋"])

    def test_losing_import_window_after_paste_stops_confirmation(self):
        with patch.object(self.session, "is_front", side_effect=[True, True, False]) as front:
            with self.assertRaisesRegex(ApplyError, "未发送确认"):
                self.apply()
        front.assert_called_with(1)
        self.assertIn("paste", self.session.calls)
        self.assertNotIn("confirm", self.session.calls)
        self.assertNotIn("keep", self.session.calls)

    def test_check_import_settings_is_not_a_success(self):
        for title in ("检查导入设置", "Check import settings"):
            self.session.result_dialog = {"id": 2, "title": title}
            with self.assertRaisesRegex(ApplyError, "检查导入设置"):
                self.apply()
        self.assertNotIn("keep", self.session.calls)

    def test_missing_invalid_or_conflicting_account_stops_before_sending_keys(self):
        for value in ("", "1234", "LS-CA", "1234567890\t另一个账号"):
            self.ctx.account_id = value
            with self.assertRaisesRegex(ApplyError, "账号"):
                self.apply()
        self.ctx.account_id = "1234567890"
        self.ctx.db_path = str(self.folder / "ape_9876543210.db")
        with self.assertRaisesRegex(ApplyError, "不一致"):
            self.apply()
        self.assertEqual(self.session.calls, [])
        self.assertFalse((self.folder / "last_import.tsv").exists())

    def test_explicit_account_wins_over_newer_database_with_same_names(self):
        first = self.folder / "ape_9876543210.db"
        second = self.folder / "ape_1234567890.db"
        for path in (first, second):
            build_database(path)
        with patch.object(self.service, "databases", return_value=[first, second]):
            self.assertEqual(self.service._enrich(self.ctx).db_path, str(second))
            self.ctx.account_id = ""
            ambiguous = self.service._enrich(self.ctx)
            self.assertEqual(ambiguous.account_id, "")
            self.assertEqual(ambiguous.db_path, "")

    def test_only_unique_exact_match_can_supply_missing_account(self):
        path = self.folder / "ape_1234567890.db"
        build_database(path)
        self.ctx.account_id = ""
        with patch.object(self.service, "databases", return_value=[path]):
            self.assertEqual(self.service._enrich(self.ctx).account_id, "1234567890")
            self.ctx.headlines = ["不同的标题"]
            self.assertIs(self.service._enrich(self.ctx), self.ctx)
            self.assertEqual(self.service._enrich(AdContext(loose_texts=["轻盈跑鞋"])).account_id, "")


if __name__ == "__main__":
    unittest.main()
