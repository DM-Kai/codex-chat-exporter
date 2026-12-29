"""Read local Codex rollout files. No transcript, index, or app state is modified."""
from __future__ import annotations

import datetime as dt
import io
import json
from pathlib import Path
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Iterator

try:
    import zstandard as _zstd
except ImportError:
    _zstd = None


@dataclass
class Thread:
    id: str
    title: str
    path: Path
    created: int
    updated: int
    archived: bool
    cwd: str
    model: str
    source: str = "codex"
    available: bool = True
    stale: bool = False
    notes: tuple[str, ...] = ()
    empty: bool = False


@dataclass
class Message:
    role: str
    text: str
    timestamp: str
    images: list[str] = field(default_factory=list)


@contextmanager
def _open(path: Path):
    with path.open("rb", buffering=128 * 1024) as raw:
        if path.suffix != ".zst":
            yield raw
        elif _zstd is not None:
            with io.BufferedReader(
                _zstd.ZstdDecompressor().stream_reader(raw, read_across_frames=True, closefd=False),
                buffer_size=128 * 1024,
            ) as decoded:
                yield decoded
        else:
            try:
                from compression import zstd
            except ImportError:
                raise RuntimeError("读取压缩历史需要安装 zstandard，或使用 Python 3.14 及以上版本。") from None
            with zstd.open(raw, "rb") as decoded:
                yield decoded


def _seconds(value, default=0) -> int:
    try:
        if isinstance(value, str) and not value.isdigit():
            return int(dt.datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())
        result = int(value)
        return result // 1000 if result > 100_000_000_000 else result
    except (OSError, ValueError, TypeError, OverflowError):
        return default


def _iso(value) -> str:
    if not value:
        return ""
    if isinstance(value, str) and not value.isdigit():
        return value
    try:
        return dt.datetime.fromtimestamp(_seconds(value), dt.timezone.utc).isoformat()
    except (ValueError, OverflowError, OSError):
        return ""


def _primary(data: dict) -> bool:
    source = data.get("source")
    if isinstance(source, str) and source.lstrip().startswith("{"):
        try:
            source = json.loads(source)
        except ValueError:
            return False
    if isinstance(source, dict):
        if any(str(k).lower() in {"subagent", "sub_agent", "worker"} for k in source):
            return False
    elif isinstance(source, str) and source.lower().startswith(("subagent", "sub_agent", "worker")):
        return False
    return not any(data.get(k) for k in ("agent_nickname", "agent_role", "parent_thread_id"))


_FIELDS = (
    "id", "rollout_path", "created_at", "created_at_ms", "updated_at", "updated_at_ms",
    "archived", "name", "title", "first_user_message", "cwd", "model",
    "source", "agent_nickname", "agent_role", "parent_thread_id",
)


def _database(home: Path) -> dict[str, dict]:
    def version(p: Path):
        v = re.search(r"(\d+)\.sqlite$", p.name)
        return int(v[1]) if v else -1

    for path in sorted(home.glob("state*.sqlite"), key=version, reverse=True):
        try:
            # Let SQLite merge the current WAL in read-only mode. immutable=1 can
            # silently miss the newest desktop turns while Codex is running.
            cx = sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=0.7)
            try:
                cx.execute("PRAGMA query_only=ON")
                cx.row_factory = sqlite3.Row
                available = {r[1] for r in cx.execute("PRAGMA table_info(threads)")}
                if "id" not in available:
                    continue
                fields = ",".join(k for k in _FIELDS if k in available)
                rows = {str(r["id"]): dict(r) for r in cx.execute(f"SELECT {fields} FROM threads")}
                if rows:
                    return rows
            finally:
                cx.close()
        except (sqlite3.Error, OSError):
            continue
    return {}


def _names(home: Path) -> dict[str, str]:
    names = {}
    try:
        with (home / "session_index.jsonl").open("rb") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and row.get("id") and row.get("thread_name"):
                    names[str(row["id"])] = str(row["thread_name"])
    except OSError:
        pass
    return names


# Only decode user-facing event types. Tool results and compaction records can
# contain megabytes of unrelated content. Unknown field ordering falls back to JSON.
_PREFIX = re.compile(
    rb'^\s*\{\s*(?:"timestamp"\s*:\s*"[^"]*"\s*,\s*)?"type"\s*:\s*"([a-z_]+)"'
    rb'\s*,\s*"payload"\s*:\s*\{\s*(?:"type"\s*:\s*"([a-z_]+)")?'
)
_TYPES = {
    b"session_meta": None,
    b"turn_context": None,
    b"response_item": {b"message", b"image_generation_call"},
    b"event_msg": {
        b"task_started", b"turn_started", b"task_complete", b"turn_completed",
        b"turn_aborted", b"thread_rolled_back", b"turn_rollback",
        b"user_message", b"agent_message", b"image_generation_end",
    },
}


def _records(path: Path, *, metadata=False) -> Iterator[tuple[str, dict, str]]:
    with _open(path) as stream:
        for line in stream:
            head = _PREFIX.match(line, 0, 260)
            if head:
                typ, sub = head.groups()
                if typ not in _TYPES or (not metadata and typ in (b"turn_context", b"session_meta")):
                    continue
                allowed = _TYPES[typ]
                if sub and allowed and sub not in allowed:
                    continue
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                # A running session can end in an unfinished JSON line.
                continue
            if isinstance(row, dict) and isinstance(row.get("payload"), dict):
                yield row.get("type", ""), row["payload"], _iso(row.get("timestamp"))


_SCAFFOLD = re.compile(
    r"^<(?P<tag>environment_context|user_instructions|skill|turn_aborted|system-reminder|"
    r"app-context|ide_context|agents_md|instructions|subagent_notification|"
    r"permissions|developer_instructions|collaboration_mode|context_update|"
    r"codex_[\w-]+|[a-z]+(?:[_-][a-z0-9]+){2,})\b[^>]*>.*?</(?P=tag)>\s*",
    re.DOTALL | re.IGNORECASE,
)
_HEADER = re.compile(r"^# (?:Files mentioned by the user|Context from my IDE)\b", re.I)
_REQUEST = re.compile(r"(?im)^#{1,3}\s*My request(?: for Codex)?\s*:[ \t]*")
_IMAGE_TAG = re.compile(r'^<image\b[^>]*\bpath=["\']([^"\']+)["\'][^>]*>\s*$', re.I)
_FILE = re.compile(r"^##\s+(.+?):\s+(.+?)\s*$", re.M)
_MEMORY_FOOTER = re.compile(
    r"<oai-mem-citation>\s*<citation_entries>.*?</citation_entries>\s*"
    r"(?:<rollout_ids>.*?</rollout_ids>\s*)?</oai-mem-citation>\s*\Z", re.S,
)


def _user_text(value: str) -> str:
    text = value.replace("\r\n", "\n").strip("\n\ufeff")
    trimmed = text.strip()
    while (match := _SCAFFOLD.match(trimmed)):
        trimmed = trimmed[match.end():].lstrip()
        text = trimmed
    if not trimmed or trimmed.startswith((
        "# AGENTS.md instructions", "## AGENTS.md instructions", "<environment_context>",
        "<user_instructions>", "<turn_aborted>", "<subagent_notification>",
        "<permissions instructions>", "<collaboration_mode>", "<skill>", "<system-reminder>",
        "<image>", "</image>", "<image name=", "<image path=",
    )):
        return ""
    if _HEADER.match(trimmed):
        marker = _REQUEST.search(trimmed)
        if not marker:
            return ""
        request = trimmed[marker.end():].strip("\n")
        named = []
        for item in _FILE.finditer(trimmed[:marker.start()]):
            label = re.split(r"[/\\]", item[1])[-1].replace(chr(96), "")
            if label and not re.search(r"\.(?:png|jpe?g|webp|gif|bmp|avif)$", label, re.I):
                named.append(chr(96) + label + chr(96))
        if named:
            request = request.rstrip() + "\n\n附件：" + "、".join(named)
        return request.strip("\n")
    return text


def _title(value) -> str:
    if not isinstance(value, str):
        return ""
    title = " ".join(_user_text(value).split())
    return title[:117].rstrip() + "…" if len(title) > 120 else title


def _list(value) -> list:
    return value if isinstance(value, list) else [value] if value else []


def _from_payload(payload: dict, stamp: str) -> Message | None:
    kind = payload.get("type")
    if kind == "message":
        role = payload.get("role")
    elif kind in ("agent_message", "user_message"):
        role = "user" if kind == "user_message" else "assistant"
    else:
        return None
    if role not in ("user", "assistant"):
        return None
    if role == "assistant" and (payload.get("phase") not in (None, "", "final_answer", "final")
                                or payload.get("status") in ("in_progress", "failed", "incomplete")):
        return None
    text_parts, embeds, paths = [], [], []

    def add_image(v):
        if isinstance(v, dict):
            v = v.get("url") or v.get("image_url") or v.get("path")
        if not isinstance(v, str) or not v:
            return
        if v.lower().startswith("data:image/"):
            embeds.append(v)
        elif not re.match(r"^(?:[a-z]{2,}:|\\\\|//)", v, re.I):
            paths.append(v)

    for block in _list(payload.get("content") if kind == "message" else payload.get("message")):
        if isinstance(block, str):
            raw = block
        elif not isinstance(block, dict):
            continue
        elif block.get("type") in ("input_image", "image", "output_image", "image_url"):
            add_image(block.get("image_url") or block.get("url") or block.get("path"))
            continue
        elif block.get("type") in ("input_text", "output_text", "text"):
            raw = block.get("text")
        else:
            continue
        if not isinstance(raw, str):
            continue
        if role == "user":
            if match := _IMAGE_TAG.match(raw.strip()):
                add_image(match[1])
                continue
            raw = _user_text(raw)
        if raw.strip():
            text_parts.append(raw)
    for image in _list(payload.get("images")) + _list(payload.get("local_images")):
        add_image(image)
    # A local file reference and its embedded rendition usually describe one image.
    images = list(dict.fromkeys(embeds or paths))
    text = "\n\n".join(text_parts).strip("\n")
    return Message(role, text, stamp, images) if text or images else None


def _probe(path: Path) -> tuple[dict, Message | None]:
    """Read only the beginning of unindexed files; never replay subagent streams."""
    data = {}
    for typ, payload, stamp in _records(path, metadata=True):
        if typ == "session_meta":
            if not _primary(payload):
                return {}, None
            data.update({k: payload.get(k) for k in ("id", "timestamp", "cwd", "model")})
            data["timestamp"] = data.get("timestamp") or stamp
        elif typ == "turn_context":
            data["model"] = data.get("model") or payload.get("model")
            data["cwd"] = data.get("cwd") or payload.get("cwd")
        elif typ in ("response_item", "event_msg"):
            msg = _from_payload(payload, stamp)
            if msg and msg.role == "user":
                data["timestamp"] = data.get("timestamp") or stamp
                return data, msg
    return data, None


_UUID = re.compile(r"([a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12})$")


def scan(home: Path) -> list[Thread]:
    """Find main, locally saved chats in a Codex home, including archived rollouts."""
    home = Path(home).expanduser()
    db = _database(home)
    names = _names(home)
    by_path = {}
    for sid, row in db.items():
        if display := row.get("rollout_path"):
            filename = Path(display).name.lower().removesuffix(".zst")
            by_path[filename] = sid
    result: dict[str, Thread] = {}
    for folder in ("sessions", "archived_sessions"):
        root = home / folder
        if not root.is_dir():
            continue
        for path in root.rglob("*.jsonl*"):
            try:
                if not path.name.endswith((".jsonl", ".jsonl.zst")) or path.is_symlink():
                    continue
                filename = path.name.lower().removesuffix(".zst")
                stem = filename.removesuffix(".jsonl")
                uid = _UUID.search(stem)
                sid = by_path.get(filename) or (uid[1] if uid else stem)
                row = db.get(sid, {})
                if row and not _primary(row):
                    continue
                detail, first = {}, None
                if not row or not row.get("first_user_message") or not row.get("source"):
                    detail, first = _probe(path)
                    if not first:
                        # A named desktop conversation can consist solely of an
                        # assistant response, e.g. a completed scheduled report.
                        if not row or not row.get("name") or not _primary(row):
                            continue
                        probe = Thread(sid, "", path, 0, 0, False, "", "")
                        if not any(m.role=="assistant" for m in read(probe)):
                            continue
                    if not row and detail.get("id"):
                        sid = str(detail["id"])
                        row = db.get(sid, {})
                        if row and not _primary(row):
                            continue
                st = path.stat()
                if st.st_size == 0 or not path.is_file():
                    continue
                created = _seconds(row.get("created_at") or row.get("created_at_ms")
                                   or detail.get("timestamp"), int(st.st_ctime))
                updated = _seconds(row.get("updated_at") or row.get("updated_at_ms"), int(st.st_mtime))
                labels = (row.get("name"), names.get(sid), row.get("title"),
                          row.get("first_user_message"), first.text if first else "")
                title = next((t for value in labels if (t := _title(value))), "图片对话" if first and first.images else "未命名对话")
                if sid in result and result[sid].path.suffix != ".zst" and path.suffix == ".zst":
                    continue
                result[sid] = Thread(
                    sid, title, path, created, updated, bool(row.get("archived")) or folder == "archived_sessions",
                    str(row.get("cwd") or detail.get("cwd") or "").removeprefix("\\\\?\\"),
                    str(row.get("model") or detail.get("model") or ""),
                )
            except (FileNotFoundError, PermissionError, NotADirectoryError):
                continue
    return sorted(result.values(), key=lambda th: (th.updated, th.id), reverse=True)


class _Turn:
    """Merge the ordinary response_item stream with legacy event echoes per turn."""
    def __init__(self):
        self.users: list[tuple[Message, bool]] = []
        self.answer: Message | None = None
        self.priority = 0
        self.generated: list[str] = []
        self.stamp = ""
        self.explicit = False

    def put(self, msg: Message, is_item: bool, final: bool):
        self.stamp = msg.timestamp or self.stamp
        if msg.role == "user":
            # Different event families can repeat a message at different times.
            # Repeated user turns with identical text remain independent.
            for i in range(len(self.users) - 1, -1, -1):
                old, from_item = self.users[i]
                same_images = bool(old.images and msg.images and old.images == msg.images)
                if from_item == is_item or (old.text != msg.text and not same_images):
                    continue
                if not old.text and old.images != msg.images and old.images and msg.images:
                    continue
                best, other = (msg, old) if is_item else (old, msg)
                if not best.images or (other.images and other.images[0].startswith("data:image/")
                                       and not best.images[0].startswith("data:image/")):
                    best.images = other.images
                self.users[i] = best, True
                return
            self.users.append((msg, is_item))
        else:
            # Pre-phase formats emit progress and the final answer identically.
            # In those streams only the last assistant message is retained.
            quality = 1 + int(is_item) + 2 * int(final)
            if quality >= self.priority:
                self.answer, self.priority = msg, quality

    def finish(self, fallback="", stamp="", aborted=False) -> list[Message]:
        out = [m for m, _ in self.users]
        if aborted and self.priority < 3:
            self.answer = None
        if not aborted and isinstance(fallback, str) and fallback.strip() and self.priority < 3:
            if not self.answer or self.answer.text != fallback:
                self.answer = Message("assistant", fallback, stamp or self.stamp)
        if self.generated:
            if not self.answer and not aborted:
                self.answer = Message("assistant", "", stamp or self.stamp)
            if self.answer:
                self.answer.images = list(dict.fromkeys(self.answer.images + self.generated))
        if self.answer:
            # Desktop stores an internal reference list after the visible text.
            # Match only the structured trailer; do not strip ordinary citations.
            self.answer.text = _MEMORY_FOOTER.sub("", self.answer.text).rstrip("\r\n")
        if self.answer and (self.answer.text.strip() or self.answer.images):
            out.append(self.answer)
        return out


def read(thread: Thread) -> list[Message]:
    """Return only the conversation. Ignore compaction summaries and all tool output."""
    if not thread.available:
        raise ValueError("此会话只有标题，尚未同步正文。")
    if thread.source=="chatgpt":
        from catalog import messages
        return messages(thread)
    committed: list[list[Message]] = []
    current = _Turn()
    seen_ids = set()

    def flush(fallback="", stamp="", aborted=False):
        nonlocal current
        finished = current.finish(fallback, stamp, aborted)
        if finished:
            committed.append(finished)
        current = _Turn()

    for typ, payload, stamp in _records(Path(thread.path)):
        key = payload.get("type")
        if typ == "event_msg":
            if key in ("task_started", "turn_started"):
                flush()
                current.explicit = True
                continue
            if key in ("turn_completed", "task_complete", "turn_aborted"):
                flush(payload.get("last_agent_message"), stamp, key == "turn_aborted")
                continue
            if key in ("turn_rollback", "thread_rolled_back"):
                flush()
                count = payload.get("num_turns")
                if isinstance(count, int) and count > 0:
                    del committed[-count:]
                continue
        elif typ != "response_item":
            continue
        if key in ("image_generation_call", "image_generation_end"):
            if payload.get("status") not in (None, "completed", "success"):
                continue
            data = payload.get("result")
            if isinstance(data, str) and data:
                if data.startswith("data:image/"):
                    current.generated.append(data)
                elif data.startswith(("iVBOR", "/9j/", "UklGR")):
                    mime = "png" if data.startswith("iVBOR") else "jpeg" if data.startswith("/9j/") else "webp"
                    current.generated.append(f"data:image/{mime};base64,{data}")
            continue
        if typ == "response_item" and key == "message":
            ident = payload.get("id")
            if isinstance(ident, str) and ident:
                if ident in seen_ids:
                    continue
                seen_ids.add(ident)
        msg = _from_payload(payload, stamp)
        if msg is None:
            continue
        if msg.role == "user" and not current.explicit and current.answer:
            flush()
        current.put(msg, typ == "response_item", payload.get("phase") in ("final", "final_answer"))
    flush()
    return [msg for turn in committed for msg in turn]
