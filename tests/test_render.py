"""Synthetic inputs only. No desktop chat data, network or browser is needed."""
import base64
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image
import render


class Tags(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.tags = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))


def turn(text, *images, role="assistant"):
    return SimpleNamespace(role=role, text=text, timestamp="2025-01-01T10:10:23Z",
                           images=images)


class ExportDocuments(unittest.TestCase):
    def setUp(self):
        dest = TemporaryDirectory()
        self.addCleanup(dest.cleanup)
        self.root = Path(dest.name)
        self.cwd = self.root / "中文 & Space"
        self.cwd.mkdir()
        self.thread = SimpleNamespace(title='复盘 <test> & "example"', id="abcdefg",
                                      created=1712300000, updated=1720000000, model="测试模型",
                                      cwd=str(self.cwd))
        buf = BytesIO()
        Image.new("RGB", (4, 5), "green").save(buf, format="PNG")
        self.png = buf.getvalue()
        self.uri = "data:image/png;base64," + base64.b64encode(self.png).decode("ascii")
        self.pic = self.cwd / "测试 图片 (1).png"
        self.pic.write_bytes(self.png)

    def test_dual_output(self):
        code = "~~~python\nprint('<hello>')\n# ![demo](fake.png)\n~~~"
        md = "段落 · 公式 $a+b$\n\n" + code + "\n\n| 值 | 来源 |\n|---|---|\n| 123 | [示例](https://example.org) |"
        doc = render.build(self.thread, [turn("请解释。", role="user"), turn(md)])
        self.assertIn(md, doc.markdown)
        self.assertIn("<table>", doc.html)
        self.assertIn("python</div>", doc.html)
        self.assertIn("&lt;hello&gt;", doc.html)
        self.assertIn('href="https://example.org"', doc.html)
        self.assertIn("复盘 &lt;test&gt;", doc.html)
        self.assertNotIn(str(self.cwd), doc.markdown)
        self.assertEqual(doc.warnings, [])
        self.assertEqual(doc, render.build(self.thread, [turn("请解释。", role="user"), turn(md)]))

    def test_content_addressable(self):
        text = f"![示例](<{self.pic}>)"
        doc = render.build(self.thread, [turn(text, self.uri), turn("第二条", self.uri, self.uri)])
        self.assertFalse(doc.warnings)
        name, = doc.assets
        self.assertRegex(name, r"^assets/[a-f0-9]{64}\.png$")
        self.assertEqual(doc.assets[name], self.png)
        self.assertEqual(doc.markdown.count(name), 2)
        self.assertNotIn("base64", doc.markdown)
        self.assertNotIn(str(self.cwd), doc.markdown)
        self.assertEqual(doc.html.count(self.uri), 2)
        self.assertEqual(doc.sources, [str(self.pic.resolve())])

    def test_images_formats(self):
        for fmt in ("JPEG", "PNG", "GIF", "BMP", "WEBP"):
            with self.subTest(fmt=fmt):
                buf = BytesIO()
                Image.new("RGB", (12, 6), "red").save(buf, format=fmt)
                raw = buf.getvalue()
                uri = "data:image/png;base64," + base64.b64encode(raw).decode("ascii")
                d = render.build(self.thread, [turn(f"![sample]({uri})")])
                self.assertEqual(list(d.assets.values()), [raw])
                self.assertNotIn("base64,", d.markdown)
                self.assertIn("data:image/" + fmt.lower(), d.html)

    def test_inline_referenced_table_literal(self):
        (self.cwd / "a.png").write_bytes(self.png)
        source = (
            "> ![引图](a.png)\n\n"
            "![引图][diagram]\n\n[diagram]: a.png\n\n"
            "|测试|图片|\n|--|--|\n|A|![图](a.png)|\n\n"
            + chr(96) + "![图](a.png)" + chr(96) + " ![图](a.png)"
        )
        doc = render.build(self.thread, [turn(source)])
        self.assertEqual(len(doc.assets), 1)
        self.assertEqual(doc.markdown.count("assets/"), 4)
        self.assertIn(chr(96) + "![图](a.png)" + chr(96), doc.markdown)
        self.assertEqual(doc.html.count("<img "), 4)

    def test_spaces_and_unfinished_code(self):
        md = f"![路径空格]({self.pic.as_posix()})\n\n~~~py\nprint('ok')"
        doc = render.build(self.thread, [turn(md), turn("后续消息", role="user")])
        self.assertEqual(list(doc.assets.values()), [self.png])
        self.assertIn("print('ok')\n~~~\n\n## 我", doc.markdown)
        self.assertEqual(doc.html.count("<section>"), 2)
        self.assertIn("后续消息</p>", doc.html)
        self.assertFalse(doc.warnings)

    def test_skips_unknown_images_read_only(self):
        outside = self.root / "outside.png"
        outside.write_bytes(self.png)
        unsupported = self.cwd / "wrong.png"
        unsupported.write_text("not an image", encoding="utf-8")
        msg = turn("![missing](wrong.png)", "\\\\example.invalid\\share\\bad.png", "file://server/unsafe.jpg")
        doc = render.build(self.thread, [msg])
        self.assertEqual(doc.sources, [str(unsupported.resolve())])
        self.assertFalse(doc.assets)
        self.assertIn("图片未收录", doc.markdown)
        self.assertNotIn("example.invalid", doc.html)

    def test_no_active_markup_or_external_image_fetch(self):
        source = (
            '![外网](https://example.org/path.png?size=3&color=grey)\n'
            '<script>alert(1)</script><img src="https://tracker.invalid/">\n'
            '[点击](javascript:alert(1))\n'
            '![外部](//server/share/bad.png)\n'
            '![bad](data:image/svg+xml;base64,PHN2Zy8+)\n'
            '![bad2](data:image/png;base64,aaaa)\n'
            '![bad3](file://server/photos/x.png)\n'
        )
        doc = render.build(self.thread, [turn(source), turn("secret", role="tool")])
        self.assertFalse(doc.assets)
        self.assertFalse(doc.sources)
        self.assertIn("外部图片", doc.markdown)
        self.assertNotIn("![外网]", doc.markdown)
        self.assertNotIn("<script>", doc.markdown)
        self.assertNotIn("secret", doc.html)
        self.assertNotIn("base64,", doc.markdown)
        tags = Tags(doc.html).tags
        self.assertFalse(any(t in ("script", "img", "iframe", "base") for t, _ in tags))
        self.assertTrue(all(a.get("href", "").startswith(("https://example.org", "#")) for t,a in tags if a.get("href")))
        self.assertIn("default-src 'none'", doc.html)
        self.assertTrue(doc.warnings)

    def test_image_boundaries_and_missing(self):
        outside = self.root / "outside.png"
        outside.write_bytes(self.png)
        (self.cwd / "not-picture.foo").write_bytes(self.png)
        target = self.cwd / "gone.png"
        text = "![missing](gone.png) ![outside](../outside.png) ![invalid](not-picture.foo)"
        refused = render.build(self.thread, [turn(text)])
        self.assertFalse(refused.assets)
        self.assertEqual(refused.sources, [str(target.resolve())])
        self.assertEqual(refused.markdown.count("图片未收录"), 3)
        target.write_bytes(self.png)
        available = render.build(self.thread, [turn(text)])
        self.assertEqual(list(available.assets.values()), [self.png])
        from_attachment = render.build(self.thread, [turn("", str(outside))])
        self.assertEqual(list(from_attachment.assets.values()), [self.png])
        self.assertEqual(from_attachment.sources, [str(outside.resolve())])
        with patch.dict("os.environ", {"CODEX_HOME": str(self.root)}):
            generated = self.root / "generated_images" / "screenshot.png"
            generated.parent.mkdir()
            generated.write_bytes(self.png)
            d = render.build(self.thread, [turn(f"![generated](<{generated.as_uri()}>)")])
            self.assertEqual(list(d.assets.values()), [self.png])


if __name__ == "__main__":
    unittest.main()
