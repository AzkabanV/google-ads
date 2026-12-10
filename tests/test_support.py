import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ads_assistant.ai_client import generate_copy, mock_generate
from ads_assistant.config import load_config, save_config
from ads_assistant.hotkey import parse_hotkey
from ads_assistant.models import AdContext, AdKind, ApplyError


class SupportTest(unittest.TestCase):
    def test_hotkey_and_config_roundtrip(self):
        self.assertEqual(parse_hotkey("Ctrl+Alt+A"), frozenset({"ctrl", "alt", "a"}))
        self.assertEqual(parse_hotkey("cmd+shift+f8"), frozenset({"cmd", "shift", "f8"}))
        with self.assertRaises(ValueError):
            parse_hotkey("+++")
        with tempfile.TemporaryDirectory() as tmp:
            previous = os.environ.get("ADS_AI_CONFIG_DIR")
            os.environ["ADS_AI_CONFIG_DIR"] = tmp
            try:
                save_config({"api_key": "secret", "model": "mock", "hotkey": "ctrl+alt+a"})
                loaded = load_config()
                self.assertEqual(loaded["api_key"], "secret")
                self.assertEqual(loaded["model"], "mock")
                if sys.platform != "win32":
                    mode = (Path(tmp) / "config.json").stat().st_mode & 0o777
                    self.assertEqual(mode, 0o600)
            finally:
                if previous is None:
                    os.environ.pop("ADS_AI_CONFIG_DIR", None)
                else:
                    os.environ["ADS_AI_CONFIG_DIR"] = previous

    def test_mock_generator_respects_limits(self):
        ctx = AdContext(kind=AdKind.PMAX, campaign="品牌", asset_group="夏季跑鞋", headlines=["轻盈跑鞋"])
        generated = mock_generate(ctx, AdKind.PMAX)
        self.assertGreaterEqual(len(generated.headlines), 3)
        self.assertTrue(all(len(item) <= 30 for item in generated.headlines))
        self.assertTrue(all(len(item) <= 90 for item in generated.long_headlines))
        self.assertTrue(generated.descriptions)
        rsa = generate_copy({"api_key": "mock", "model": "mock"}, ctx, AdKind.RSA)
        self.assertEqual(rsa.long_headlines, [])

    def test_missing_api_key(self):
        with self.assertRaises(ApplyError):
            generate_copy({"api_key": "", "model": "gpt-4o-mini"}, AdContext(campaign="品牌"), AdKind.RSA)

    def test_fill_script_names_fields_and_escapes_quotes(self):
        from ads_assistant.editor_ui import build_fill_script

        script = build_fill_script(['他说"你好"'], [], ["描述"])
        self.assertIn("标题 1", script)
        self.assertIn("广告内容描述 1", script)
        self.assertIn('\\"你好\\"', script)
        self.assertIn("MISSING h1", script)
        self.assertIn('keystroke "v"', script)


if __name__ == "__main__":
    unittest.main()
