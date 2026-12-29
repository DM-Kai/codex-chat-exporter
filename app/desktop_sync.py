"""Explicit user-initiated desktop chat sync. No login APIs, clipboard or web automation."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
import json
import os
import re
import secrets
import subprocess
import tempfile
import time
import sys
from urllib.parse import urlencode
from uuid import UUID

import catalog
import desktop_job
import desktop_pages
import reader


class SyncIssue(RuntimeError):
    """Only non-sensitive messages from this module may appear in the UI."""


BLOCKED = {
    'UNAVAILABLE':'专用会话未确认可读取 ChatGPT 历史，未启动同步。',
    'UNAVAILABLE-LIST':'当前专用会话缺少列出历史的工具（list_threads）。',
    'UNAVAILABLE-READ':'当前专用会话缺少读取正文的工具（read_thread）。',
    'UNAVAILABLE-BOTH':'当前专用会话缺少列出历史和读取正文的工具。',
    'UNCHECKED':'专用会话未完成工具检查，暂时无法确认能否同步。',
    'TOOLS':'专用会话的读取工具已不可用，原有副本已保留。',
}


def _block(home,code):
    # Keep the outcome, never the user's reply, directory or a failed binding.
    save_state(home,dict(blocked=code))
    raise SyncIssue(BLOCKED[code]+' 可通过“同步正文”导入 ZIP。')


@dataclass
class Report:
    total:int=0
    archived:int=0
    added:int=0
    updated:int=0
    skipped:int=0
    failed:int=0
    messages:int=0
    problem:str=''

    def summary(self):
        if self.problem:
            return '桌面同步未完成',self.problem,True
        headline=f'同步完成  ·  新增 {self.added} 条，更新 {self.updated} 条，跳过 {self.skipped} 条'
        if self.failed:
            headline=f'同步部分完成  ·  写入 {self.added+self.updated} 条，跳过 {self.skipped} 条，失败 {self.failed} 条'
        detail=f'ChatGPT 共 {self.total} 条，含 {self.archived} 条归档  ·  {self.messages} 条消息'
        if self.failed:
            detail+='  ·  失败记录保留旧副本'
        return headline,detail,bool(self.failed)


def _state_path(home):
    return catalog.store_dir(home)/'desktop.dat'


def state(home):
    path=_state_path(home)
    if not path.is_file():
        return {}
    try:
        data=json.loads(catalog._protect(path.read_bytes(),True))
        if isinstance(data,dict):
            return data
    except (OSError,ValueError):
        pass
    raise SyncIssue('连接信息无法读取，请在“同步正文”中重新连接桌面版。')


def save_state(home,data):
    path=_state_path(home)
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as out:
        tmp=Path(out.name)
        out.write(catalog._protect(catalog._serialize(data)))
    try:
        os.replace(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)


def default_source(home):
    base=Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex')
    return Path(home).resolve()==base.expanduser().resolve()


def installed_cli():
    base=Path(os.environ.get('LOCALAPPDATA') or Path.home()/'AppData'/'Local')/'OpenAI'/'Codex'/'bin'
    files=[p for p in base.glob('*/codex.exe') if p.is_file() and not p.is_symlink()]
    if (base/'codex.exe').is_file():
        files.append(base/'codex.exe')
    return max(files,key=lambda p:p.stat().st_mtime,default=None)


def desktop_running():
    if os.name!='nt':
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT,'codex'):
            pass
        program=Path(os.environ['SystemRoot'])/'System32'/'tasklist.exe'
        result=subprocess.run([str(program),'/FI','IMAGENAME eq codex.exe','/FO','CSV','/NH'],
                              capture_output=True,timeout=8,creationflags=subprocess.CREATE_NO_WINDOW)
        return result.returncode==0 and b'"codex.exe"' in result.stdout.lower()
    except (OSError,subprocess.TimeoutExpired):
        return False


def connect(home):
    if not default_source(home):
        raise SyncIssue('请先切回当前桌面版的默认数据源。')
    if not installed_cli():
        raise SyncIssue('未检测到支持任务队列的 Codex 桌面版。可使用“选择数据文件”导入。')
    try:
        old=state(home)
    except SyncIssue:
        old={}
    if old.get('job'):
        raise SyncIssue('上一次同步还在等待收取，请先点击刷新。')
    key=secrets.token_hex(12)
    folder=Path.home()/'Documents'/'Codex'/'ExporterSync'/key
    folder.mkdir(parents=True,exist_ok=False)
    msg=desktop_job.pairing(key)
    uri='codex://threads/new?'+urlencode({'path':str(folder),'prompt':msg})
    save_state(home,dict(pair=key,cwd=str(folder),started=time.time()))
    try:
        os.startfile(uri)
    except OSError:
        save_state(home,old)
        raise SyncIssue('Windows 无法打开 Codex 桌面链接，请检查是否安装了桌面版。') from None


def _pair(home,data):
    key=data['pair']
    for uid,rec in reader._database(Path(home)).items():
        if rec.get('archived') or not reader._primary(rec) or Path(str(rec.get('cwd') or '.').removeprefix("\\\\?\\"))!=Path(data['cwd']):
            continue
        # Titles and the index's first_user_message can lag or be rewritten.
        # Only accept the first exchange in the specific pairing workspace.
        thread=next((t for t in reader.scan(home) if t.id==uid and not t.archived
                     and Path(t.cwd)==Path(data['cwd'])),None)
        if not thread:
            continue
        messages=reader.read(thread)
        if (len(messages)<2 or messages[0].role!='user' or messages[1].role!='assistant'
            or not messages[0].text.lstrip().startswith('CXDESKTOP-PAIR-'+key+' ')):
            continue
        answer=messages[1].text.strip().strip(chr(96)).strip()
        if answer=='CXDESKTOP-READY-'+key:
            save_state(home,dict(id=uid,cwd=data['cwd']))
            return True
        code=answer.removeprefix('CXDESKTOP-')
        if code!=answer and code in BLOCKED:
            _block(home,code)
    return False


def _folder(home,data):
    uid=data.get('id','')
    try:
        if str(UUID(uid))!=uid:
            raise ValueError()
    except (ValueError,AttributeError):
        raise SyncIssue('尚未连接，请点击“同步正文”连接桌面版。') from None
    rec=reader._database(Path(home)).get(uid)
    if not rec or rec.get('archived'):
        raise SyncIssue('专用同步会话不存在或已归档，请恢复会话或重新连接。')
    folder=Path(data['cwd'])
    if not folder.is_absolute() or not folder.is_dir() or folder.is_symlink() or Path(str(rec.get('cwd') or '.').removeprefix("\\\\?\\"))!=folder:
        raise SyncIssue('专用会话目录已变化，请重新连接。')
    return folder


def _jobdir(folder,job):
    if not re.fullmatch('cx-refresh-[a-f0-9]{24}',job):
        raise SyncIssue('同步任务标记无效。')
    path=folder/job
    if path.is_symlink() or path.resolve()!=folder.resolve()/job:
        raise SyncIssue('同步目录异常，已停止操作。')
    return path


def _remove_files(job):
    # The caller has verified the job name and parent. Never recurse into other data.
    if not job.exists():
        return
    for p in job.iterdir():
        if re.fullmatch(r'(?:inventory|complete|failed|part-\d+-\d+)\.json',p.name) and not p.is_symlink() and p.is_file():
            p.unlink()
    if not any(job.iterdir()):
        job.rmdir()


def _load(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('任务数据缺失。')
    return json.loads(path.read_text('utf-8-sig'))


def _collect(home,job):
    entries=_load(job/'complete.json')['entries']
    if not isinstance(entries,list):
        raise ValueError('缺少清单')
    prior,failed=catalog.inventory(home)
    if failed:
        raise SyncIssue('有本地副本无法读取，已停止写入。')
    root=catalog.store_dir(home)
    report=Report(total=len(entries))
    seen=set()
    for r in entries:
        if (not isinstance(r,dict) or not isinstance(r.get('id'),str) or not r['id'] or
            r['id'] in seen or not isinstance(r.get('archived'),bool)):
            raise ValueError('清单无效')
        seen.add(r['id'])
        report.archived+=int(r['archived'])
    if prior and not seen.intersection(prior):
        raise SyncIssue('当前账号与历史副本没有重合的会话，请确认登录的桌面账号。')
    expected={}
    for i,r in enumerate(entries):
        uid=r['id']
        old=prior.get(uid)
        try:
            if r.get('failed'):
                raise ValueError()
            if 'pages' not in r:
                when=desktop_pages._seconds(r['updatedAt'])
                if not old or r['archived']!=old['archived'] or (
                    when>old['precise'] if 'precise' in old else int(when)>old['updated']):
                    raise ValueError()
                report.skipped+=1
                continue
            n=r['pages']
            if type(n)!=int or not 1<=n<=50000:
                raise ValueError()
            pages=[_load(job/f'part-{i}-{j}.json') for j in range(n)]
            row=desktop_pages.build(r,pages)
            # The sidebar timestamp and the transcript completion time differ.
            # Test that the transcript revision is stable across its own pages.
            revisions=[desktop_pages._seconds(p['thread'].get('updatedAt') or row['updated']) for p in pages]
            if max(revisions)-min(revisions)>.01 or revisions[0]+5<row['updated']:
                raise ValueError('读取期间发生变化')
            if old and old['count'] and len(row['messages'])<old['count']:
                raise ValueError('收到的消息少于已有副本')
            if catalog._save(root,row):
                expected[uid]=len(row['messages'])
                if old:
                    report.updated+=1
                else:
                    report.added+=1
            else:
                if not old or old['archived']!=r['archived']:
                    raise ValueError()
                report.skipped+=1
        except (LookupError,OSError,ValueError,TypeError,AttributeError,OverflowError):
            report.failed+=1
    current,failed=catalog.inventory(home)
    if failed or any(current.get(uid,{}).get('count')!=count for uid,count in expected.items()):
        raise SyncIssue('同步后的消息数量未通过复查，请重新刷新。')
    report.messages=sum(current.get(uid,{}).get('count',0) for uid in seen)
    return report


def _send(cli,uid,msg,cwd):
    try:
        opts=dict(capture_output=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),cwd=cwd,timeout=20)
        if getattr(sys,'frozen',False):
            opts['env']={**os.environ,'PYINSTALLER_RESET_ENVIRONMENT':'1'}
        run=subprocess.run([str(cli),'queue','--thread',uid,'--message',msg],**opts)
        if run.returncode!=0:
            raise SyncIssue('桌面任务投递失败，请确认 Codex 桌面版已启动并支持任务队列。')
    except OSError:
        raise SyncIssue('未能启动桌面任务队列。') from None


def _begin(home,data,folder):
    cli=installed_cli()
    if not cli or not desktop_running():
        raise SyncIssue('请打开 Codex 桌面版并保持运行，然后再点刷新。')
    known,failed=catalog.inventory(home)
    if failed:
        raise SyncIssue('本地同步清单读取失败，未发送任务。')
    job=_jobdir(folder,'cx-refresh-'+secrets.token_hex(12))
    job.mkdir(mode=0o700)
    index={uid:{k:r[k] for k in ('updated','archived','precise') if k in r} for uid,r in known.items()}
    (job/'inventory.json').write_bytes(catalog._serialize(index))
    pending=dict(data,job=job.name,started=time.time())
    save_state(home,pending)
    try:
        _send(cli,data['id'],desktop_job.prompt(job.name),folder)
    except subprocess.TimeoutExpired:
        # Delivery is ambiguous. Keep waiting for this particular receipt.
        pass
    except SyncIssue:
        _remove_files(job)
        save_state(home,data)
        raise
    return pending


@contextmanager
def _exclusive(home):
    import msvcrt
    path=_state_path(home).parent
    path.mkdir(exist_ok=True,parents=True)
    with (path/'desktop.lock').open('a+b') as f:
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            raise SyncIssue('另一个导出窗口正在同步，请勿重复刷新。') from None
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)


def run(home,progress,stop,resume=False,timeout=300):
    """Resume the existing request or queue exactly one, then await its specific receipt."""
    try:
        if not default_source(home):
            raise SyncIssue('当前选择了其他数据源，仅刷新本地记录。')
        with _exclusive(home):
            data=state(home)
            if data.get('blocked') in BLOCKED:
                raise SyncIssue(BLOCKED[data['blocked']])
            start=time.monotonic()
            if data.get('pair'):
                while not stop.is_set() and time.monotonic()-start<timeout:
                    progress(int(time.monotonic()-start),0,'在 Codex 新会话里点一次发送，等待工具检查结果。')
                    if _pair(home,data):
                        data=state(home)
                        resume=False
                        break
                    stop.wait(1.5)
                if data.get('pair'):
                    raise SyncIssue('尚未完成连接，发送后请再点刷新。')
            if resume and not data.get('job'):
                return None
            folder=_folder(home,data)
            if not data.get('job'):
                if stop.is_set():
                    raise SyncIssue('已停止，未发送同步请求。')
                progress(0,0,'正在连接专用会话…')
                data=_begin(home,data,folder)
            job=_jobdir(folder,data['job'])
            start=time.monotonic()
            clean=dict(id=data['id'],cwd=data['cwd'])
            while True:
                if (job/'failed.json').is_file():
                    try:
                        failed=_load(job/'failed.json')
                    except (ValueError,OSError):
                        failed={}
                    _remove_files(job)
                    if isinstance(failed,dict) and failed.get('reason')=='tools':
                        _block(home,'TOOLS')
                    save_state(home,clean)
                    raise SyncIssue('桌面会话读取失败。请检查专用会话中的提示，旧副本已保留。')
                if (job/'complete.json').is_file():
                    progress(0,0,'正在核对正文、时间与归档状态…')
                    try:
                        for attempt in range(4):
                            try:
                                return _collect(home,job)
                            except (ValueError,KeyError,OSError,TypeError):
                                if attempt==3:
                                    raise SyncIssue('未收到完整的同步清单，旧副本已保留。') from None
                                stop.wait(.45)
                    finally:
                        _remove_files(job)
                        save_state(home,clean)
                age=max(0,int(time.time()-data['started']))
                if age>=3600 or not job.is_dir():
                    _remove_files(job)
                    save_state(home,clean)
                    raise SyncIssue('上次同步请求已过期。请确认桌面版正在运行后再点刷新。')
                if stop.is_set() or time.monotonic()-start>=timeout:
                    raise SyncIssue('已停止等待。专用会话可能仍在处理，下次刷新会继续收取。')
                count=sum(1 for _ in job.glob('part-*.json'))
                progress(age,count,'已收到 %d 页正文'%count if count else '正在检查普通和归档会话，请保持 Codex 打开。')
                stop.wait(.75)
    except SyncIssue as exc:
        return Report(problem=str(exc))
    except Exception:
        return Report(problem='未能完成桌面同步，请检查专用会话和本地目录。')

