"""Read selected ChatGPT data-export conversations, without extracting ZIPs."""
from __future__ import annotations

from datetime import datetime, timezone
from io import TextIOWrapper
import json
from pathlib import Path, PurePosixPath
import re
from typing import Iterator, TextIO
from zipfile import BadZipFile, ZipFile, is_zipfile


_NAME = re.compile(r"conversations(?:-\d+)?\.json", re.I)
_PICTURE = "〔图片未导入，原始对话含图片〕"
_IMAGE_TYPES = {"image_asset_pointer", "image", "input_image", "image_url", "output_image", "image_file"}
_HIDDEN = ("is_visually_hidden_from_conversation", "is_hidden", "is_internal",
           "is_system_message", "is_user_system_message", "is_redacted")
_SUCCESS = {"finished_successfully", "completed", "complete", "success", "finished"}


def _rows(stream: TextIO) -> Iterator[dict]:
    """Stream top-level array elements. Do not materialize an entire account export."""
    decoder = json.JSONDecoder()
    chunk = 64 * 1024
    buf = ""

    def consume_space():
        nonlocal buf
        buf = buf.lstrip()
        while not buf:
            more = stream.read(chunk)
            if not more:
                return
            buf = more.lstrip()

    consume_space()
    singleton = buf.startswith("{")
    if not singleton:
        if not buf.startswith("["):
            raise ValueError("所选文件没有 ChatGPT 对话列表。")
        buf = buf[1:]
        consume_space()
        if buf.startswith("]"):
            return
    while True:
        if not buf.startswith("{"):
            raise ValueError("对话数据不完整，请检查 JSON 文件。")
        while True:
            try:
                value, end = decoder.raw_decode(buf)
                break
            except json.JSONDecodeError:
                # Geometric growth bounds the work needed for a very long chat.
                more = stream.read(max(chunk, len(buf)))
                if not more:
                    raise ValueError("无法读取对话数据，请检查 JSON 文件是否完整。") from None
                buf += more
        buf = buf[end:]
        if singleton and isinstance(value.get("conversations"), list):
            yield from (v for v in value["conversations"] if isinstance(v, dict))
        else:
            yield value
        del value
        consume_space()
        if singleton or buf.startswith("]"):
            return
        if not buf.startswith(","):
            raise ValueError("对话列表缺少分隔符或结束标记。")
        buf = buf[1:]
        consume_space()


def _dict(value):
    return value if isinstance(value, dict) else {}


def _branch(chat):
    mapping = _dict(chat.get("mapping"))
    node_id = chat.get("current_node")
    if not node_id:
        # Some exports omit current_node. Only infer an unambiguous path.
        parents = {x.get("parent") for x in mapping.values()
                   if isinstance(x, dict) and isinstance(x.get("parent"), str)}
        leaves = set(mapping) - parents
        if len(leaves) != 1:
            return []
        node_id = leaves.pop()
    seen, result = set(), []
    while node_id:
        if not isinstance(node_id, str) or node_id in seen:
            return []
        seen.add(node_id)
        node = mapping.get(node_id)
        if not isinstance(node, dict):
            return []
        message = node.get("message")
        if isinstance(message, dict):
            result.append(message)
        node_id = node.get("parent")
    return reversed(result)


def _timestamp(*values):
    for v in values:
        if v is None or isinstance(v, bool):
            continue
        try:
            if isinstance(v, str) and "T" in v:
                dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                dt = dt.astimezone(timezone.utc)
            else:
                t = float(v)
                dt = datetime.fromtimestamp(t / 1000 if t > 100_000_000_000 else t, timezone.utc)
            return dt.isoformat().replace("+00:00", "Z")
        except (TypeError, ValueError, OSError, OverflowError):
            continue
    return ""


def _visible_text(message, metadata):
    content = _dict(message.get("content"))
    kind = content.get("content_type", "text")
    if kind in _IMAGE_TYPES:
        return _PICTURE
    if kind not in ("text", "multimodal_text", "markdown"):
        return ""
    parts = content.get("parts", content.get("text"))
    parts = parts if isinstance(parts, list) else [parts]
    chunks = []
    for part in parts:
        if isinstance(part, str):
            chunks.append(part)
            continue
        if not isinstance(part, dict) or any(part.get(k) for k in _HIDDEN):
            continue
        part_type = part.get("content_type") or part.get("type")
        if part_type in _IMAGE_TYPES:
            chunks.append(_PICTURE)
        elif part_type in ("text", "output_text", "input_text", "markdown") and isinstance(part.get("text"), str):
            chunks.append(part["text"])
    if _PICTURE not in chunks:
        files = metadata.get("attachments")
        if isinstance(files, list):
            for item in files:
                mime = str(_dict(item).get("mime_type") or _dict(item).get("mimeType") or "")
                if mime.lower().startswith("image/"):
                    chunks.append(_PICTURE)
    return "\n\n".join(x for x in chunks if x.strip()).strip("\r\n")


def _messages(chat):
    for msg in _branch(chat):
        author = _dict(msg.get("author"))
        role = author.get("role")
        if role not in ("user", "assistant"):
            continue
        meta = _dict(msg.get("metadata"))
        if any(group.get(k) for group in (msg, meta, _dict(author.get("metadata"))) for k in _HIDDEN):
            continue
        if msg.get("recipient") not in ("all", None, ""):
            continue
        if msg.get("status") and msg.get("status") not in _SUCCESS:
            continue
        if role == "assistant":
            if msg.get("end_turn") is False:
                continue
            if any(group.get(field) not in (None, "", "final", "final_answer")
                   for group in (msg, meta) for field in ("channel", "phase")):
                continue
        text = _visible_text(msg, meta)
        if text:
            yield {"role": role, "text": text,
                   "timestamp": _timestamp(msg.get("create_time"), msg.get("update_time"),
                                           chat.get("create_time"))}


def _file_rows(path):
    try:
        if path.suffix.lower() == ".zip" or is_zipfile(path):
            with ZipFile(path, "r") as archive:
                found = False
                for member in archive.infolist():
                    key = PurePosixPath(member.filename.replace("\\", "/"))
                    if (member.is_dir() or key.is_absolute() or ".." in key.parts
                            or ":" in str(key) or not _NAME.fullmatch(key.name)):
                        continue
                    found = True
                    with archive.open(member) as raw, TextIOWrapper(raw, encoding="utf-8-sig") as f:
                        yield from _rows(f)
                if not found:
                    raise ValueError("压缩包内未找到 conversations.json 或 conversations-000.json 等分片。")
        else:
            with path.open("r", encoding="utf-8-sig") as f:
                yield from _rows(f)
    except BadZipFile as exc:
        raise ValueError("无法读取 ZIP，请确认压缩包完整。") from exc
    except UnicodeDecodeError as exc:
        raise ValueError("无法读取 UTF-8 对话文件，请选择原始数据导出包。") from exc


def _seconds(*values):
    stamp = _timestamp(*values)
    return int(datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()) if stamp else 0


def records(path: Path, wanted: set[str] | None = None) -> Iterator[dict]:
    """Stream visible conversations. Omitting wanted imports IDs from any computer."""
    left = None if wanted is None else set(wanted)
    if left == set():
        return
    seen = set()
    for chat in _file_rows(Path(path)):
        ids = [v for v in (chat.get("conversation_id"), chat.get("id")) if isinstance(v, str) and v]
        uid = next((v for v in ids if left is None or v in left), None)
        if uid is None or uid in seen:
            continue
        messages = list(_messages(chat))
        if not messages:
            continue
        seen.add(uid)
        created = _seconds(chat.get("create_time"), messages[0]["timestamp"])
        updated = _seconds(chat.get("update_time"), messages[-1]["timestamp"], created)
        title = " ".join(str(chat.get("title") or "").split())
        if not title:
            preview = next((m["text"] for m in messages if m["role"] == "user"), "")
            title = " ".join(preview.split())[:100] or "未命名对话"
        yield dict(id=uid, title=title, created=created, updated=updated,
                   archived=bool(chat.get("is_archived", chat.get("archived", False))), messages=messages)
        if left is not None:
            left.discard(uid)
            if not left:
                break


def load(path: Path, wanted: set[str] | None = None) -> dict[str, list[dict]]:
    """Import all visible conversations, or only the requested IDs. Read-only."""
    return {row["id"]: row["messages"] for row in records(path, wanted)}
