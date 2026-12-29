"""Validate complete desktop read_thread responses and extract visible ChatGPT text."""
from datetime import datetime, timezone
import math


_IMAGE = '〔图片未导入，原始对话含图片〕'
_LIMIT = 20_000
_IMAGE_SUFFIXES = ('.png', '.apng', '.jpg', '.jpeg', '.jfif', '.webp', '.gif', '.bmp',
                   '.tif', '.tiff', '.heic', '.heif', '.avif', '.svg', '.ico')


def _require(ok, reason='会话数据不完整，已保留旧副本。'):
    if not ok:
        raise ValueError(reason)


def _seconds(value):
    try:
        if isinstance(value, str) and 'T' in value:
            stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
            if not stamp.tzinfo:
                stamp = stamp.replace(tzinfo=timezone.utc)
            return stamp.timestamp()
        stamp = float(value)
        _require(not isinstance(value, bool) and math.isfinite(stamp))
        return stamp / 1000 if stamp > 100_000_000_000 else stamp
    except (ValueError, TypeError, OverflowError, OSError):
        raise ValueError('时间数据无效。') from None


def _iso(value):
    try:
        stamp = datetime.fromtimestamp(_seconds(value), timezone.utc)
        return stamp.isoformat().replace('+00:00', 'Z')
    except (ValueError, TypeError, OverflowError, OSError):
        raise ValueError('消息时间无效。') from None


def _visible(item):
    for obj in (item, item.get('metadata')):
        if not isinstance(obj, dict):
            continue
        if any(obj.get(k) for k in ('hidden', 'isHidden', 'isInternal', 'isVisuallyHiddenFromConversation',
                                   'is_hidden', 'is_internal', 'is_visually_hidden_from_conversation')):
            return False
        if obj.get('recipient') not in (None, '', 'all'):
            return False
        if any(obj.get(k) not in (None, '', 'final', 'final_answer', 'finalAnswer')
               for k in ('phase', 'channel')):
            return False
    return True


def _image(item):
    return isinstance(item, dict) and (
        item.get('type') in ('image', 'localImage', 'input_image', 'image_asset_pointer', 'image_url')
        or str(item.get('name') or item.get('filename') or '').strip().casefold().endswith(_IMAGE_SUFFIXES)
        or str(item.get('mimeType') or item.get('mime_type') or '').lower().startswith('image/'))


def _turns(uid, pages):
    _require(isinstance(pages, (tuple, list)) and pages, '未收到完整会话页。')
    order = cursor = None
    cursors, turns = set(), {}
    images = False
    for i, response in enumerate(pages):
        _require(isinstance(response, dict) and not response.get('error') and not response.get('isError'))
        thread, page, batch = (response.get(k) for k in ('thread', 'page', 'turns'))
        _require(isinstance(thread, dict) and thread.get('id') == uid and
                 response.get('threadId', uid) == uid, '会话编号不匹配。')
        _require(isinstance(page, dict) and isinstance(batch, list))
        current = page.get('order')
        _require(current in ('newest_first', 'oldest_first') and order in (None, current),
                 '会话分页顺序不一致。')
        order = current
        more = i < len(pages) - 1
        _require(page.get('hasMore') is more and page.get('cursor', cursor) == cursor,
                 '会话分页缺失或不连续。')
        cursor = page.get('nextCursor')
        if more:
            _require(batch and isinstance(cursor, str) and cursor and cursor not in cursors,
                     '会话分页标记缺失或重复。')
            cursors.add(cursor)
        else:
            _require(cursor in (None, '') and (batch or i == 0), '会话末页不完整。')
        attachments = response.get('attachments', [])
        _require(isinstance(attachments, list))
        images |= any(_image(a) and _visible(a) for a in attachments)
        for turn in batch:
            _require(isinstance(turn, dict) and isinstance(turn.get('id'), str) and turn['id'])
            _require(turn.get('status') in ('completed', 'complete', 'finished') and not turn.get('error'),
                     '会话还有未完成的轮次，请稍后重试。')
            _require(isinstance(turn.get('items'), list) and not turn.get('nextItemCursor')
                     and not turn.get('hasMoreItems'), '轮次内容未完整返回。')
            previous = turns.setdefault(turn['id'], turn)
            _require(previous == turn, '相同轮次返回了不同内容。')
    ordered = list(turns.values())
    if order == 'newest_first':
        ordered.reverse()
    return ordered, images


def build(entry, pages):
    """Convert one history entry and its contiguous read pages to a catalog._save row."""
    _require(isinstance(entry, dict) and isinstance(entry.get('id'), str) and entry['id'].strip()
             and isinstance(entry.get('archived'), bool), '会话清单无效。')
    uid = entry['id']
    turns, images = _turns(uid, pages)
    created = _seconds(entry.get('createdAt'))
    updated = _seconds(entry.get('updatedAt', created))
    row = dict(schema='codex-conversations/1', id=uid, title=entry.get('title') or 'ChatGPT 会话',
               created=created, updated=updated, archived=entry['archived'], messages=[], notes=[])
    seen = {}
    clipped = False
    for turn in turns:
        for item in turn['items']:
            _require(isinstance(item, dict))
            kind = item.get('type')
            if kind not in ('userMessage', 'agentMessage') or not _visible(item):
                continue
            user = kind == 'userMessage'
            key = item.get('id')
            _require(isinstance(key, str) and key)
            truncated = bool(item.get('truncated') or item.get('isTruncated'))
            if user:
                content = item.get('content')
                _require(isinstance(content, list))
                parts = []
                for part in content:
                    _require(isinstance(part, dict))
                    if not _visible(part):
                        continue
                    if part.get('type') == 'text':
                        _require(isinstance(part.get('text'), str))
                        parts.append(part['text'])
                        truncated |= bool(part.get('truncated') or part.get('isTruncated'))
                    elif _image(part):
                        images = True
                        parts.append(_IMAGE)
                text = '\n\n'.join(parts)
            else:
                text = item.get('text')
                _require(isinstance(text, str))
            if not text.strip():
                continue
            if key in seen:
                _require(seen[key] == (kind, text), '相同消息返回了不同内容。')
                continue
            seen[key] = (kind, text)
            if truncated or len(text.encode('utf-16-le', 'surrogatepass')) >= _LIMIT * 2:
                text += '\n\n〔此消息可能被截断，桌面端单条读取上限为 20,000 字符。〕'
                clipped = True
            stamp = item.get('timestamp') or item.get('createdAt') or (
                turn.get('startedAt') if user else turn.get('completedAt')) or turn.get('startedAt') or created
            row['messages'].append(dict(role='user' if user else 'assistant', text=text, timestamp=_iso(stamp)))
    if not row['messages']:
        _require(not any(t['items'] for t in turns) and not images, '有会话内容但未读到可导出的正文。')
        row['no_messages'] = True
    if images:
        row['notes'].append('会话含图片，桌面端未提供可导出的图片原件。')
    if clipped:
        row['notes'].append('部分消息可能因桌面端 20,000 字符上限而被截断。')
    return row
