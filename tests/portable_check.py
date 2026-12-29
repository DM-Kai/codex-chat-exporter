"""Check the Windows binary under two isolated directory layouts and a clean environment."""
from pathlib import Path
import os,sys,json,tempfile,subprocess,zipfile

def run(exe):
    raw=Path('work/review').resolve()
    raw.mkdir(exist_ok=True,parents=True)
    root=Path(tempfile.mkdtemp(dir=raw,prefix='portable-'))
    source_name='example-only-id'
    def profile(name):
        home=root/name
        env=os.environ.copy()
        for key,relative in {'APPDATA':'settings','LOCALAPPDATA':'private','USERPROFILE':'','CODEX_HOME':'input data'}.items():
            p=home/relative
            p.mkdir(exist_ok=True,parents=True)
            env[key]=str(p)
        for key in ['PYTHONPATH','PYTHONHOME','QT_QPA_PLATFORM']:
            env.pop(key,None)
        def invoke(*args):
            proc=subprocess.run([str(exe),*map(str,args)],cwd=home,timeout=100,env=env,
                                creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            assert proc.returncode==0, (proc.returncode,args[0])
        src=Path(env['CODEX_HOME'])
        def inventory(name):
            out=home/(name+'.json')
            invoke('--inventory','--output',out)
            return json.loads(out.read_text('utf-8'))
        assert inventory('before')==[]
        return home,src,invoke,inventory
    one,src,invoke,inventory=profile('模拟用户 A')
    source=one/'data.zip'
    thread={'id':source_name,'title':'全新的会话','create_time':1767323045,'update_time':1767323047,
            'mapping':{'1':{'parent':None,'message':{'author':{'role':'user'},
                    'content':{'content_type':'text','parts':['独立数据输入']}}},
                '2':{'parent':'1','message':{'author':{'role':'assistant'},'status':'finished_successfully',
                    'content':{'content_type':'text','parts':['正文已导出，表格和代码按 Markdown 解析。']}}}},
            'current_node':'2'}
    with zipfile.ZipFile(source,'w',compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr('data/conversations-001.json',json.dumps([thread],ensure_ascii=False))
    invoke('--sync',source)
    records=inventory('after')
    assert len(records)==1 and records[0]['id']==source_name and records[0]['count']==2
    output=one/'saved'
    invoke('--batch','--source',src,'--output',output,'--formats','md','html','pdf')
    docs=[x for x in output.iterdir() if x.is_file()]
    assert len(docs)==3 and {f.suffix for f in docs}=={'.pdf','.md','.html'}
    assert all('独立数据输入' in f.read_text('utf-8') and '正文已导出' in f.read_text('utf-8') for f in docs if f.suffix!='.pdf')
    print('Synthetic ZIP imported. Three formats created.',flush=True)
    two,src,invoke,inventory=profile('new-profile-B')
    transfer=two/'bridge.cxsync'
    transfer.write_text(json.dumps({'schema':'codex-conversations/1','id':'other-test','title':'独立会话',
                      'created':1767323045,'updated':1767323050,
                      'messages':[{'role':'user','text':'新问题'},{'role':'assistant','text':'新回答'}]}),encoding='utf-8')
    invoke('--sync',transfer)
    records=inventory('checked')
    assert len(records)==1 and records[0]['id']=='other-test' and records[0]['count']==2
    dest=two/'export'
    invoke('--batch','--source',src,'--output',dest,'--formats','md')
    md,=dest.glob('*.md')
    assert '新回答' in md.read_text('utf-8')
    print('Separate profile, no previous data. Bridge import and export OK.',flush=True)
    print('Test directory',root.name,flush=True)

if __name__=='__main__':
    run(Path(sys.argv[1] if len(sys.argv)>1 else 'work/dist/CodexExporter.exe').resolve())

