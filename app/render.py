"""Turn a public transcript into Markdown with local assets and standalone HTML.

No fetches, browser APIs, subprocesses, or writes. Only raster images are embedded.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
from datetime import datetime
import hashlib
from html import escape
from io import BytesIO
import os
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt
from markdown_it.rules_inline import image
from markdown_it.rules_inline.backticks import backtick
from PIL import Image


@dataclass
class Document:
    markdown: str = ""
    html: str = ""
    assets: dict[str, bytes] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)


_FORMATS = {"PNG": "png", "JPEG": "jpg", "GIF": "gif", "WEBP": "webp", "BMP": "bmp"}
_EXT = frozenset((*_FORMATS.values(), "jpeg", "jfif"))
_MAX_BYTES = 32 * 1024 * 1024
_URI = re.compile(r"data:image/[a-z0-9.+-]+(?:;[^;,\s]+)*?;base64,[a-z0-9+/=_-]+", re.I)
_REMOTE = re.compile(r"^https?://", re.I)
_ANGLE = re.compile(r"<(?=[!/?a-zA-Z])(?!(?:https?://|mailto:)[^<>\s]+>)", re.I)
_BAD_LINK = re.compile(r"(\]\(\s*<?)(?:javascript|vbscript|data|obsidian):", re.I)
_DRIVE = re.compile(r"^/[a-zA-Z]:[/\\]")
_UNSAFE_NAME = re.compile(r'[|\[\]!\\\x00-\x1f<>*\x60]')
_SPACE_IMAGE = re.compile(r'!\[([^\]\r\n]{0,1024})\]\(([^<>\n\r"]{1,4096}?\.(?:png|jpe?g|jfif|gif|bmp|webp))\)', re.I)


def _date(value, fmt="%Y-%m-%d %H:%M") -> str:
    if not value:
        return ""
    try:
        if isinstance(value, str):
            dt = datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone()
        else:
            dt = datetime.fromtimestamp(value)
        return dt.strftime(fmt)
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def _label(text: str, fallback: str) -> str:
    return " ".join(_UNSAFE_NAME.sub(" ", text or "").split())[:120] or fallback


def _local(path: str) -> bool:
    # Reject UNC, device paths, alternate data streams and drive-relative names.
    if not path or "\0" in path or path.replace("\\", "/").startswith("//"):
        return False
    if os.name == "nt":
        p = Path(path)
        if p.is_reserved() or p.anchor and not p.is_absolute():
            return False
        return ":" not in path[len(p.drive):]
    return True


def _path(src: str, cwd: Path | None, attachment: bool) -> Path | None:
    if src.startswith("file:"):
        u = urlsplit(src)
        if u.netloc and u.netloc != "localhost":
            return None
        src = unquote(u.path)
    elif not attachment:
        src = unquote(src)
    if _DRIVE.match(src):
        src = src[1:]
    if re.match(r"^\\\\\?\\[A-Za-z]:\\", src):
        src = src[4:]
    if not _local(src):
        return None
    path = Path(src)
    if path.suffix.lower().lstrip(".") not in _EXT:
        return None
    if not path.is_absolute():
        if not cwd:
            return None
        path = cwd / path
        attachment = False
    actual = path.resolve()
    if not _local(str(actual)) or actual.suffix.lower().lstrip(".") not in _EXT:
        return None
    if attachment:
        return actual
    codex = Path(os.getenv("CODEX_HOME") or Path.home() / ".codex")
    if cwd and actual.is_relative_to(cwd):
        return actual
    # Previous exports may point to a deliverable in a different Codex chat.
    docs = (Path.home() / "Documents" / "Codex").resolve()
    if actual.is_relative_to(docs) and "outputs" in actual.relative_to(docs).parts[:-1]:
        return actual
    if _local(str(codex)) and actual.is_relative_to((codex / "generated_images").resolve()):
        return actual
    return None


class _Pictures:
    def __init__(self, doc, cwd):
        self.doc = doc
        self.cwd = None
        try:
            if cwd and _local(str(cwd)) and Path(cwd).is_absolute():
                root = Path(cwd).resolve()
                if root.parent != root and _local(str(root)):
                    self.cwd = root
        except (OSError, ValueError, RuntimeError):
            pass
        self._known = {}
        self._bytes = 0
        self._urls = {}

    def warn(self, msg):
        if msg not in self.doc.warnings:
            self.doc.warnings.append(msg)

    def add(self, src, attachment=False):
        if not isinstance(src, str):
            self.warn("有图片记录无法识别。")
            return None
        if src in self.doc.assets:
            return src
        try:
            if src.lower().startswith("data:"):
                if len(src) > _MAX_BYTES * 4 // 3 + 512:
                    self.warn("有图片超过 32 MB，已略过。")
                    return None
                if not _URI.fullmatch(src):
                    raise ValueError("invalid data URI")
                raw = base64.b64decode(src.split(",", 1)[1], validate=True)
            else:
                path = _path(src, self.cwd, attachment)
                if path is None:
                    self.warn("有图片不在允许的本地目录中，或文件格式不受支持。")
                    return None
                if path in self._known:
                    return self._known[path]
                if str(path) not in self.doc.sources:
                    self.doc.sources.append(str(path))
                if not path.is_file():
                    self.warn("有本地图片已移动或不存在。")
                    return None
                if path.stat().st_size > _MAX_BYTES:
                    self.warn("有图片超过 32 MB，已略过。")
                    return None
                with path.open("rb") as f:
                    raw = f.read(_MAX_BYTES + 1)
                if len(raw) > _MAX_BYTES:
                    raise ValueError("image too large")
            with Image.open(BytesIO(raw), formats=tuple(_FORMATS)) as im:
                ext = _FORMATS[im.format]
                if im.width * im.height > 64_000_000:
                    self.warn("有图片超过 6400 万像素，已略过。")
                    return None
                im.verify()
            name = "assets/" + hashlib.sha256(raw).hexdigest() + "." + ext
            if name not in self.doc.assets:
                if self._bytes + len(raw) > 192 * 1024 * 1024:
                    self.warn("本次对话的图片总量超过 192 MB，部分图片未保存。")
                    return None
                self._bytes += len(raw)
                self.doc.assets[name] = raw
            if not src.lower().startswith("data:"):
                self._known[path] = name
            return name
        except (ValueError, OSError, RuntimeError, Image.DecompressionBombError, SyntaxError, KeyError):
            self.warn("有损坏、无法访问或不支持的图片。")
            return None

    def url(self, name):
        if name not in self._urls:
            mime = "image/" + ("jpeg" if name.endswith(".jpg") else name.rsplit(".", 1)[1])
            self._urls[name] = "data:" + mime + ";base64," + base64.b64encode(self.doc.assets[name]).decode("ascii")
        return self._urls[name]

    def image_markdown(self, src, label, seen, attachment=False):
        label = _label(label, "图片")
        if isinstance(src, str) and _REMOTE.match(src):
            self.warn("远程图片已保留为链接，未联网下载。")
            safe = re.sub(r'[\s<>()"\\|]', lambda m: "%%%02X" % ord(m[0]), src)
            return f"[{label}（外部图片）]({safe})"
        name = self.add(src, attachment)
        if name:
            if attachment and name in seen:
                return ""
            seen.add(name)
            return f"![{label}]({name})"
        return f"〔{label} · 图片未收录〕"


def _capture(rule, kind):
    """Remember original inline spans so literal examples in code survive rewriting."""
    def capture(state, silent):
        start = state.pos
        found = rule(state, silent)
        if found and not silent and state.tokens and state.tokens[-1].type == kind:
            state.tokens[-1].meta.setdefault("source_span", (start, state.pos))
        return found
    return capture


class _Scan(MarkdownIt):
    # Used for locating image spans only. These tokens are never rendered directly.
    def validateLink(self, url):
        return True


def _image_rule(state, silent):
    # Codex sometimes emits ![diagram](D:/My Project/figure.png), without
    # CommonMark's required angle brackets for a path containing spaces.
    if image(state, silent):
        return True
    match = _SPACE_IMAGE.match(state.src, state.pos, state.posMax)
    if match is None or " " not in match[2]:
        return False
    if not silent:
        token = state.push("image", "img", 0)
        token.attrs = {"src": match[2], "alt": ""}
        token.content = match[1]
    state.pos = match.end()
    return True


def _reader():
    parser = _Scan("commonmark", {"html": False}).enable(["table", "strikethrough"])
    parser.inline.ruler.at("image", _capture(_image_rule, "image"))
    parser.inline.ruler.at("backticks", _capture(backtick, "code_inline"))
    return parser


def _plain(segment):
    # Keep raw HTML inert in Markdown readers as well as in rendered HTML.
    segment = _ANGLE.sub("&lt;", segment)
    segment = _BAD_LINK.sub(lambda m: m.group(0).replace(":", "%3A"), segment)
    return segment.replace("![[", r"\![[")


def _rewrite(parser, text, pictures, seen):
    """Edit only source spans; leave tables, lists and code syntax in their native form."""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\0", "\uFFFD")
    if "data:image/" in text.lower():
        text = _URI.sub(lambda match: pictures.add(match[0]) or "invalid-image", text)
    if not any(x in text for x in ("![", "<", "](", "~~~", "\x60\x60\x60")):
        return text
    lines = text.split("\n")
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line) + 1)
    spans = []
    cursor, close_fence = 0, ""
    for block in parser.parse(text):
        if not block.map:
            continue
        lo, hi = block.map
        if block.type in ("fence", "code_block"):
            spans.append((offsets[lo], offsets[hi], None))
            # A cancelled answer can end in an unfinished code block. Prevent
            # it from swallowing later messages in the combined Markdown file.
            if block.type == "fence" and block.level == 0 and hi >= len(lines) - 1:
                n = block.content.count("\n") + int(bool(block.content) and not block.content.endswith("\n"))
                if hi - lo == n + 1:
                    close_fence = "\n" + block.markup
            continue
        if block.type != "inline":
            continue
        for child in block.children or ():
            span = child.meta.get("source_span")
            if not span:
                continue
            raw = block.content[slice(*span)]
            start = text.find(raw, max(offsets[lo], cursor), offsets[hi])
            if start < 0:
                continue
            cursor = start + len(raw)
            replacement = None
            if child.type == "image":
                replacement = pictures.image_markdown(child.attrGet("src"), child.content, seen)
            spans.append((start, cursor, replacement))
    acc, pos = [], 0
    for start, end, repl in spans:
        acc.append(_plain(text[pos:start]))
        acc.append(repl if repl is not None else text[start:end])
        pos = end
    acc.append(_plain(text[pos:]))
    return "".join(acc) + close_fence


def _html_renderer(pictures):
    md = MarkdownIt("commonmark", {"html": False, "breaks": True}).enable(["table", "strikethrough"])

    def show_image(tokens, idx, *_):
        tok = tokens[idx]
        src = tok.attrGet("src")
        if src not in pictures.doc.assets:
            return "<em>〔图片未收录〕</em>"
        return f'<img src="{pictures.url(src)}" alt="{escape(tok.content)}">'

    def show_code(tokens, idx, *_):
        t = tokens[idx]
        language = t.info.split()[0][:48] if t.info.strip() else ""
        label = f'<div class="lang">{escape(language)}</div>' if language else ""
        return f'<div class="block">{label}<pre><code>{escape(t.content.rstrip(chr(10)))}</code></pre></div>\n'

    def show_link(tokens, idx, *_):
        href = tokens[idx].attrGet("href") or ""
        if href.startswith("#") or _REMOTE.match(href) or href.lower().startswith("mailto:"):
            return f'<a href="{escape(href)}" rel="noreferrer noopener">'
        return '<a class="local">'

    md.renderer.rules.update({
        "image": show_image, "fence": show_code, "code_block": show_code,
        "link_open": show_link,
        "table_open": lambda *_: '<div class="table"><table>',
        "table_close": lambda *_: '</table></div>\n',
    })
    return md


_CSS = """
:root{color-scheme:light;--ink:#172e28;--pine:#126445;--muted:#687972;--line:#dce4de}
*{box-sizing:border-box}
body{background:#f3f4ef;color:var(--ink);margin:0;font:16px/1.82 "Segoe UI","Microsoft YaHei UI","PingFang SC",sans-serif;overflow-wrap:anywhere}
main{max-width:936px;margin:36px auto;background:#fffefa;box-shadow:0 3px 18px #17352b0a;border:1px solid var(--line);border-radius:14px;padding:42px clamp(18px,6vw,68px) 24px}
header{border-bottom:2px solid var(--pine);padding-bottom:24px}
.kicker,.label,time,.lang,footer,.summary{font-size:13px;line-height:1.6;letter-spacing:.025em}
.kicker,.label{color:var(--pine);font-weight:650}
.kicker{letter-spacing:.14em;font-size:12px}
.mark{display:inline-block;vertical-align:-2px;border:2px solid var(--pine);width:14px;height:14px;border-radius:4px;box-shadow:inset 4px 0 var(--pine);margin-right:10px}
h1,h2,h3,h4,h5,h6{line-height:1.44;margin:1.35em 0 .45em;color:var(--ink)}
header h1{font-size:clamp(24px,4vw,34px);margin:.45em 0 .32em;letter-spacing:-.025em}
.summary,time,footer{color:var(--muted)}
section{border-top:1px solid var(--line);padding:28px 0}
section:first-of-type{border-top:0}
.label{margin-bottom:10px;display:flex;align-items:center;gap:.75em}
.number{font:12px/1.5 Consolas,monospace;letter-spacing:.05em;color:var(--muted)}
time{font-weight:400;margin-left:auto;font-size:12px}
.question{padding:16px 20px;border-radius:8px;background:#edf4ed;border-left:3px solid #6c9c81}
.body>:first-child{margin-top:0}
.body>:last-child,li>:last-child{margin-bottom:0}
.body h1{font-size:1.43em}.body h2{font-size:1.3em}.body h3{font-size:1.14em}
p,ol,ul,blockquote,pre,.block,.table{margin:0 0 1em}
ol,ul{padding-left:1.65em}li{margin:.2em 0}li>p{margin:.25em 0}
li::marker{color:var(--pine)}
blockquote{border-left:3px solid #96afa5;padding:4px 0 4px 16px;color:#4f615a}
blockquote p:last-child{margin:0}
hr{margin:1.45em 0;border:0;border-top:1px solid var(--line)}
a{color:var(--pine);text-underline-offset:3px;text-decoration-thickness:1px}
a.local{color:inherit;text-decoration:underline dotted #9aaea6}
code{font: .9em/1.63 Consolas,"Microsoft YaHei UI",monospace;background:#e8eeea;padding:2px 4px;border-radius:4px}
.block{background:#172f29;border-radius:8px;color:#e7f4ef;overflow:hidden}
.lang{font-family:Consolas,"Microsoft YaHei UI",monospace;color:#b6d4be;padding:6px 16px;border-bottom:1px solid #426157}
pre{padding:14px 16px;margin:0;tab-size:4;white-space:pre-wrap;overflow-wrap:anywhere;word-break:break-word}
pre code{background:none;font-size:.875em;padding:0;white-space:inherit;color:inherit}
.table{overflow-x:auto}
table{width:100%;border-collapse:collapse;text-align:left;font-size:.94em}
td,th{padding:8px 12px;border:1px solid #d8e1da;vertical-align:top}
th{background:#e0ede6;color:#174d3c}tbody tr:nth-child(even){background:#f5f8f5}
img{max-width:100%;height:auto;display:block;margin:1em auto;border-radius:6px}
footer{display:flex;justify-content:space-between;gap:1em;font-size:11px;letter-spacing:.1em;border-top:1px solid var(--line);padding-top:14px}
@media(max-width:700px){main{margin:0;border:0;border-radius:0;padding-top:26px}body{font-size:15px}.question{padding:12px 14px}section{padding:21px 0}}
@page{size:A4;margin:17mm 17mm 18mm}
@media print{
  *{-webkit-print-color-adjust:exact;print-color-adjust:exact}
  body{font-size:10.5pt;line-height:1.67;background:#fff}
  main{box-shadow:none;border:0;border-radius:0;margin:0;padding:0;max-width:none;background:#fff}
  header{padding-bottom:12pt}header h1{font-size:20pt}
  .kicker,.summary,time,.lang,.label,.number,footer{font-size:8.5pt}
  section{padding:14pt 0}
  .label{margin-bottom:6pt}
  .question{padding:8pt 10pt}
  h1,h2,h3,h4,h5,h6,.lang,.label,header{break-after:avoid}
  .question,.block{-webkit-box-decoration-break:clone;box-decoration-break:clone}
  .block{overflow:visible;background:#eef3f0;color:#162c24;border:1px solid #dce4de;border-radius:4pt}
  .lang{color:#245641;padding:3pt 8pt;border-color:#d6e0d9}
  pre{padding:7pt 8pt;line-height:1.45}
  .table{overflow:visible}
  table{table-layout:fixed;font-size:9.5pt}
  thead{display:table-header-group}
  td,th{padding:5pt 6pt}
  p,pre,li{orphans:2;widows:2}
  tr,img,footer{break-inside:avoid}
  img{max-height:205mm;object-fit:contain;margin:.7em auto}
  footer{font-size:7.5pt}
}
"""


def build(thread, messages) -> Document:
    """Build an export without disclosing the working directory or an internal log path."""
    doc = Document()
    pictures = _Pictures(doc, thread.cwd)
    parser, html = _reader(), _html_renderer(pictures)
    title = " ".join((thread.title or "").split()) or "未命名对话"
    created = _date(thread.created)
    model = " ".join((thread.model or "").split())
    sections, blocks = [], []
    for msg in messages:
        if msg.role not in ("user", "assistant"):
            continue
        seen = set()
        text = _rewrite(parser, msg.text or "", pictures, seen).strip("\n")
        extras = [pictures.image_markdown(src, f"附件 {i}", seen, True)
                  for i, src in enumerate(msg.images or (), 1)]
        text = "\n\n".join(piece for piece in (text, *extras) if piece)
        if not text.strip():
            continue
        num = len(sections) + 1
        question = msg.role == "user"
        role = "我" if question else ("ChatGPT" if getattr(thread,"source","codex")=="chatgpt" else "Codex")
        stamp = _date(msg.timestamp, "%Y-%m-%d %H:%M:%S")
        kind = "body question" if question else "body"
        blocks.append(f"## {role}" + (f" · {stamp}" if stamp else "") + "\n\n" + text)
        sections.append(
            f'<section><div class="label"><span class="number">{num:02}</span>'
            f'{role}<time>{stamp}</time></div><div class="{kind}">{html.render(text)}</div></section>'
        )
    stats = "　·　".join(x for x in (created, model, f"{len(sections)} 条消息") if x)
    def literal(s):
        return re.sub(r"([\\*_~\[\]<>!#|\x60])", r"\\\1", s)
    doc.markdown = f"# {literal(title)}\n\n{literal(stats)}\n\n" + "\n\n".join(blocks) + "\n"
    doc.html = (
        '<!doctype html>\n<html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        "img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'\">"
        '<meta name="referrer" content="no-referrer">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{escape(title)}</title><style>{_CSS}</style></head><body><main>'
        '<header><div class="kicker"><span class="mark"></span>CODEX　/　对话存档</div>'
        f'<h1>{escape(title)}</h1><div class="summary">{escape(stats)}</div></header>\n'
        + "\n".join(sections) +
        f'\n<footer><span>CODEX　/　{escape(str(thread.id)[:8])}</span>'
        f'<span>{len(sections)} 条消息</span></footer></main></body></html>\n'
    )
    return doc
