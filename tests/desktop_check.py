"""Offscreen integration test. Uses synthetic transcripts, never a real chat."""
from __future__ import annotations
import os,base64,sys,json,tempfile,io,time
from pathlib import Path
from datetime import datetime
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PIL import Image,ImageDraw
from PySide6.QtCore import Qt,QSettings
from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtTest import QTest
import zstandard
from main import Window,THEME,icon

def make_data(base):
    source=base/'source'
    data=source/'sessions'
    data.mkdir(parents=True,exist_ok=True)
    archived=source/'archived_sessions'
    archived.mkdir(exist_ok=True)
    labels=[
        '订单查询接口的重试与超时处理','把访谈笔记整理成产品需求','Python 生成每周销售报表',
        '客户服务中的意图识别与置信度','梳理知识库的检索流程','自动化测试用例设计','界面图标与色彩对比','数据库连接池的配置建议',
        '模型评估指标与分组抽样','准备演示环境','建立文档索引','记录一次性能分析']
    img=Image.new('RGB',(760,125),'#eaf2ef')
    draw=ImageDraw.Draw(img)
    for i,label in enumerate(('REQUEST','RETRY','SUCCESS')):
        x=25+i*250
        draw.rounded_rectangle((x,26,x+208,99),radius=14, fill=['#1d6d5e','#327ca4','#36564b'][i])
        draw.text((x+85,58),label,fill='white')
        if i<2:
            draw.line((x+210,62,x+245,62),fill='#277260',width=3)
            draw.polygon(((x+235,54),(x+245,62),(x+235,70)),fill='#277260')
    bio=io.BytesIO()
    img.save(bio,'PNG')
    uri='data:image/png;base64,'+base64.b64encode(bio.getvalue()).decode()
    response='建议用 **指数退避** 控制重试间隔。对于已经成功的请求，可以直接返回结果。\n\n| 请求状态 | 下一步 | 最多重试 |\n|---|---|---:|\n| 成功 | 返回数据 | 0 次 |\n| 连接超时 | 等待并重试 | 2 次 |\n\n'+chr(96)*3+'python\nfor attempt in range(3):\n    if fetch_order(order_id):\n        break\n'+chr(96)*3+'\n\n保留每次尝试的耗时，方便排查问题。'
    for i,txt in enumerate(labels):
        is_old=i>=10
        uid=f'12345678-1234-5678-aaaa-{100000000000+i}'
        stamp=f'2026-12-{28-i:02d}T03:26:42Z'
        def line(kind,payload):return json.dumps(dict(type=kind,payload=payload,timestamp=stamp),ensure_ascii=False)
        events=[
            line('session_meta',dict(id=uid,cwd=str(base/'demo-project'),source='vscode',model='Codex',timestamp=stamp)),
            line('response_item',dict(type='message',role='user',content=[dict(type='input_text',text=txt+'，请给出示例。'),dict(type='input_image',image_url=uri)])),
            line('response_item',dict(type='message',role='assistant',phase='commentary',content=[dict(type='output_text',text='INVISIBLE_CONTENT')])),
            line('response_item',dict(type='message',role='assistant',phase='final_answer',content=[dict(type='output_text',text=response)]))]
        if i==1:
            answer='## 长代码测试\n\n'+chr(96)*3+'python\n'+'\n'.join('print("示例行 %d")'%j for j in range(128))+'\n'+chr(96)*3+'\n\n最后一句完整可见。'
            events.extend([line('response_item',dict(type='message',role='user',content=[dict(type='input_text',text='再给一个长示例。')])),line('response_item',dict(type='message',role='assistant',phase='final_answer',content=[dict(type='output_text',text=answer)]))])
        raw=('\n'.join(events)+'\n').encode()
        file=(archived if is_old else data)/('rollout-'+uid+'.jsonl'+('.zst' if i%2 else ''))
        file.write_bytes(zstandard.ZstdCompressor().compress(raw) if i%2 else raw)
        ts=datetime.fromisoformat(stamp.replace('Z','+00:00')).timestamp()
        os.utime(file,(ts,ts))
    return source

def check(out, pdf=True):
    out.mkdir(parents=True, exist_ok=True)
    base=Path(tempfile.mkdtemp(dir=out,prefix='ui-'))
    source=make_data(base)
    print('TEST ROOT',base,flush=True)
    settings=QSettings(str(base/'demo.ini'),QSettings.IniFormat)
    settings.setValue('source',str(source))
    settings.setValue('output',str(base/'exports'))
    app=QApplication.instance() or QApplication([])
    app.setStyle('Fusion')
    app.setStyleSheet(THEME)
    w=Window(settings)
    w.dest=base/'exports'
    w.setAttribute(Qt.WA_DontShowOnScreen)
    w.show()
    def wait():
        start=time.time()
        while True:
            app.processEvents()
            if not w.worker:
                return
            if time.time()-start>190:raise TimeoutError()
            time.sleep(.025)
    QMessageBox.warning=lambda *args:print('QMessageBox',args[1:],flush=True)
    wait()
    assert len(w.threads)==12,len(w.threads)
    w.resize(1100,740)
    w.tabs.button(2).click()
    assert len(w.filtered)==2
    w.tabs.button(0).click()
    w.search.setText('订单')
    assert len(w.filtered)==1
    w.pick_all()
    w.search.clear()
    assert len(w.list.checked)==1
    QTest.mouseClick(w.list.viewport(),Qt.LeftButton,pos=w.list.visualItemRect(w.list.item(1)).center())
    assert len(w.list.checked)==2
    w.formats['html'].click()
    if pdf:
        w.formats['pdf'].click()
    app.processEvents()
    w.grab().save(str(out/'interface.png'))
    w.resize(900,642)
    app.processEvents()
    w.grab().save(str(out/'compact.png'))
    w.start.click()
    assert w.feedback.isVisible() and w.feedback.running
    w.feedback.grab().save(str(out/'in-progress.png'))
    wait()
    app.processEvents()
    assert w.feedback.isVisible() and w.feedback.title_label.text()=='导出成功'
    w.feedback.grab().save(str(out/'success.png'))
    print('Result',w.last,flush=True)
    assert w.last is not None and not w.last.errors and w.last.written==(6 if pdf else 4)
    assert len(list((w.dest/'assets').glob('*.png')))==1
    for path in w.dest.iterdir():
        if path.suffix in {'.md','.html'}:
            raw=path.read_text(encoding='utf-8')
            assert 'INVISIBLE_CONTENT' not in raw and '连接超时' in raw
            if path.suffix=='.html': assert 'data:image/png' in raw and '<table>' in raw and '<pre>' in raw
    w.feedback.again.click()
    assert w.feedback is None and w.isVisible()
    w.start.click()
    wait()
    app.processEvents()
    assert w.feedback.title_label.text()=='文件已是最新'
    w.feedback.grab().save(str(out/'unchanged.png'))
    print('Repeat',w.last,flush=True)
    assert w.last.skipped==(6 if pdf else 4)
    w.feedback.quit_btn.click()
    assert not w.isVisible()
    app.processEvents()
    print('Integration OK',flush=True)
if __name__=='__main__':
    check(Path('work/review').resolve(),'--no-pdf' not in sys.argv)

