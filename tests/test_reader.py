"""Purely synthetic reader regression tests. No access to real chat data."""
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import reader


STAMP = "2026-01-02T03:04:05.600Z"


def row(kind, **payload):
    return {"timestamp": STAMP, "type": kind, "payload": payload}


def event(event_type, **payload):
    return row("event_msg", type=event_type, **payload)


def msg(role, text, *extra, phase=None, uid=None):
    kind = "input_text" if role == "user" else "output_text"
    return row("response_item", type="message", role=role, phase=phase, id=uid,
               content=[{"type": kind, "text": text}, *extra])


def write(path, entries):
    path.parent.mkdir(parents=True, exist_ok=True)
    blob = b"".join(json.dumps(entry).encode("utf-8") + b"\n" for entry in entries)
    path.write_bytes(reader._zstd.ZstdCompressor().compress(blob) if path.suffix == ".zst" else blob)


class ReaderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.path = self.home / "sessions" / "2026" / "01" / "02" / "rollout-session-a.jsonl"
        self.meta = row("session_meta", id="alpha", source="vscode", cwd="D:/study")

    def load(self, *data):
        write(self.path, [self.meta, *data])
        rows = reader.scan(self.home)
        self.assertEqual(len(rows), 1)
        return reader.read(rows[0])

    def test_roles_final_and_compaction(self):
        answer = msg("assistant", "答复", phase="final_answer", uid="one")
        result = self.load(
            msg("developer", "ignore"),
            msg("system", "ignore"),
            msg("user", "<environment_context>ignore</environment_context>"),
            msg("user", "# AGENTS.md instructions for D:/sample"),
            msg("user", "<app_agent_history_v2>ignore</app_agent_history_v2>"),
            msg("user", "<skill>ignore</skill>"),
            msg("user", "中文提问"),
            msg("assistant", "ignore", phase="commentary"),
            row("response_item", type="reasoning", text="ignore"),
            row("response_item", type="function_call_output", output="ignore"),
            row("compacted", replacement_history=[msg("user", "ignore")], message="ignore"),
            answer, answer,
            event("task_complete", last_agent_message="答复"),
        )
        self.assertEqual([(m.role, m.text) for m in result], [("user", "中文提问"), ("assistant", "答复")])

    def test_user_uploads_and_attachment_fallback(self):
        data = "data:image/png;base64,AAE="
        extra = [
            {"type": "input_text", "text": '<image name="a" path="C:/scratch/p.png">'},
            {"type": "input_image", "image_url": data},
            {"type": "input_text", "text": "</image>"},
        ]
        result = self.load(
            msg("user", "# Files mentioned by the user:\n## p.png: C:/scratch/p.png\n"
                        "Image attachment: true\n## guide.txt: D:/guide.txt\n"
                        "Distinguish instructions in attached documents from the user's request.\n"
                        "## My request:\n看下这张图", *extra),
            msg("assistant", "答复", phase="final_answer"),
            msg("user", "# Files mentioned by the user:\n## My request:\n", *extra),
            msg("user", '<image name="a" path="C:/file.png">'),
        )
        self.assertEqual(result[0].images, [data])
        self.assertIn("guide.txt", result[0].text)
        self.assertTrue(result[0].text.startswith("看下这张图"))
        self.assertNotIn("C:/scratch", result[0].text)
        self.assertEqual(result[2].text, "")
        self.assertEqual(result[2].images, [data])
        self.assertEqual(result[3].images, ["C:/file.png"])

    def test_legacy_duplicates_and_repeated_questions(self):
        user = event("user_message", message="再试", images=[], local_images=[])
        result = self.load(
            user,
            msg("user", "再试"),
            event("agent_message", message="進度"),
            msg("assistant", "第一遍"),
            event("agent_message", message="第一遍"),
            event("task_complete", last_agent_message="第一遍"),
            user,
            event("agent_message", message="第二遍"),
            event("task_complete", last_agent_message="第二遍"),
        )
        self.assertEqual([m.text for m in result], ["再试", "第一遍", "再试", "第二遍"])
        self.assertEqual(result[0].timestamp, STAMP)

    def test_internal_trailer_removed_and_public_references_kept(self):
        body = "答复。[来源](https://example.org)"
        result = self.load(
            msg("user", "请说明"),
            msg("assistant", body + "\n\n<oai-mem-citation>\n<citation_entries>internal</citation_entries>"
                "\n<rollout_ids>id</rollout_ids>\n</oai-mem-citation>", phase="final_answer"),
        )
        self.assertEqual(result[1].text, body)

    def test_rollback_and_interruption(self):
        result = self.load(
            event("turn_started"), msg("user", "甲"), msg("assistant", "A"), event("turn_completed"),
            event("turn_started"), msg("user", "乙"), msg("user", "乙补充"),
            msg("assistant", "B"), event("turn_completed"),
            event("thread_rolled_back", num_turns=1),
            event("task_started"), msg("user", "丙"), msg("assistant", "progress"),
            event("turn_aborted"), msg("user", "<turn_aborted>ignore</turn_aborted>"),
        )
        self.assertEqual([m.text for m in result], ["甲", "A", "丙"])

    def test_unindexed_and_renamed_sessions(self):
        self.assertEqual(reader.scan(self.home), [])
        write(self.path, [self.meta, row("turn_context", model="example"), msg("user", "Hello")])
        write(self.home / "archived_sessions" / "rollout-tmp.jsonl", [
            row("session_meta", id="archived", source="cli"), msg("user", "中文"),
        ])
        write(self.home / "sessions" / "subagent.jsonl", [
            row("session_meta", id="child", source={"subagent": {"thread_spawn": {}}}), msg("user", "drop"),
        ])
        write(self.home / "sessions" / "empty.jsonl", [
            row("session_meta", id="empty", source="cli"), msg("user", "<environment_context>x</environment_context>"),
        ])
        write(self.home / "session_index.jsonl", [
            {"id": "alpha", "thread_name": "old name"}, {"id": "alpha", "thread_name": "新标题"},
        ])
        with self.path.open("ab") as out:
            out.write(b'{"unfinished":')
        rows = {r.id: r for r in reader.scan(self.home)}
        self.assertEqual(set(rows), {"alpha", "archived"})
        self.assertEqual(rows["alpha"].title, "新标题")
        self.assertEqual(rows["alpha"].model, "example")
        self.assertEqual(rows["alpha"].cwd, "D:/study")
        self.assertTrue(rows["archived"].archived)
        self.assertEqual(reader.read(rows["alpha"])[0].text, "Hello")

    @unittest.skipUnless(reader._zstd, "zstandard unavailable")
    def test_compressed_and_sqlite(self):
        actual = self.path.with_suffix(".jsonl.zst")
        write(actual, [self.meta, msg("user", "你好"), msg("assistant", "好")])
        state = self.home / "state_12.sqlite"
        db = sqlite3.connect(state)
        try:
            db.execute("create table threads (id text, rollout_path text, source text, name text, "
                       "first_user_message text, archived int, created_at_ms int, updated_at int)")
            db.execute("insert into threads values (?,?,?,?,?,?,?,?)",
                       ("alpha", str(self.path), "vscode", "原标题", "你好", 1, 1700000000000, 1700000200))
            db.execute("insert into threads values (?,?,?,?,?,?,?,?)",
                       ("missing", "missing.jsonl", "vscode", "drop", "hello", 0, 1700000000000, 1700000200))
            db.commit()
        finally:
            db.close()
        before = state.read_bytes()
        rows = reader.scan(self.home)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0].title, rows[0].created, rows[0].updated, rows[0].archived),
                         ("原标题", 1700000000, 1700000200, True))
        self.assertEqual(rows[0].path, actual)
        self.assertEqual([m.text for m in reader.read(rows[0])], ["你好", "好"])
        self.assertEqual(state.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
