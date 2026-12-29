"""Local, incremental exporter. The source directory is never a write target."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import printing
import reader
import render

FORMATS = ('md', 'html', 'pdf')
# Change only when the document format changes, independently of UI versions.
REVISION = '1.0.0'


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fingerprint(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def stamp(path: Path):
    try:
        s = path.stat()
        return [s.st_size, s.st_mtime_ns]
    except FileNotFoundError:
        return None


def safe_part(value: str) -> str:
    return re.sub(r'\s+', ' ', re.sub(r'[\x00-\x1f<>:"/\\|?*\u202a-\u202e\u2066-\u2069]', ' ', value)).strip(' .')


def basename(t, key):
    title = safe_part(t.title)[:50].strip(' .') or '未命名对话'
    return f'{datetime.fromtimestamp(t.created):%Y-%m-%d} {title} ({key[:12]})'


def check_path(path: Path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
        raise ValueError(f'为保护现有数据，跳过链接或重解析点 {path.name}')


def write_file(path: Path, data: bytes):
    check_path(path)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.codex-', suffix='.tmp', delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        except Exception:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def ensure_output(dest: Path, home: Path) -> Path:
    if not str(dest).strip():
        raise ValueError('请选择导出文件夹。')
    root = Path(dest).expanduser().resolve()
    if root.is_relative_to(Path(home).resolve()) or root.is_relative_to((Path.home()/'.codex').resolve()):
        raise ValueError('请使用 Codex 数据目录以外的文件夹，避免影响会话源文件。')
    root.mkdir(parents=True, exist_ok=True)
    if not root.is_dir():
        raise NotADirectoryError(str(root))
    return root


@contextmanager
def writer_lock(root: Path):
    """One writer per directory, released by the OS even on an unexpected exit."""
    meta = root / '.codex-export'
    check_path(meta)
    meta.mkdir(exist_ok=True)
    lockfile = meta / 'writer.lock'
    check_path(lockfile)
    with lockfile.open('a+b') as lock:
        try:
            if os.name == 'nt':
                import msvcrt
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError('这个目录正在导出中，请稍后重试或更换目录。') from exc
        yield meta


@dataclass
class Summary:
    total: int = 0
    processed: int = 0
    written: int = 0
    updated: int = 0
    skipped: int = 0
    stopped: bool = False
    errors: list[str] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    documents: list[str] = field(default_factory=list)

    def brief(self):
        s = f'新增 {self.written} 份  ·  更新 {self.updated} 份  ·  跳过 {self.skipped} 份'
        if self.errors:
            s += f'  ·  异常 {len(self.errors)} 项'
        if self.stopped:
            s = '已停止  ·  ' + s
        return s


def read_record(file, key):
    check_path(file)
    if not file.exists():
        return {}
    try:
        rec = json.loads(file.read_text('utf-8'))
        stem = rec['stem']
        if (not isinstance(stem, str) or safe_part(stem) != stem or
                not stem.endswith(f'({key[:12]})') or len(stem) > 110 or
                not isinstance(rec['files'], dict)):
            raise ValueError
        return rec
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError('导出索引异常，已保留旧文件。请另选空文件夹。') from exc


def asset_path(root, name):
    if not re.fullmatch(r'assets/[a-f0-9]{16,64}\.(?:png|jpeg|jpg|gif|bmp|webp|avif)', name):
        raise ValueError('不支持的图片文件名。')
    check_path(root/'assets')
    p = root/name
    check_path(p)
    return p


def check_assets(root, assets):
    return all(p.is_file() and fingerprint(p) == expected
               for name, expected in assets.items() for p in [asset_path(root, name)])


def save_assets(root, data):
    results = {}
    if data:
        check_path(root/'assets')
        (root/'assets').mkdir(exist_ok=True)
    for name, binary in data.items():
        p = asset_path(root, name)
        h = digest(binary)
        if not p.exists():
            write_file(p, binary)
        elif fingerprint(p) != h:
            raise ValueError(f'图片已被修改，已保留 {p.name}。请换一个导出目录。')
        results[name] = h
    return results


def same_inputs(record, signature):
    if record.get('source') != signature:
        return False
    for name, old in record.get('images', {}).items():
        p = Path(name)
        if not p.is_absolute() or str(p).startswith(('\\\\', '//')) or stamp(p) != old:
            return False
    return True


def export_one(t, root, meta, formats, result, progress, cancelled):
    if not getattr(t,'available',True):
        raise ValueError('缺少正文，请先同步会话。')
    result.notices.extend(f'{safe_part(t.title)[:64]}  ·  {w}' for w in getattr(t,'notes',()))
    key = digest(t.id.encode())
    index = meta/(key+'.json')
    rec = read_record(index, key) or {'stem':basename(t, key), 'files':{}}
    initial = stamp(t.path)
    if not initial:
        raise FileNotFoundError('会话日志已移动或删除，请刷新列表。')
    signature = [REVISION, *initial, t.title, t.created, t.model, t.cwd]
    if getattr(t,'source','codex')=='chatgpt':
        signature.append('chatgpt')
    prefix = safe_part(t.title)[:64] or t.id[:12]
    pending = []
    for fmt in formats:
        previous = rec['files'].get(fmt, {})
        target = root/(rec['stem']+'.'+fmt)
        check_path(target)
        original = fingerprint(target) if target.exists() else None
        if original and original != previous.get('hash'):
            result.errors.append(f'{target.name} 已有手动修改或同名文件，已保留原件。请改用新目录或移开原件。')
            continue
        if (original and same_inputs(previous, signature) and
                (fmt != 'md' or check_assets(root, previous.get('assets', {})))):
            result.skipped += 1
            result.documents.append(target.name)
            result.notices.extend(f'{prefix}  ·  {w}' for w in previous.get('warnings', []))
            continue
        pending.append((fmt, target, original, previous))
    if not pending or cancelled():
        return
    messages = reader.read(t)
    if not messages:
        raise ValueError('没有可导出的用户消息或最终答复。')
    bundle = render.build(t, messages)
    del messages
    images = {str(p):stamp(Path(p)) for p in getattr(bundle,'sources', [])}
    warnings = list(dict.fromkeys(bundle.warnings))
    result.notices.extend(f'{prefix}  ·  {w}' for w in warnings)
    for fmt, target, original, previous in pending:
        if cancelled():
            return
        progress(fmt)
        try:
            binary = (bundle.markdown if fmt == 'md' else bundle.html).encode('utf-8')
            content_hash = digest(binary)
            assets = save_assets(root, bundle.assets) if fmt == 'md' else {}
            if original and previous.get('render') == content_hash and previous.get('source', [''])[0] == REVISION:
                final_hash = original
                result.skipped += 1
            else:
                if fmt == 'pdf':
                    with tempfile.TemporaryDirectory(dir=root, prefix='.codex-pdf-') as tmp:
                        stage = Path(tmp)/'export.pdf'
                        printing.print_pdf(bundle.html, stage)
                        if (fingerprint(target) if target.exists() else None) != original:
                            raise RuntimeError('导出期间文件发生变化，已保留原件。')
                        final_hash = fingerprint(stage)
                        os.replace(stage, target)
                else:
                    if (fingerprint(target) if target.exists() else None) != original:
                        raise RuntimeError('导出期间文件发生变化，已保留原件。')
                    write_file(target, binary)
                    final_hash = content_hash
                if original:
                    result.updated += 1
                else:
                    result.written += 1
            rec['files'][fmt] = dict(source=signature, hash=final_hash, render=content_hash,
                                     assets=assets, images=images, warnings=warnings)
            write_file(index, json.dumps(rec, ensure_ascii=False, indent=1).encode('utf-8'))
            result.documents.append(target.name)
        except Exception as exc:
            result.errors.append(f'{target.name}  ·  {exc}')


def export_batch(threads, directory, formats, home, notify=lambda i,n,s:None, cancelled=lambda:False):
    selection = list({t.id:t for t in threads}.values())
    formats = tuple(f for f in FORMATS if f in formats)
    if not selection or not formats:
        raise ValueError('至少选择一条对话和一种格式。')
    root = ensure_output(directory, home)
    result = Summary(total=len(selection))
    with writer_lock(root) as meta:
        for i,t in enumerate(selection):
            if cancelled():
                result.stopped = True
                break
            def progress(fmt=''):
                name = {'md':'Markdown','html':'HTML','pdf':'PDF'}.get(fmt, '读取')
                notify(i, len(selection), f'{name}  ·  {safe_part(t.title)[:48]}')
            progress()
            try:
                export_one(t, root, meta, formats, result, progress, cancelled)
            except Exception as exc:
                result.errors.append(f'{safe_part(t.title)[:55]}  ·  {exc}')
            if cancelled():
                result.stopped = True
                break
            result.processed += 1
        result.notices = list(dict.fromkeys(result.notices))
        notify(result.processed, result.total, '已停止' if result.stopped else '处理完毕')
    return result

