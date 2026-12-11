import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ads_assistant.ai_client import generate_copy
from ads_assistant.copy_templates import TEMPLATES, TEMPLATES_BY_ID
from ads_assistant.models import AdContext, AdKind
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
            return_value={"template_id": "pillowcases", "descriptions": ["Shop the collection."]},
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
                self.assertIn(template.offer, system["content"])
        for value in (ctx.campaign, ctx.ad_group, ctx.asset_group, ctx.final_url, ctx.headlines[0]):
            self.assertIn(value, user["content"])
        self.assertIn("自然英文", system["content"])
        self.assertIn('"template_id": null', user["content"])
        self.assertIn("50% off your second silk pillowcase with code Sleep50", result.descriptions[1])

    def test_uses_the_model_choice_instead_of_local_category_keywords(self):
        ctx = AdContext(asset_group="Silk Pillowcases")
        for template in TEMPLATES:
            with self.subTest(template=template.id), patch(
                "ads_assistant.ai_client._request_json",
                return_value={"template_id": template.id, "descriptions": ["Shop the collection."]},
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
