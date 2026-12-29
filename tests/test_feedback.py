"""Exercise the Qt export lifecycle with synthetic transcripts and a private INI file."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication, QMessageBox
from shiboken6 import isValid

import main
import reader


class TestExportFeedback(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        old_quit = cls.app.quitOnLastWindowClosed()
        cls.app.setQuitOnLastWindowClosed(False)
        cls.addClassCleanup(cls.app.setQuitOnLastWindowClosed, old_quit)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.home = root / "source"
        self.output = root / "exports"
        sessions = self.home / "sessions"
        sessions.mkdir(parents=True)
        uid = "12345678-1234-5678-aaaa-123456789012"
        self.transcript = sessions / ("rollout-" + uid + ".jsonl")
        self.add_event("session_meta", id=uid, source="vscode", cwd=str(self.home))
        self.add_event("response_item", type="message", role="user",
                       content=[{"type": "input_text", "text": "合成反馈测试"}])
        self.add_event("response_item", type="message", role="assistant", phase="final_answer",
                       content=[{"type": "output_text", "text": "示例回复"}])

        settings = QSettings(str(root / "test.ini"), QSettings.IniFormat)
        settings.setValue("source", str(self.home))
        settings.setValue("output", str(self.output))
        settings.setValue("formats", "md")
        settings.sync()
        # A fallback message box must not block unattended tests. The export
        # result dialog itself is always real and must be visible to pass.
        warnings = patch.object(QMessageBox, "warning", return_value=QMessageBox.Ok)
        self.warning = warnings.start()
        self.addCleanup(warnings.stop)
        self.w = main.Window(settings)
        self.addCleanup(self.dispose)
        self.w.setAttribute(Qt.WA_DontShowOnScreen)
        self.w.show()
        self.wait_for(lambda: self.w.worker is None and len(self.w.threads) == 1)
        self.w.pick_all()

    def add_event(self, kind, **payload):
        with self.transcript.open("a", encoding="utf-8") as file:
            event = dict(type=kind, payload=payload, timestamp="2026-01-01T00:00:00Z")
            file.write(json.dumps(event, ensure_ascii=False) + "\n")

    def wait_for(self, predicate, timeout=8):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(.005)
        self.fail("Timed out waiting for the export UI: " + self.w.status.text())

    def dispose(self):
        if self.w.worker:
            self.w.cancel()
            self.wait_for(lambda: self.w.worker is None)
        dlg = getattr(self.w, "feedback", None)
        if dlg and isValid(dlg):
            dlg.timer.stop()
            dlg.close()
        self.w.close()
        self.w.deleteLater()
        self.app.processEvents()

    def begin(self):
        self.w.pick_all()
        self.assertTrue(self.w.start.isEnabled())
        self.w.start.click()
        dlg = self.w.feedback
        self.assertIsNotNone(dlg)
        self.assertTrue(dlg.isVisible())
        self.assertTrue(dlg.running)
        self.assertTrue(dlg.stop.isVisible())
        self.assertFalse(dlg.again.isVisible())
        self.assertFalse(dlg.timer.isActive())
        return dlg

    def finish(self, dlg, auto):
        self.wait_for(lambda: self.w.worker is None and not dlg.running)
        self.assertTrue(dlg.isVisible())
        self.assertTrue(dlg.again.isEnabled())
        self.assertTrue(dlg.again.isVisible())
        self.assertTrue(dlg.quit_btn.isVisible())
        self.assertEqual(dlg.timer.isActive(), auto)
        if auto:
            self.assertEqual(dlg.remaining, 6)
            self.assertTrue(dlg.folder.isEnabled())
            self.assertTrue(dlg.folder.isVisible())
        self.assertFalse(dlg.stop.isVisible())
        self.warning.assert_not_called()
        return dlg.title_label.text()

    def test_success_continue_and_same_output(self):
        first = self.begin()
        self.assertIn("导出成功", self.finish(first, True))
        self.assertEqual(self.w.last.written, 1)
        self.assertEqual(len(list(self.output.glob("*.md"))), 1)
        self.assertIn("新增 1 份", first.overview.text())
        self.assertIn(".md", first.item.text())
        first.isActiveWindow = lambda: True
        first.remaining = 1
        first.timer.setInterval(20)
        first.again.click()
        if isValid(first):
            self.assertFalse(first.timer.isActive())
            self.assertFalse(first.isVisible())
        self.assertTrue(self.w.isVisible())
        repeat = self.begin()
        self.assertIn("已是最新", self.finish(repeat, True))
        self.assertEqual(self.w.last.skipped, 1)
        self.assertEqual(self.w.last.written, 0)
        # Wait beyond the previous timer's deadline without waiting six seconds.
        deadline = time.monotonic() + .08
        self.wait_for(lambda: time.monotonic() >= deadline)
        self.assertTrue(self.w.isVisible())
        self.assertTrue(repeat.isVisible())

    def test_countdown_closes_main_window(self):
        dlg = self.begin()
        self.finish(dlg, True)
        dlg.isActiveWindow = lambda: False
        dlg.tick()
        self.assertEqual(dlg.remaining, 6)
        dlg.isActiveWindow = lambda: True
        for _ in range(5):
            dlg.tick()
        self.assertEqual(dlg.remaining, 1)
        self.assertTrue(self.w.isVisible())
        dlg.tick()
        self.wait_for(lambda: not self.w.isVisible())

    def test_open_folder_closes_only_after_a_successful_open(self):
        dlg = self.begin()
        self.finish(dlg, True)
        with patch.object(self.w, "open_dir", side_effect=[False, True]) as show_folder:
            dlg.folder.click()
            show_folder.assert_called_once_with(root=self.output)
            self.assertTrue(dlg.isVisible())
            self.assertFalse(dlg.timer.isActive())
            self.assertTrue(self.w.isVisible())
            dlg.folder.click()
            self.wait_for(lambda: not self.w.isVisible())

    def test_edited_copy_conflict(self):
        first = self.begin()
        self.finish(first, True)
        first.again.click()
        edited, = self.output.glob("*.md")
        edited.write_text("个人批注", encoding="utf-8")
        dlg = self.begin()
        self.assertIn("失败", self.finish(dlg, False))
        self.assertTrue(self.w.last.errors)
        self.assertTrue(dlg.issues.isVisible())
        self.assertIn(edited.name, dlg.issues.toPlainText())
        self.assertEqual(edited.read_text(encoding="utf-8"), "个人批注")

    def test_missing_picture_has_no_countdown(self):
        self.add_event("response_item", type="message", role="user",
                       content=[{"type": "input_text", "text": "附图"},
                                {"type": "input_image", "image_url": str(self.home / "missing.png")}])
        dlg = self.begin()
        self.assertIn("图片", self.finish(dlg, False))
        self.assertTrue(dlg.issues.isVisible())
        self.assertIn("图片", dlg.issues.toPlainText())
        self.assertTrue(self.w.last.notices)
        self.assertEqual(self.w.last.written, 1)
        self.assertFalse(self.w.last.errors)

    def test_invalid_directory_has_no_countdown(self):
        self.output.write_text("已有文件", encoding="utf-8")
        self.assertIn("失败", self.finish(self.begin(), False))
        self.assertEqual(self.output.read_text(encoding="utf-8"), "已有文件")

    def test_stop_keeps_the_result_visible(self):
        entered = threading.Event()
        resume = threading.Event()
        actual_read = reader.read

        def slow_read(thread):
            entered.set()
            if not resume.wait(8):
                raise TimeoutError("Synthetic reader was not resumed")
            return actual_read(thread)

        with patch.object(reader, "read", side_effect=slow_read):
            try:
                dlg = self.begin()
                self.wait_for(entered.is_set)
                self.assertTrue(dlg.running)
                dlg.stop.click()
                self.assertTrue(dlg.stopping)
                self.assertFalse(dlg.stop.isEnabled())
            finally:
                resume.set()
            self.assertIn("停止", self.finish(dlg, False))
        self.assertTrue(self.w.last.stopped)
        self.assertFalse(list(self.output.glob("*.md")))


if __name__ == "__main__":
    unittest.main()
