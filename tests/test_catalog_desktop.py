"""Offscreen end-to-end checks for manual refresh and catalog-only entries."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
import zipfile
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QLabel, QMessageBox, QPushButton

import main

if __package__:
    from .test_catalog import CHAT, EPOCH, HOST, LOCAL, SCHEMA
else:
    from test_catalog import CHAT, EPOCH, HOST, LOCAL, SCHEMA


NEXT_LOCAL = "01111111-1111-7111-8111-111111111112"
OLD_LOCAL = "01111111-1111-7111-8111-111111111113"
NEXT_CHAT = "62222222-2222-4222-8222-222222222223"


class TestCatalogDesktop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.addClassCleanup(cls.app.setQuitOnLastWindowClosed, cls.app.quitOnLastWindowClosed())
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.home = root / "模拟用户" / ".codex"
        self.output = root / "离线测试导出"
        env = patch.dict(os.environ, {
            "CODEX_HOME": str(self.home), "USERPROFILE": str(self.home.parent),
            "HOME": str(self.home.parent), "APPDATA": str(root / "Roaming"),
            "LOCALAPPDATA": str(root / "Local"),
        })
        env.start()
        self.addCleanup(env.stop)
        db = self.home / "sqlite" / "codex.db"
        db.parent.mkdir(parents=True)
        self.writer = sqlite3.connect(db)
        self.addCleanup(self.writer.close)
        self.writer.execute("PRAGMA journal_mode=WAL")
        self.writer.execute(SCHEMA)
        self.writer.commit()
        self.add_local(LOCAL, "本地原始提问")
        self.add_local(OLD_LOCAL, "历史归档提问", archived=True)
        self.add_chat(CHAT, "云端原始标题")
        settings = QSettings(str(root / "isolated.ini"), QSettings.IniFormat)
        settings.setValue("source", str(self.home))
        settings.setValue("output", str(self.output))
        settings.setValue("formats", "md")
        settings.sync()
        for owner, name, result in (
            (QMessageBox, "warning", QMessageBox.Ok),
            (QMessageBox, "information", QMessageBox.Ok),
            (QDesktopServices, "openUrl", False),
        ):
            guard = patch.object(owner, name, return_value=result)
            guard.start()
            self.addCleanup(guard.stop)
        self.w = main.Window(settings)
        self.addCleanup(self.drop_window)
        self.w.setAttribute(Qt.WA_DontShowOnScreen)
        self.w.show()
        self.wait(lambda: self.w.worker is None and bool(self.w.threads))

    def add_local(self, uid, prompt, archived=False):
        folder = self.home / ("archived_sessions" if archived else "sessions")
        folder.mkdir(exist_ok=True)
        events = [
            ("session_meta", dict(id=uid, source="vscode", cwd=str(self.home.parent))),
            ("response_item", dict(type="message", role="user",
                                   content=[dict(type="input_text", text=prompt)])),
            ("response_item", dict(type="message", role="assistant", phase="final_answer",
                                   content=[dict(type="output_text", text="合成正文 " + uid)])),
        ]
        with (folder / f"rollout-{uid}.jsonl").open("w", encoding="utf-8") as log:
            for kind, detail in events:
                log.write(json.dumps(dict(type=kind, payload=detail,
                                          timestamp="2026-01-02T03:04:05Z")) + "\n")

    def add_chat(self, uid, title):
        self.writer.execute("""
            INSERT INTO local_thread_catalog (
                host_id, thread_id, display_title, source_created_at, source_updated_at,
                source_kind, observation_sequence, source_recency_at, conversation_origin
            ) VALUES (?, ?, ?, ?, ?, 'chatgpt', 1, ?, 'tpp')
        """, (HOST, uid, title, EPOCH, EPOCH + 60, EPOCH + 60))
        self.writer.commit()

    def wait(self, predicate):
        end = time.monotonic() + 8
        while time.monotonic() < end:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(.005)
        self.fail("Timed out waiting for synthetic catalog UI: " + self.w.status.text())

    def drop_window(self):
        if self.w.worker:
            self.w.cancel()
            self.wait(lambda: self.w.worker is None)
        if self.w.feedback:
            self.w.feedback.accept()
        self.w.close()
        self.w.deleteLater()
        self.app.processEvents()

    def displayed(self):
        return [self.w.list.item(i).data(Qt.UserRole) for i in range(self.w.list.count())]

    def test_refresh_button_resets_search_and_tab_and_reads_live_changes(self):
        self.assertCountEqual([t.id for t in self.displayed()], [LOCAL, OLD_LOCAL, CHAT])
        self.w.tabs.button(2).click()
        self.w.search.setText("不存在的测试词")
        self.assertEqual(self.displayed(), [])
        self.add_local(NEXT_LOCAL, "新增本地提问")
        self.add_chat(NEXT_CHAT, "新增云端标题")
        self.writer.execute("UPDATE local_thread_catalog SET display_title=?, "
                            "observation_sequence=2 WHERE thread_id=?", ("重命名后的标题", CHAT))
        self.writer.commit()
        refresh = next(b for b in self.w.top.findChildren(QPushButton) if "刷新" in b.text())
        refresh.click()
        self.wait(lambda: self.w.worker is None)
        self.assertEqual(self.w.search.text(), "")
        self.assertEqual(self.w.tabs.checkedId(), 0)
        rows = self.displayed()
        self.assertCountEqual([t.id for t in rows], [LOCAL, OLD_LOCAL, NEXT_LOCAL, CHAT, NEXT_CHAT])
        self.assertEqual({t.id: t.title for t in rows if t.source == "chatgpt"},
                         {CHAT: "重命名后的标题", NEXT_CHAT: "新增云端标题"})
        self.assertCountEqual([t.id for t in rows if t.available], [LOCAL, OLD_LOCAL, NEXT_LOCAL])

    def test_only_cloud_titles_cannot_start_an_export(self):
        self.w.search.setText("云端原始标题")
        self.assertEqual([t.id for t in self.displayed()], [CHAT])
        # Simulate declining the missing-body import chooser. The row must not
        # become selected when the user opens it to inspect sync instructions.
        visible = self.w.list.visualItemRect(self.w.list.item(0))
        with patch.object(main.sync_dialog, "choose", return_value=[]) as choose:
            QTest.mouseClick(self.w.list.viewport(), Qt.LeftButton, pos=visible.center())
            choose.assert_called_once_with(self.w, self.displayed()[0])
        self.assertFalse(self.w.list.checked)
        self.w.pick_all()
        self.assertFalse(self.w.list.checked)
        self.assertFalse(self.w.start.isEnabled())
        self.w.start.click()
        self.app.processEvents()
        self.assertIsNone(self.w.worker)
        self.assertIsNone(self.w.feedback)
        self.assertFalse(self.output.exists())

    def test_failed_pairing_offers_local_import_and_refresh_does_not_reconnect(self):
        archive=self.home.parent/"合成数据.zip"
        entry=dict(id=CHAT,title="合成历史",create_time=EPOCH,update_time=EPOCH+120,
                   is_archived=True,current_node="a",mapping={
                       "u":dict(parent=None,message=dict(author=dict(role="user"),
                                content=dict(parts=["问题示例"]))),
                       "a":dict(parent="u",message=dict(author=dict(role="assistant"),
                                content=dict(parts=["答复示例"])))})
        with zipfile.ZipFile(archive,"w") as z:
            z.writestr("conversations-000.json",json.dumps([entry]))
        sync=main.desktop_sync
        def failed(*args,**kwargs):
            sync.save_state(self.home,dict(blocked="UNAVAILABLE-BOTH"))
            return sync.Report(problem=sync.BLOCKED["UNAVAILABLE-BOTH"])
        dialogs=[]
        def handle(dlg):
            buttons={b.text():b for b in dlg.findChildren(QPushButton)}
            dialogs.append((list(buttons)," ".join(t.text() for t in dlg.findChildren(QLabel))))
            buttons["选择数据文件"].click()
            return dlg.result()
        with (patch.object(main.catalog,"_protect",side_effect=lambda b,read=False:b[::-1]),
              patch.object(sync,"installed_cli",return_value=self.home/"mock.exe"),
              patch.object(sync,"run",side_effect=failed) as run,
              patch.object(sync,"connect") as connect,
              patch.object(QDialog,"exec",handle),
              patch.object(QFileDialog,"getOpenFileNames",return_value=([str(archive)],""))):
            self.w.desktop_refresh()
            self.wait(lambda: self.w.worker is None)
            self.assertEqual(len(dialogs),1)
            self.assertIn("重新检测",dialogs[0][0])
            self.assertIn("暂时无法同步",dialogs[0][1])
            self.assertIn("导出数据",dialogs[0][1])
            self.w.refresh_btn.click()
            self.wait(lambda: self.w.worker is None)
            self.assertIn("未同步 ChatGPT",self.w.status.text())
            run.assert_called_once()
            connect.assert_not_called()
            chat,=[r for r in self.displayed() if r.id==CHAT]
            self.assertTrue(chat.archived and chat.available)
            self.w.search.setText(chat.title)
            self.w.pick_all()
            self.assertEqual(self.w.list.checked,{CHAT})
            self.w.start.click()
            self.wait(lambda:self.w.worker is None and self.w.last is not None)
            self.assertEqual(self.w.last.written,1)
            doc,=self.output.glob("*.md")
            data=doc.read_text("utf-8")
            self.assertIn("问题示例",data)
            self.assertIn("答复示例",data)

    def test_custom_source_can_return_to_default_and_select_sessions_directly(self):
        sub=self.home/"archived_sessions"
        with patch.object(QFileDialog,"getExistingDirectory",return_value=str(sub)):
            self.w.change_source()
            self.wait(lambda:self.w.worker is None)
        self.assertEqual(self.w.home,self.home)
        custom=self.home.parent/"external"
        (custom/"sessions").mkdir(parents=True)
        self.w.use_source(custom)
        self.wait(lambda:self.w.worker is None)
        self.assertTrue(self.w.sync_entry.isVisible())
        with patch.object(main.sync_dialog,'choose',return_value='default'):
            self.w.sync_entry.click()
            self.wait(lambda:self.w.worker is None)
        self.assertEqual(self.w.home,self.home)
        self.assertIn(LOCAL,[r.id for r in self.displayed()])

    def test_refresh_drops_selection_if_only_the_catalog_entry_remains(self):
        self.add_chat(LOCAL, "本地文件已移走的记录")
        self.w.search.setText("本地原始提问")
        self.w.pick_all()
        self.assertEqual(self.w.list.checked, {LOCAL})
        log = self.home / "sessions" / f"rollout-{LOCAL}.jsonl"
        log.rename(self.home / "outside-sessions.jsonl")
        self.w.reload()
        self.wait(lambda: self.w.worker is None)
        rows = [t for t in self.displayed() if t.id == LOCAL]
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0].source, rows[0].available), ("chatgpt", False))
        self.assertFalse(self.w.list.checked)
        self.assertFalse(self.w.start.isEnabled())

    def test_select_all_after_refresh_only_writes_local_transcripts(self):
        self.add_chat(NEXT_CHAT, "第二条只有标题的云端记录")
        self.add_local(NEXT_LOCAL, "新增本地提问")
        self.w.reload()
        self.wait(lambda: self.w.worker is None)
        self.assertEqual(len(self.displayed()), 5)
        self.w.pick_all()
        self.assertEqual(self.w.list.checked, {LOCAL, OLD_LOCAL, NEXT_LOCAL})
        self.assertTrue(self.w.start.isEnabled())
        self.w.start.click()
        self.wait(lambda: self.w.worker is None and self.w.last is not None)
        result = self.w.last
        self.assertEqual((result.total, result.processed, result.written), (3, 3, 3))
        self.assertFalse(result.errors)
        docs = list(self.output.glob("*.md"))
        self.assertEqual(len(docs), 3)
        texts = "\n".join(p.read_text(encoding="utf-8") for p in docs)
        for uid in (LOCAL, OLD_LOCAL, NEXT_LOCAL):
            self.assertIn("合成正文 " + uid, texts)
        self.assertNotIn("云端", texts)


if __name__ == "__main__":
    unittest.main()
