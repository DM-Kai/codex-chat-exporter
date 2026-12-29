"""Synthetic ChatGPT official-style JSON and ZIP import tests."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZIP_DEFLATED

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import chat_import


UTC = 1704067200


def message(parent, role, text, **extra):
    payload = dict(author={"role": role}, content={"content_type": "text", "parts": [text]},
                   create_time=UTC, status="finished_successfully", recipient="all", metadata={})
    payload.update(extra)
    return {"parent": parent, "message": payload}


def chat(uid):
    return {
        "id": uid, "title": "项目   笔记", "create_time": UTC - 100.5,
        "update_time": UTC + 120.9, "is_archived": True,
        "mapping": {
            "origin": {"parent": None, "message": None},
            "root": message("origin", "system", "系统"),
            "hidden": message("root", "user", "内部资料", metadata={"is_visually_hidden_from_conversation": True}),
            "u": message("hidden", "user", "问题"),
            "first": message("u", "assistant", "不再使用的旧分支"),
            "why": message("u", "assistant", "隐藏信息", channel="analysis"),
            "comment": message("why", "assistant", "进度", metadata={"phase": "commentary"}),
            "call": message("comment", "assistant", "调用", recipient="some_tool"),
            "tool": message("call", "tool", "输出"),
            "a": message("tool", "assistant", "### 答案\n\n~~~python\nprint(1)\n~~~",
                         channel="final", create_time=(UTC + 1)*1000),
        },
        "current_node": "a",
    }


class ChatImportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.path = self.base / "conversations.json"

    def write(self, *items):
        self.path.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8-sig")
        return self.path

    def test_current_branch_and_visible_text_only(self):
        self.write(chat("a"), chat("b"))
        original = self.path.read_bytes()
        self.assertEqual(chat_import.load(self.path, {"b", "not-found"}), {"b": [
            {"role":"user", "text":"问题", "timestamp":"2024-01-01T00:00:00Z"},
            {"role":"assistant", "text":"### 答案\n\n~~~python\nprint(1)\n~~~",
             "timestamp":"2024-01-01T00:00:01Z"},
        ]})
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(chat_import.load(self.path, set()), {})

    def test_cross_machine_records_do_not_require_local_ids(self):
        item = chat("remote-1")
        item["conversation_id"] = item.pop("id")
        item2 = chat("remote-2")
        for k in ("create_time", "update_time", "title", "is_archived"):
            item2.pop(k)
        self.write(item, item2)
        rows = list(chat_import.records(self.path))
        self.assertEqual(len(rows), 2)
        self.assertEqual(set(rows[0]), {"id","title","created","updated","archived","messages"})
        self.assertEqual(rows[0]["id"], "remote-1")
        self.assertEqual(rows[0]["title"], "项目 笔记")
        self.assertEqual(rows[0]["created"], int(UTC-100.5))
        self.assertEqual(rows[0]["updated"], UTC+120)
        self.assertTrue(rows[0]["archived"])
        self.assertEqual((rows[1]["created"],rows[1]["updated"],rows[1]["title"]), (UTC,UTC+1,"问题"))
        self.assertFalse(rows[1]["archived"])
        self.assertEqual(set(chat_import.load(self.path)), {"remote-1", "remote-2"})

    def test_shards_and_zip_read_only_no_path_extraction(self):
        self.path = self.base / "conversations-000.json"
        self.write(chat("a"))
        self.assertEqual(set(chat_import.load(self.path)), {"a"})
        package = self.base / "导出包.zip"
        with ZipFile(package, "w", compression=ZIP_DEFLATED) as writer:
            writer.writestr("data/conversations-000.json", self.path.read_bytes())
            writer.writestr("data/conversations-001.json", json.dumps([chat("a"),chat("b")]))
            writer.writestr("../conversations.json", json.dumps([chat("malicious")]))
            writer.writestr("arbitrary/assets.json", "malformed")
            writer.writestr("file-a.png", b"\0\1")
        before = set(self.base.rglob("*"))
        with patch.object(ZipFile, "extract", side_effect=AssertionError("No extraction")), \
                patch.object(ZipFile, "extractall", side_effect=AssertionError("No extraction")):
            self.assertEqual([r["id"] for r in chat_import.records(package)], ["a","b"])
            self.assertEqual(set(chat_import.load(package, {"b"})), {"b"})
        self.assertEqual(set(self.base.rglob("*")), before)

    def test_image_pointer_becomes_marker(self):
        item = chat("img")
        item["mapping"]["u"]["message"]["content"] = {
            "content_type": "multimodal_text",
            "parts": ["查看图片", {"content_type":"image_asset_pointer","asset_pointer":"file-service://secret"}],
        }
        item["mapping"]["u"]["message"]["metadata"]["attachments"] = [{"mime_type":"image/png"}]
        item["mapping"]["a"]["message"]["content"] = {
            "content_type": "image_asset_pointer", "asset_pointer":"file-service://private"
        }
        self.write(item)
        messages = chat_import.load(self.path)["img"]
        self.assertEqual(len(messages),2)
        self.assertIn("查看图片", messages[0]["text"])
        for m in messages:
            self.assertEqual(m["text"].count("图片未导入"),1)
            self.assertNotIn("file-service",m["text"])

    def test_incomplete_or_ambiguous_branches_are_not_merged(self):
        broken = chat("broken")
        broken["mapping"]["root"]["parent"] = "a"
        unrelated = chat("bad-id")
        unrelated["current_node"] = "missing"
        multi = chat("ambiguous")
        multi.pop("current_node")
        single = chat("single")
        single.pop("current_node")
        del single["mapping"]["first"]
        self.write(broken, unrelated, multi, single)
        self.assertEqual(set(chat_import.load(self.path)), {"single"})

    def test_large_item_across_chunk_boundary(self):
        item = chat("long")
        body = ('中文 "text" [a,b] {test}\n' * 17000).rstrip()
        item["mapping"]["a"]["message"]["content"]["parts"] = [body]
        self.write(item,chat("second"))
        rows = list(chat_import.records(self.path))
        self.assertEqual(rows[0]["messages"][-1]["text"],body)
        self.assertEqual(rows[1]["id"],"second")

    def test_invalid_zip_and_json(self):
        path = self.base / "bad.zip"
        with ZipFile(path,"w") as archive:
            archive.writestr("data.json","[]")
        with self.assertRaises(ValueError):
            chat_import.load(path)
        self.path.write_text('[{"id":',encoding="utf-8")
        with self.assertRaises(ValueError):
            chat_import.load(self.path)


if __name__ == "__main__":
    unittest.main()
