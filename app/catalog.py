"""Combine local Codex transcripts, the desktop chat catalog and user-imported snapshots.

No web requests, credentials, browser stores or user-specific identifiers are needed.
Snapshots use Windows user-scoped data protection. This module never edits the source.
"""
from __future__ import annotations
from pathlib import Path
from contextlib import closing
from dataclasses import dataclass, field
import ctypes
import hashlib
import json
import os
import sqlite3
import tempfile
import zlib

import reader

MARK = b'CX2\n'
SCHEMA = 'codex-conversations/1'


def _protect(data: bytes, read=False) -> bytes:
    """Use Windows' normal current-user protection. Do not persist on other platforms."""
    if os.name!='nt':
        raise RuntimeError('本地正文同步需要 Windows。')
    class Blob(ctypes.Structure):
        _fields_=[('size',ctypes.c_uint32),('ptr',ctypes.c_void_p)]
    src=ctypes.create_string_buffer(data)
    a=Blob(len(data),ctypes.cast(src,ctypes.c_void_p))
    b=Blob()
    fn=(ctypes.windll.crypt32.CryptUnprotectData if read else ctypes.windll.crypt32.CryptProtectData)
    if not fn(ctypes.byref(a),None,None,None,None,1,ctypes.byref(b)):
        raise OSError('无法读取当前 Windows 用户的会话副本，请用当前账号重新同步。')
    try:
        return ctypes.string_at(b.ptr,b.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(b.ptr))


def store_dir(home):
    base=Path(os.environ.get('LOCALAPPDATA') or Path.home()/'AppData'/'Local')
    scope=hashlib.sha256(os.path.normcase(str(Path(home).expanduser().resolve())).encode('utf8')).hexdigest()[:20]
    return base / 'CodexConversationExport' / 'Library' / scope


def file_for(root, uid):
    return Path(root)/(hashlib.sha256(uid.encode()).hexdigest()+'.cxchat')


def _header(file):
    if file.readline(8)!=MARK:
        raise ValueError('无效的会话副本')
    return json.loads(_protect(bytes.fromhex(file.readline(131072).decode('ascii')),True))


def inventory(home,cache=None):
    """Read a consistent snapshot per entry, without decrypting any bodies."""
    root=Path(cache) if cache is not None else store_dir(home)
    entries={}
    failed=0
    for path in root.glob('*.cxchat'):
        if path.is_symlink():
            continue
        try:
            with path.open('rb') as f:
                meta=_header(f)
            uid=meta['id']
            if file_for(root,uid)!=path or not {'count','updated','archived','created','title','digest'}<=meta.keys():
                raise ValueError('无效的会话副本')
            entries[uid]=meta
        except (OSError,KeyError,ValueError,TypeError,AttributeError):
            failed+=1
    return entries,failed


def extract(file,uid):
    with file.open('rb') as f:
        h=_header(f)
        if h['id']!=uid:
            raise ValueError('会话副本标识有误')
        data=zlib.decompress(_protect(f.read(),True))
        if hashlib.sha256(data).hexdigest()!=h['digest']:
            raise ValueError('正文校验失败，请重新同步。')
        return json.loads(data)


def messages(thread):
    items=extract(thread.path,thread.id)
    return [reader.Message(x['role'],x['text'],x['timestamp']) for x in items
            if x['role'] in ('user','assistant') and x['text'].strip()]


def _serialize(data):
    return json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf8')


def _save(root, row, replace=False):
    uid=str(row.get('id') or '').strip()
    if not uid or len(uid)>180:
        raise ValueError('缺少有效会话编号。')
    items=[]
    for m in row.get('messages',[]):
        if not isinstance(m,dict) or m.get('role') not in ('user','assistant'):
            continue
        text=m.get('text')
        if isinstance(text,str) and text.strip():
            items.append({'role':m['role'],'timestamp':reader._iso(m.get('timestamp')),'text':text})
    if not items and not row.get('no_messages'):
        raise ValueError('未找到可导出的正文。')
    data=_serialize(items)
    created=reader._seconds(row.get('created')) or (reader._seconds(items[0]['timestamp']) if items else 0)
    updated=reader._seconds(row.get('updated')) or (reader._seconds(items[-1]['timestamp']) if items else 0) or created
    notes=[str(x)[:160] for x in row.get('notes',[])[:8]]
    if any('〔图片未导入，原始对话含图片〕' in m['text'] for m in items):
        notes.append('数据源只提供了图片占位符。')
    header={'id':uid,'title':reader._title(row.get('title')) or 'ChatGPT 会话',
            'created':created, 'updated':updated,'archived':bool(row.get('archived')),
            'count':len(items),'digest':hashlib.sha256(data).hexdigest(),
            'notes':notes}
    stamp=row.get('updated')
    if isinstance(stamp,float) and int(stamp)==updated and stamp>updated:
        header['precise']=stamp
    path=file_for(root,uid)
    if path.is_symlink():
        raise ValueError('不支持链接类型的缓存文件。')
    if path.exists():
        with path.open('rb') as f:
            old=_header(f)
        if old['id']!=uid:
            raise ValueError('会话编号不匹配。')
        older=updated<old['updated'] or ('precise' in header and header['precise']<old.get('precise',0))
        if old==header or (not replace and (older or (old['count'] and not items))):
            return False
    root.mkdir(exist_ok=True,parents=True)
    blob=MARK+_protect(_serialize(header)).hex().encode('ascii')+b'\n'+_protect(zlib.compress(data))
    fd,path_temp=tempfile.mkstemp(prefix='sync-',dir=root)
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(blob)
        if extract(Path(path_temp),uid)!=items:
            raise ValueError('正文写入验证未通过。')
        os.replace(path_temp,path)
    finally:
        Path(path_temp).unlink(missing_ok=True)
    return True


def _sources(path):
    if path.suffix.lower()=='.cxsync':
        with path.open(encoding='utf-8-sig') as f:
            for line in f:
                if not line.strip():
                    continue
                record=json.loads(line)
                if record.get('schema')!=SCHEMA:
                    raise ValueError('同步文件版本无效。')
                yield record
    else:
        import chat_import
        yield from chat_import.records(path)


@dataclass
class SyncResult:
    added:int=0
    skipped:int=0
    errors:list[str]=field(default_factory=list)


def sync(home, paths, cache=None):
    root=Path(cache) if cache is not None else store_dir(home)
    result=SyncResult()
    for p in paths:
        path=Path(p)
        count=0
        try:
            for rec in _sources(path):
                count+=1
                try:
                    if _save(root,rec):
                        result.added+=1
                    else:
                        result.skipped+=1
                except Exception as exc:
                    result.errors.append(f'{path.name} 第 {count} 条 · {exc}')
            if count==0:
                result.errors.append(f'{path.name} · 未发现可读取的内容。')
        except Exception as exc:
            result.errors.append(f'{path.name} · {exc}')
    return result


def _cloud_catalog(home):
    db=home/'sqlite'/'codex.db'
    if not db.is_file():
        return {}
    with closing(sqlite3.connect(db.absolute().as_uri()+'?mode=ro',uri=True,timeout=2)) as con:
        con.execute('PRAGMA query_only=ON')
        names={row[1] for row in con.execute('pragma table_info(local_thread_catalog)')}
        if not {'thread_id','source_kind','display_title'}<=names:
            return {}
        cols=[x if x in names else '0' for x in ('source_created_at','source_updated_at','source_recency_at')]
        live=' AND coalesce(missing_candidate,0)=0' if 'missing_candidate' in names else ''
        query="SELECT thread_id,display_title,"+','.join(cols)+" FROM local_thread_catalog WHERE source_kind='chatgpt'"+live
        result={}
        for uid,title,created,updated,recency in con.execute(query):
            if not isinstance(uid,str) or not uid:
                continue
            created=reader._seconds(created)
            updated=reader._seconds(updated) or reader._seconds(recency) or created
            if uid not in result or updated>result[uid][2]:
                result[uid]=(reader._title(title) or '新建 ChatGPT 会话',created or updated,updated)
        return result


class Listing(list):
    def __init__(self,rows,problems):
        super().__init__(rows)
        self.problems=problems


def scan(home,cache=None):
    home=Path(home).expanduser()
    root=Path(cache) if cache is not None else store_dir(home)
    rows={t.id:t for t in reader.scan(home)}
    problems=[]
    try:
        live=_cloud_catalog(home)
    except (sqlite3.Error,OSError):
        live={}
        problems.append('桌面会话索引暂时无法读取，请稍后刷新。')
    stored,failed=inventory(home,root)
    if failed:
        problems.append(f'{failed} 条本地副本无法读取，请重新同步。')
    for uid in (live.keys() | stored.keys())-rows.keys():
        rec=stored.get(uid)
        name,start,updated=live.get(uid,('',0,0))
        title=rec['title'] if rec and rec['updated']>=updated else name or rec['title']
        created=start or (rec and rec['created']) or updated
        latest=max(updated, rec['updated'] if rec else 0)
        # Server completion and the local desktop catalog can be a few
        # seconds apart even on the same final message.
        stale=bool(rec and updated>rec['updated']+5)
        notes=list(rec.get('notes',[])) if rec else []
        if stale:
            notes.append('桌面端有更新，导出的是最近一次已同步的正文。')
        rows[uid]=reader.Thread(uid,title,file_for(root,uid),created,latest,
                                bool(rec and rec['archived']),'','',
                                source='chatgpt',available=bool(rec and rec['count']),stale=stale,notes=tuple(notes),
                                empty=bool(rec and not rec['count'] and not stale))
    return Listing(sorted(rows.values(),key=lambda t:(t.updated,t.created,t.id),reverse=True),problems)

