"""End-to-end test of the packaged executable. Creates only synthetic data."""
from __future__ import annotations
import sys, subprocess, time, tempfile, json
from pathlib import Path
from desktop_check import make_data


def run(exe):
    root=Path('work/review').resolve()
    root.mkdir(exist_ok=True,parents=True)
    base=Path(tempfile.mkdtemp(dir=root,prefix='check-'))
    home=make_data(base)
    output=base/'打包 验证'
    print('Synthetic output:',output,flush=True)
    def launch():
        begin=time.perf_counter()
        proc=subprocess.run([str(exe),'--batch','--source',str(home),'--output',str(output),
                             '--formats','md','html','pdf'],timeout=150,
                             creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        items={p:p.stat().st_mtime_ns for p in output.iterdir() if p.suffix in {'.md','.pdf','.html'}}
        print('Exit code',proc.returncode, 'elapsed',round(time.perf_counter()-begin,2),
              'files',len(items),flush=True)
        assert proc.returncode==0 and len(items)==36
        return items
    original=launch()
    assert launch()==original
    first=sorted((home/'sessions').glob('*.jsonl'))[0]
    with first.open('a',encoding='utf-8') as f:
        for role,text in [('user','追加的问题'),('assistant','仅更新这一份会话。')]:
            print(json.dumps(dict(type='response_item',timestamp='2026-12-29T04:00:00Z',payload=dict(type='message',role=role,content=[dict(type='input_text' if role=='user' else 'output_text',text=text)]))),file=f)
    updated=launch()
    changes=[p for p in updated if updated[p]!=original[p]]
    assert len(changes)==3 and len({p.stem for p in changes})==1
    for p in updated:
        if p.suffix=='.pdf':
            assert p.read_bytes().startswith(b'%PDF-') and p.stat().st_size>15000
        else:
            body=p.read_text('utf-8')
            assert '连接超时' in body and 'INVISIBLE_CONTENT' not in body
            if p in changes:assert '仅更新这一份会话' in body
    print('Verified 36 files / 36 skipped / 3 updated, no duplicates.',flush=True)
if __name__=='__main__':
    run(Path(sys.argv[1] if len(sys.argv)>1 else 'work/dist/CodexExporter.exe').resolve())

