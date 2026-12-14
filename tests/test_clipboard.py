"""使用独立的 macOS 剪贴板测试多语言读写，不读取或覆盖用户的剪贴板。"""

import os
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from ads_assistant.clipboard import Clipboard
from ads_assistant.service import AssistantService


@unittest.skipUnless(sys.platform == "darwin" and os.getenv("ADS_ASSISTANT_TEST_GUI") == "1", "需要 Mac 桌面会话")
class MacClipboardTests(unittest.TestCase):
    def setUp(self):
        from AppKit import NSPasteboard, NSPasteboardTypeString

        self.board = NSPasteboard.pasteboardWithUniqueName()
        self.addCleanup(self.board.releaseGlobally)
        self.text_type = NSPasteboardTypeString
        board = patch("ads_assistant.clipboard._mac_pasteboard", return_value=self.board)
        board.start()
        self.addCleanup(board.stop)
        self.clipboard = Clipboard()

    def test_read_arabic_ad_and_restore_previous_text(self):
        headline = "قمصان وبلوزات حرير 100%"
        previous = "真丝衬衫 · シルク · 실크 · 🧵"
        row = f"Campaign\tAd group\tHeadline 1\n品牌\t分组\t{headline}\n"
        self.assertTrue(self.board.setString_forType_(previous, self.text_type))

        def copy_row():
            self.board.clearContents()
            self.assertTrue(self.board.setString_forType_(row, self.text_type))

        session = Mock(get_clipboard=self.clipboard.get, set_clipboard=self.clipboard.set, send_copy=copy_row)
        with tempfile.TemporaryDirectory() as tmp, ThreadPoolExecutor(max_workers=1) as worker:
            service = AssistantService({}, session, Path(tmp))
            service.databases = lambda: []
            context, = worker.submit(service.read_selection).result(timeout=5)
        self.assertEqual(context.headlines, [headline])
        self.assertIn(headline, context.summary_text())
        self.assertEqual(self.board.stringForType_(self.text_type), previous)

    def test_write_multilingual_import_table(self):
        text = "标题\t描述\r\nقمصان وبلوزات حرير 100%\t한국어 日本語 Français 🧵\r\n"
        self.board.clearContents()
        self.assertEqual(self.clipboard.get(), "")
        with ThreadPoolExecutor(max_workers=1) as worker:
            worker.submit(self.clipboard.set, text).result(timeout=5)
        self.assertEqual(self.board.stringForType_(self.text_type), text)
        self.assertEqual(self.clipboard.get(), text)

    def test_failed_write_stops_paste(self):
        board = Mock()
        board.setString_forType_.return_value = False
        with patch("ads_assistant.clipboard._mac_pasteboard", return_value=board):
            with self.assertRaisesRegex(OSError, "已停止粘贴"):
                self.clipboard.set("قمصان")
