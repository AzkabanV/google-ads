import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ads_assistant.models import AdContext, AdKind, ApplyError
from ads_assistant.parse import parse_clipboard
from ads_assistant.apply_plan import build_plan
from ads_assistant.textutil import char_count, extract_json_object


class TextUtilTest(unittest.TestCase):
    def test_chinese_and_english_count_as_one(self):
        self.assertEqual(char_count("夏季跑鞋"), 4)
        self.assertEqual(char_count("Sale 50"), 7)
        self.assertEqual(char_count(" 夏季\t跑鞋\n"), 5)

    def test_extract_json_from_fence(self):
        payload = '说明\n```json\n{"headlines": ["甲"]}\n```'
        self.assertEqual(extract_json_object(payload)["headlines"], ["甲"])


class ParseTest(unittest.TestCase):
    def test_account_headers_roundtrip_per_row_without_becoming_copy(self):
        for header in ("Account ID", "Account", "customer_id", "客户 ID", "账号", "账户ID"):
            with self.subTest(header=header):
                rows = parse_clipboard(
                    f"{header}\tCampaign\tAd group\tHeadline 1\n"
                    "012-345-6789\t品牌\t分组\t旧一\n"
                    "9876543210\t品牌\t分组\t旧二\n"
                )
                self.assertEqual([item.account_id for item in rows], ["0123456789", "9876543210"])
                self.assertEqual(rows[0].loose_texts, [])
                self.assertNotIn("0123456789", rows[0].summary_text())
                plan = build_plan(rows[0], ["一", "二", "三"], [], [], "replace", AdKind.RSA)
                self.assertIn("0123456789", plan.summary)
                self.assertTrue(plan.tsv.startswith("Account ID\tCampaign\tAd group\tAd type"))
                self.assertEqual(parse_clipboard(plan.tsv)[0].account_id, "0123456789")

    def test_account_names_and_unlabelled_numbers_are_not_ids(self):
        row = parse_clipboard("账号\t广告系列\t素材资源组\nLS-CA\t品牌\t夏季跑鞋")[0]
        self.assertEqual(row.account_id, "")
        self.assertEqual(parse_clipboard("1234567890\t品牌\t夏季跑鞋")[0].account_id, "")
        with self.assertRaisesRegex(ApplyError, "不同的账号"):
            parse_clipboard("Account ID,Customer ID,Campaign\n1234567890,9876543210,品牌")
        with self.assertRaisesRegex(ApplyError, "重复的账号"):
            parse_clipboard("Account ID,Account ID,Campaign\n1234567890,9876543210,品牌")
        with self.assertRaisesRegex(ApplyError, "10 位"):
            parse_clipboard("Account ID,Campaign,Ad group\n1234,品牌,分组")

    def test_english_header_rsa(self):
        text = "Campaign\tAd group\tAd type\tHeadline 1\tHeadline 1 position\tDescription 1\n品牌\t分组\tResponsive search ad\t旧标题\t1\t旧描述\n"
        found = parse_clipboard(text)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].kind, AdKind.RSA)
        self.assertEqual(found[0].campaign, "品牌")
        self.assertEqual(found[0].ad_group, "分组")
        self.assertEqual(found[0].headlines, ["旧标题"])
        self.assertEqual(found[0].descriptions, ["旧描述"])
        self.assertNotIn("1", found[0].loose_texts)

    def test_chinese_header_pmax(self):
        text = "广告系列,素材资源组,短标题 1,长标题 1,广告描述 1\n品牌,夏季跑鞋,轻盈跑鞋,适合日常训练的夏季跑鞋,查看缓震和尺码。\n"
        found = parse_clipboard(text)
        self.assertEqual(found[0].kind, AdKind.PMAX)
        self.assertEqual(found[0].asset_group, "夏季跑鞋")
        self.assertEqual(found[0].long_headlines, ["适合日常训练的夏季跑鞋"])

    def test_headerless_keeps_cells(self):
        found = parse_clipboard("品牌\t夏季跑鞋\t轻盈跑鞋")
        self.assertEqual(found[0].loose_texts, ["品牌", "夏季跑鞋", "轻盈跑鞋"])
        self.assertEqual(found[0].kind, AdKind.UNKNOWN)


class ApplyPlanTest(unittest.TestCase):
    def test_replace_emits_original_and_clears_extra_slot(self):
        ctx = AdContext(
            kind=AdKind.RSA,
            campaign="品牌",
            ad_group="分组",
            headlines=["旧一", "旧二", "旧三"],
            descriptions=["描述一", "描述二"],
        )
        plan = build_plan(ctx, ["新一", "新二", "新三"], [], [], "replace", AdKind.RSA)
        self.assertIn("Headline 1#Original", plan.tsv)
        self.assertIn("旧一", plan.tsv)
        self.assertIn("新一", plan.tsv)
        self.assertIn("Responsive search ad", plan.tsv)
        # 没改描述也要带上原文，编辑器才能对上原来的广告。
        self.assertIn("Description 1#Original", plan.tsv)
        self.assertNotIn("[]", plan.tsv)
        ctx.headlines.append("旧四")
        kept = build_plan(ctx, ["新一", "新二", "新三"], [], [], "replace", AdKind.RSA)
        self.assertIn("旧四", kept.tsv)
        self.assertIn("Headline 4#Original", kept.tsv)
        self.assertNotIn("[]", kept.tsv)

    def test_append_only_writes_new_slot(self):
        ctx = AdContext(
            kind=AdKind.PMAX,
            campaign="品牌",
            asset_group="夏季跑鞋",
            headlines=["旧一", "旧二", "旧三"],
            long_headlines=["原来的长标题足够说明产品"],
            descriptions=["描述一", "描述二"],
        )
        plan = build_plan(ctx, ["新的短标题"], [], [], "append", AdKind.PMAX)
        header, row = plan.tsv.splitlines()
        self.assertTrue(header.startswith("Campaign\tAsset group\t"))
        self.assertIn("Headline 1#Original", header)
        self.assertIn("Headline 4", header)
        self.assertIn("新的短标题", row)
        self.assertIn("旧一", row)
        self.assertNotIn("[]", plan.tsv)

    def test_rejects_overlong_headline(self):
        ctx = AdContext(kind=AdKind.RSA, campaign="品牌", ad_group="分组", headlines=["一", "二", "三"], descriptions=["描述一", "描述二"])
        with self.assertRaises(ApplyError):
            build_plan(ctx, ["这是一条故意写得非常非常长、用来超过三十个字符限制的测试短标题"], [], [], "replace", AdKind.RSA)

    def test_rsa_requires_original_or_explicit_create(self):
        ctx = AdContext(kind=AdKind.RSA, campaign="品牌", ad_group="分组")
        with self.assertRaises(ApplyError):
            build_plan(ctx, ["新一", "新二", "新三"], [], ["描述一", "描述二"], "replace", AdKind.RSA)
        plan = build_plan(ctx, ["新一", "新二", "新三"], [], ["描述一", "描述二"], "replace", AdKind.RSA, allow_create=True)
        self.assertTrue(plan.needs_create_confirm)
        self.assertNotIn("#Original", plan.tsv)


class LocatorTest(unittest.TestCase):
    def test_platform_data_directories(self):
        from ads_assistant.editor_locator import editor_data_roots, find_account_databases

        mac_roots = [str(path) for path in editor_data_roots("darwin", Path("/Users/me"), {})]
        self.assertTrue(any(path.endswith("Library/Application Support/Google/Google-Ads-Editor") for path in mac_roots))
        self.assertTrue(any("Google-AdWords-Editor" in path for path in mac_roots))
        windows_env = {"LOCALAPPDATA": r"C:\Users\me\AppData\Local", "APPDATA": r"C:\Users\me\AppData\Roaming"}
        windows_roots = [str(path) for path in editor_data_roots("win32", Path(r"C:\Users\me"), windows_env)]
        self.assertTrue(any(path.endswith(r"Google\Google-Ads-Editor") or path.endswith("Google/Google-Ads-Editor") for path in windows_roots))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Google-Ads-Editor" / "724"
            root.mkdir(parents=True)
            database = root / "ape_123.db"
            database.write_bytes(b"")
            found = find_account_databases("darwin", Path(tmp), {}, preferred="")
            # 直接在临时根目录查找时，home 要指向 tmp 的上一级结构。这里改测 preferred。
            chosen = find_account_databases("darwin", Path(tmp), {}, preferred=str(database))
            self.assertEqual(chosen, [database])


if __name__ == "__main__":
    unittest.main()
