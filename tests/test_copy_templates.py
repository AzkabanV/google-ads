import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ads_assistant.ai_client import generate_copy
from ads_assistant.copy_templates import TEMPLATES, TEMPLATES_BY_ID
from ads_assistant.models import AdContext, AdKind, ApplyError
from ads_assistant.service import AssistantService
from ads_assistant.textutil import char_count


class CopyTemplateTest(unittest.TestCase):
    def test_model_receives_all_templates_and_ad_context_in_one_request(self):
        ctx = AdContext(
            campaign="LILYSILK Campaign", ad_group="Search A", asset_group="Assets A",
            final_url="https://example.test/collections/textiles", headlines=["Original copy"],
        )
        with tempfile.TemporaryDirectory() as tmp, patch(
            "ads_assistant.ai_client._request_json",
            return_value={"language": "en", "template_id": "pillowcases", "descriptions": ["Shop the collection."]},
        ) as request:
            service = AssistantService({"api_key": "test-key"}, output_dir=Path(tmp))
            result = service.generate(ctx, AdKind.PMAX)
        request.assert_called_once()
        system, user = request.call_args.args[1]
        self.assertEqual(len(TEMPLATES), 12)
        self.assertEqual(len(TEMPLATES_BY_ID), 12)
        for template in TEMPLATES:
            with self.subTest(template=template.id):
                self.assertIn(f"- {template.id}（{template.label}）", system["content"])
                self.assertIn(template.direction, system["content"])
                self.assertNotIn(template.offer, system["content"])
        for value in (ctx.campaign, ctx.ad_group, ctx.asset_group, ctx.final_url, ctx.headlines[0]):
            self.assertIn(value, user["content"])
        self.assertNotIn("自然英文", system["content"])
        self.assertIn("无论是否选用模板，文案语言跟现有广告保持一致", system["content"])
        self.assertIn('"language"', user["content"])
        self.assertIn('"template_id": null', user["content"])
        self.assertIn("50% off your second silk pillowcase with code Sleep50", result.descriptions[1])

    def test_arabic_copy_overrides_english_metadata_and_template(self):
        ctx = AdContext(
            campaign="LILYSILK English Search Campaign", asset_group="Silk Shirts",
            headlines=["قمصان وبلوزات حرير 100%"], loose_texts=["English product name"],
            final_url="https://example.test/en/silk-shirts",
        )
        payload = {
            "language": "ar-SA", "template_id": "silk_shirts",
            "headlines": ["قمصان حرير من LILYSILK", "Shop Silk Shirts"],
            "long_headlines": ["اكتشفي أناقة القمصان الحريرية لكل يوم"],
            "descriptions": ["استمتعي بنعومة الحرير الطبيعي.", "خصم 40% اليوم", "Try our silk shirts."],
        }
        with patch("ads_assistant.ai_client._request_json", return_value=payload) as request:
            result = generate_copy({"api_key": "test-key", "language": "zh"}, ctx, AdKind.PMAX)
        request.assert_called_once()
        self.assertIn("阿拉伯语", request.call_args.args[1][0]["content"])
        self.assertEqual(result.headlines, ["قمصان حرير من LILYSILK"])
        self.assertEqual(result.long_headlines, payload["long_headlines"])
        self.assertEqual(len(result.descriptions), 2)
        self.assertEqual(result.descriptions[0], payload["descriptions"][0])
        self.assertIn("خصم 20%", result.descriptions[1])
        self.assertIn("Silk20", result.descriptions[1])
        self.assertNotIn("Shop", result.descriptions[1])

    def test_wrong_language_retries_once_before_inserting_offer(self):
        ctx = AdContext(descriptions=["غطاء وسادة من الحرير الطبيعي"])
        wrong = {"language": "en", "template_id": "pillowcases", "headlines": ["Silk Pillowcases"]}
        correct = {"template_id": "pillowcases", "headlines": ["غطاء وسادة حريري"]}
        with patch("ads_assistant.ai_client._request_json", side_effect=[wrong, correct]) as request:
            result = generate_copy({"api_key": "test-key"}, ctx, AdKind.RSA)
        self.assertEqual(request.call_count, 2)
        self.assertIn("阿拉伯语", request.call_args.args[1][-1]["content"])
        self.assertEqual(result.headlines, correct["headlines"])
        self.assertIn("الثاني", result.descriptions[0])
        self.assertIn("50%", result.descriptions[0])
        self.assertIn("Sleep50", result.descriptions[0])

    def test_no_template_does_not_accept_english_for_arabic(self):
        campaign = "LILYSILK Women Silk Shirts International Campaign"
        ctx = AdContext(campaign=campaign, loose_texts=[campaign, "قمصان وبلوزات حرير 100%"])
        with patch("ads_assistant.ai_client._request_json", return_value={"headlines": ["Silk Shirts"]}) as request:
            with self.assertRaisesRegex(ApplyError, "语言"):
                generate_copy({"api_key": "test-key"}, ctx, AdKind.RSA)
        self.assertEqual(request.call_count, 2)

    def test_template_language_and_no_english_fallback_for_unknown_locale(self):
        for code, original, expected in (
            ("fr-FR", "Chemises en soie", "réduction"),
            ("ja", "シルクのシャツ", "オフ"),
            ("zh-Hant", "真絲襯衫", "優惠碼"),
            ("tr", "İpek gömlekler", None),
        ):
            payload = {"language": code, "template_id": "silk_shirts", "descriptions": [original]}
            with self.subTest(code=code), patch("ads_assistant.ai_client._request_json", return_value=payload):
                generated = generate_copy({"api_key": "test-key"}, AdContext(long_headlines=[original]), AdKind.PMAX)
                if expected:
                    self.assertIn(expected, generated.descriptions[1])
                    self.assertIn("Silk20", generated.descriptions[1])
                else:
                    self.assertEqual(generated.descriptions, [original])
                    self.assertTrue(generated.warnings)

    def test_offline_arabic_preview_does_not_add_chinese(self):
        ctx = AdContext(ad_group="Search Shirts", headlines=["قمصان وبلوزات حرير 100%"])
        with patch("ads_assistant.ai_client._request_json") as request:
            result = generate_copy({"model": "mock"}, ctx, AdKind.RSA)
        request.assert_not_called()
        self.assertEqual(result.headlines, ctx.headlines)
        self.assertTrue(result.warnings)

    def test_uses_the_model_choice_instead_of_local_category_keywords(self):
        ctx = AdContext(asset_group="Silk Pillowcases")
        for template in TEMPLATES:
            with self.subTest(template=template.id), patch(
                "ads_assistant.ai_client._request_json",
                return_value={"language": "en", "template_id": template.id, "descriptions": ["Shop the collection."]},
            ):
                result = generate_copy({"api_key": "test-key"}, ctx, AdKind.PMAX)
                self.assertEqual(result.descriptions[1], template.offer)
                self.assertLessEqual(char_count(template.offer), 90)
                if template.id != "pillowcases":
                    self.assertIn("20% off with code Silk20", template.offer)

    def test_null_missing_and_invalid_ids_do_not_trigger_local_matching(self):
        ctx = AdContext(asset_group="LILYSILK Silk Pillowcases")
        for response in (
            {"template_id": None}, {}, {"template_id": "new_template"},
            {"template_id": ["pillowcases"]},
        ):
            with self.subTest(response=response), patch(
                "ads_assistant.ai_client._request_json",
                return_value={"descriptions": ["原通用描述"], **response},
            ) as request:
                generated = generate_copy({"api_key": "test-key"}, ctx, AdKind.RSA)
                system = request.call_args.args[1][0]
                self.assertIn("文案语言跟现有广告保持一致", system["content"])
                self.assertEqual(generated.descriptions, ["原通用描述"])

    def test_only_one_verified_offer_and_no_rsa_long_headlines(self):
        ctx = AdContext(ad_group="Silk Pillowcases")
        payload = {
            "language": "en",
            "template_id": "pillowcases",
            "headlines": ["Silk20 Today", "100% Silk Pillowcases"],
            "long_headlines": ["A Silky Touch for Your Bedroom"],
            "descriptions": [
                "Add a silky touch to your bedroom.",
                "Save 20% today with Silk20.",
                "Second item half-price.",
                "Explore a soft, smooth feel.",
                "Discover silk for your bedtime routine.",
                "An extra candidate.",
            ],
        }
        with patch("ads_assistant.ai_client._request_json", return_value=payload) as request:
            result = generate_copy({"api_key": "test-key"}, ctx, AdKind.RSA)
        self.assertIn("long_headlines 设为空数组", request.call_args.args[1][1]["content"])
        self.assertEqual(result.headlines, ["100% Silk Pillowcases"])
        self.assertEqual(result.long_headlines, [])
        self.assertEqual(len(result.descriptions), 4)
        self.assertEqual(result.descriptions[1], TEMPLATES_BY_ID["pillowcases"].offer)
        self.assertFalse(any("Silk20" in text for text in result.descriptions))

    def test_mock_does_not_choose_a_template_or_call_the_model(self):
        with patch("ads_assistant.ai_client._request_json") as request:
            result = generate_copy({"model": "mock"}, AdContext(asset_group="Silkairy"), AdKind.PMAX)
        request.assert_not_called()
        self.assertTrue(result.descriptions)
        self.assertFalse(any("Silk20" in text for text in result.descriptions))
