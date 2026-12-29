"""End-to-end local export tests. Only the browser print boundary is replaced."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

import exporter
import reader


def fake_print(html, output):
    """Make a deterministic marker from the real HTML, without launching a browser."""
    output.write_bytes(b"%PDF-mock\n" + hashlib.sha256(html.encode()).hexdigest().encode())


class TestExportBatch(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / "source"
        self.home.mkdir()
        self.out = self.root / "测试归档"
        printer = patch.object(exporter.printing, "print_pdf", side_effect=fake_print)
        self.print_pdf = printer.start()
        self.addCleanup(printer.stop)

    def thread(self, number=1, title="测试对话", image=None):
        key = f"10000000-1234-4321-a000-{number:012d}"
        path = self.home / f"rollout-{key}.jsonl"
        item = reader.Thread(key, title, path, 1735689600, 1735689600, False,
                             str(self.home), "test-model")
        self.turn(item, f"样例问题 {number}", "表格内容\n\n|项目|数量|\n|---|---|\n|甲|2|", image)
        return item

    def turn(self, item, question, answer, image=None):
        with item.path.open("a", encoding="utf-8") as f:
            for role, body in (("user", question), ("assistant", answer)):
                content = [{"type": "input_text" if role == "user" else "output_text",
                            "text": body}]
                if role == "user" and image:
                    content.append({"type": "input_image", "image_url": str(image)})
                payload = {"type": "message", "role": role, "content": content}
                if role == "assistant":
                    payload["phase"] = "final_answer"
                event = {"timestamp": "2025-01-01T01:23:00Z",
                         "type": "response_item", "payload": payload}
                f.write(json.dumps(event, ensure_ascii=False) + "\n")

    def export(self, items, formats=("md", "html", "pdf"), **kwargs):
        return exporter.export_batch(items, self.out, formats, self.home, **kwargs)

    def document(self, suffix):
        files = list(self.out.glob("*." + suffix))
        self.assertEqual(len(files), 1)
        return files[0]

    @staticmethod
    def mark(path):
        # Avoid sleep and false positives on file systems with coarse time resolution.
        os.utime(path, (946684800, 946684800))
        return path.stat().st_mtime_ns, path.read_bytes()

    def test_first_export_and_noop_rerun(self):
        item = self.thread()
        source = self.mark(item.path)
        summary = self.export([item, item])
        self.assertFalse(summary.errors)
        self.assertEqual((summary.total, summary.processed, summary.written), (1, 1, 3))
        md, html, pdf = (self.document(ext) for ext in ("md", "html", "pdf"))
        self.assertIn("样例问题 1", md.read_text("utf-8"))
        self.assertIn("<table>", html.read_text("utf-8"))
        self.assertEqual(self.print_pdf.call_args.args[0], html.read_text("utf-8"))
        self.assertTrue(pdf.read_bytes().startswith(b"%PDF-mock"))
        before = {p: self.mark(p) for p in (md, html, pdf)}
        with patch.object(reader, "read", side_effect=AssertionError("unchanged source read")):
            again = self.export([item])
        self.assertFalse(again.errors)
        self.assertEqual((again.skipped, again.written, again.updated), (3, 0, 0))
        self.print_pdf.assert_called_once()
        for p, snapshot in before.items():
            self.assertEqual((p.stat().st_mtime_ns, p.read_bytes()), snapshot)
        self.assertEqual((item.path.stat().st_mtime_ns, item.path.read_bytes()), source)

    def test_update_one_format_then_catch_up_others(self):
        item = self.thread()
        self.export([item])
        html, pdf = self.document("html"), self.document("pdf")
        old = {p: self.mark(p) for p in (html, pdf)}
        self.turn(item, "追加的问题", "第二次答复")
        only_md = self.export([item], ["md"])
        self.assertFalse(only_md.errors)
        self.assertEqual((only_md.updated, only_md.written), (1, 0))
        self.assertIn("第二次答复", self.document("md").read_text("utf-8"))
        self.print_pdf.assert_called_once()
        for p, state in old.items():
            self.assertEqual((p.stat().st_mtime_ns, p.read_bytes()), state)
        catch_up = self.export([item])
        self.assertFalse(catch_up.errors)
        self.assertEqual((catch_up.updated, catch_up.skipped), (2, 1))
        self.assertIn("第二次答复", html.read_text("utf-8"))
        self.assertNotEqual(pdf.read_bytes(), old[pdf][1])
        self.assertEqual(self.print_pdf.call_count, 2)
        # A new log event that does not change visible messages must not trigger printing.
        with item.path.open("a", encoding="utf-8") as f:
            f.write('{"type":"event_msg","payload":{"type":"token_count"}}\n')
        after = self.export([item])
        self.assertFalse(after.errors)
        self.assertEqual(after.skipped, 3)
        self.assertEqual(self.print_pdf.call_count, 2)

    def test_manual_edits_preserved_other_formats_continue(self):
        item = self.thread()
        self.export([item])
        md = self.document("md")
        md.write_text("个人笔记，禁止覆盖", encoding="utf-8")
        before = self.mark(md)
        self.turn(item, "新问题", "新答复")
        result = self.export([item])
        self.assertEqual(len(result.errors), 1)
        self.assertIn(md.name, result.errors[0])
        self.assertEqual((md.stat().st_mtime_ns, md.read_bytes()), before)
        self.assertEqual(result.updated, 2)
        self.assertIn("新答复", self.document("html").read_text("utf-8"))

    def test_distinct_threads_with_same_title_and_creation_date(self):
        items = [self.thread(n, '同名 / 对话:*?') for n in (1, 2)]
        result = self.export(items, ["md"])
        self.assertFalse(result.errors)
        self.assertEqual(result.written, 2)
        paths = list(self.out.glob("*.md"))
        self.assertEqual(len(paths), 2)
        contents = [p.read_text("utf-8") for p in paths]
        for n in (1, 2):
            self.assertEqual(sum(f"样例问题 {n}" in text for text in contents), 1)
        self.assertEqual(self.export(items[::-1], ["md"]).skipped, 2)

    def test_missing_source_and_print_error_isolated_with_retry(self):
        bad, first, second = [self.thread(n) for n in (1, 2, 3)]
        bad.path.unlink()

        def flaky(html, output):
            if "样例问题 2" in html:
                output.write_bytes(b"truncated")
                raise RuntimeError("模拟打印失败")
            fake_print(html, output)

        self.print_pdf.side_effect = flaky
        result = self.export([bad, first, second])
        self.assertEqual((result.processed, result.written, len(result.errors)), (3, 5, 2))
        self.assertIn("模拟打印失败", " ".join(result.errors))
        self.assertTrue(self.document("pdf").read_bytes().startswith(b"%PDF-mock"))
        self.assertFalse(list(self.out.glob(".codex-pdf-*")))
        self.print_pdf.side_effect = fake_print
        retry = self.export([first, second])
        self.assertFalse(retry.errors)
        self.assertEqual((retry.written, retry.skipped), (1, 5))

    def test_missing_image_appears_then_exported_copy_is_restored(self):
        picture = self.home / "示例图片.png"
        item = self.thread(image=picture)
        missing = self.export([item])
        self.assertFalse(missing.errors)
        self.assertTrue(missing.notices)
        self.assertNotIn("data:image/png;base64,", self.document("html").read_text("utf-8"))
        Image.new("RGB", (6, 4), "seagreen").save(picture)
        found = self.export([item])
        self.assertFalse(found.errors)
        self.assertEqual(found.updated, 3)
        self.assertFalse(found.notices)
        asset, = (self.out / "assets").glob("*.png")
        self.assertEqual(asset.read_bytes(), picture.read_bytes())
        self.assertIn("assets/" + asset.name, self.document("md").read_text("utf-8"))
        self.assertIn("data:image/png;base64,", self.document("html").read_text("utf-8"))
        before = self.mark(self.document("md"))
        asset.unlink()
        repaired = self.export([item])
        self.assertFalse(repaired.errors)
        self.assertEqual(asset.read_bytes(), picture.read_bytes())
        md = self.document("md")
        self.assertEqual((md.stat().st_mtime_ns, md.read_bytes()), before)
        self.assertEqual(self.print_pdf.call_count, 2)
        asset.write_bytes(b"user edit")
        conflict = self.export([item])
        self.assertEqual(len(conflict.errors), 1)
        self.assertEqual(asset.read_bytes(), b"user edit")

    def test_concurrent_pdf_edit_is_preserved(self):
        item = self.thread()
        self.export([item], ["pdf"])
        pdf = self.document("pdf")
        self.turn(item, "再打印", "已修改")

        def edit_while_printing(html, stage):
            pdf.write_bytes(b"manual edit during print")
            fake_print(html, stage)

        self.print_pdf.side_effect = edit_while_printing
        result = self.export([item], ["pdf"])
        self.assertEqual(len(result.errors), 1)
        self.assertEqual(pdf.read_bytes(), b"manual edit during print")
        self.assertFalse(list(self.out.glob(".codex-pdf-*")))

    def test_source_folder_rejected_and_cancel_is_resumable(self):
        item = self.thread()
        with self.assertRaises(ValueError):
            exporter.export_batch([item], self.home / "output", ["md"], self.home)
        self.assertFalse((self.home / "output").exists())
        second = self.thread(2)
        result = self.export([item, second], cancelled=lambda: bool(self.print_pdf.call_count))
        self.assertTrue(result.stopped)
        self.assertEqual(result.written, 3)
        retry = self.export([item, second])
        self.assertFalse(retry.errors)
        self.assertEqual((retry.written, retry.skipped), (3, 3))


if __name__ == "__main__":
    unittest.main()
