"""Offline checks of the desktop catalog and locally exportable Codex logs."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import catalog
import reader


LOCAL = "01111111-1111-7111-8111-111111111111"
CHAT = "62222222-2222-4222-8222-222222222222"
CHILD = "03333333-3333-7333-8333-333333333333"
HOST = "chatgpt:" + "a" * 66
EPOCH = 1767323045
SCHEMA = """
    CREATE TABLE local_thread_catalog (
        host_id TEXT NOT NULL, thread_id TEXT NOT NULL,
        display_title TEXT NOT NULL, source_created_at REAL NOT NULL,
        source_updated_at REAL NOT NULL, cwd TEXT, source_kind TEXT NOT NULL,
        source_detail TEXT, model_provider TEXT, git_branch TEXT,
        observation_sequence INTEGER NOT NULL,
        missing_candidate INTEGER NOT NULL DEFAULT 0 CHECK (missing_candidate IN (0,1)),
        thread_source TEXT, source_recency_at REAL NOT NULL DEFAULT 0,
        pending_observed_title INTEGER NOT NULL DEFAULT 0,
        project_id TEXT, conversation_origin TEXT, trial_conversation_type TEXT,
        chatgpt_async_status INTEGER, originator TEXT,
        PRIMARY KEY(host_id, thread_id)
    )
"""


class CatalogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "模拟目录" / ".codex"
        self.db = self.home / "sqlite" / "codex.db"
        self.local = self.log(LOCAL, "vscode", "本地提问")
        self.log(CHILD, {"subagent": {"thread_spawn": {"parent_thread_id": LOCAL}}}, "子任务")

    def log(self, uid, source, prompt):
        path = self.home / "sessions" / "2026" / "01" / "02" / f"rollout-{uid}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        items = [
            ("session_meta", dict(id=uid, source=source, cwd=str(self.home.parent))),
            ("response_item", dict(type="message", role="user",
                                   content=[dict(type="input_text", text=prompt)])),
        ]
        path.write_text("".join(json.dumps(dict(type=kind, payload=data,
                           timestamp="2026-01-02T03:04:05Z")) + "\n"
                           for kind, data in items), encoding="utf-8")
        os.utime(path, (EPOCH, EPOCH))
        return path

    def connect(self):
        self.db.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db)
        self.addCleanup(conn.close)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(SCHEMA)
        conn.commit()
        return conn

    @staticmethod
    def insert(conn, uid=CHAT, title="新建的普通对话", origin="tpp", missing=0):
        conn.execute("""
            INSERT INTO local_thread_catalog (
                host_id, thread_id, display_title, source_created_at,
                source_updated_at, source_kind, observation_sequence,
                source_recency_at, conversation_origin, missing_candidate
            ) VALUES (?, ?, ?, ?, ?, 'chatgpt', 1, ?, ?, ?)
        """, (HOST, uid, title, EPOCH + 60.5, EPOCH + 80.2, EPOCH + 80.2, origin, missing))
        conn.commit()

    def test_local_only_and_missing_catalog_keeps_child_hidden(self):
        self.assertEqual([r.id for r in reader.scan(self.home)], [LOCAL])
        rows = catalog.scan(self.home)
        self.assertEqual([r.id for r in rows], [LOCAL])
        self.assertEqual(rows[0].source, "codex")
        self.assertTrue(rows[0].available)
        self.assertFalse(self.db.exists())

    def test_refresh_after_insert_and_rename_in_live_wal(self):
        writer = self.connect()
        self.assertEqual([r.id for r in catalog.scan(self.home)], [LOCAL])
        self.insert(writer)
        rows = catalog.scan(self.home)
        self.assertCountEqual([r.id for r in rows], [LOCAL, CHAT])
        chat = next(r for r in rows if r.id == CHAT)
        self.assertEqual((chat.title, chat.source, chat.available),
                         ("新建的普通对话", "chatgpt", False))
        writer.execute("""UPDATE local_thread_catalog SET
            display_title='用户改名后的对话', source_updated_at=source_updated_at+20,
            source_recency_at=source_recency_at+20,
            observation_sequence=2 WHERE thread_id=?""", (CHAT,))
        writer.commit()
        refreshed = catalog.scan(self.home)
        self.assertCountEqual([r.id for r in refreshed], [LOCAL, CHAT])
        self.assertEqual([r.title for r in refreshed if r.id == CHAT], ["用户改名后的对话"])
        self.assertEqual([r.id for r in reader.scan(self.home)], [LOCAL])

    def test_missing_candidates_do_not_resurface(self):
        writer = self.connect()
        self.insert(writer, missing=1)
        self.assertEqual([r.id for r in catalog.scan(self.home)], [LOCAL])
        writer.execute("UPDATE local_thread_catalog SET missing_candidate=0")
        writer.commit()
        self.assertCountEqual([r.id for r in catalog.scan(self.home)], [LOCAL, CHAT])
        writer.execute("UPDATE local_thread_catalog SET missing_candidate=1")
        writer.commit()
        self.assertEqual([r.id for r in catalog.scan(self.home)], [LOCAL])

    def test_matching_local_transcript_wins_over_catalog(self):
        writer = self.connect()
        self.insert(writer, uid=LOCAL, title="重复的目录占位符", origin=None)
        self.insert(writer, origin=None)
        rows = catalog.scan(self.home)
        self.assertCountEqual([r.id for r in rows], [LOCAL, CHAT])
        local = next(r for r in rows if r.id == LOCAL)
        self.assertTrue(local.available)
        self.assertEqual((local.source, local.path), ("codex", self.local))
        self.assertEqual([m.text for m in reader.read(local)], ["本地提问"])
        self.assertFalse(next(r for r in rows if r.id == CHAT).available)


if __name__ == "__main__":
    unittest.main()
