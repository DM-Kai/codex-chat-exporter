"""User-initiated ways to supply cloud transcripts. No browser or account access."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from PySide6.QtWidgets import QDialog,QFileDialog
from widgets import btn,label,col,row,rule
import catalog
import desktop_sync


def choose(parent,thread=None):
    dlg=QDialog(parent)
    dlg.setWindowTitle('同步 ChatGPT 正文')
    dlg.setFixedWidth(550)
    dlg.setStyleSheet('QDialog{background:white;}')
    area=col(dlg,12,24)
    if thread:
        area.addWidget(label(thread.title[:75],'section',True))
        note=('这条记录没有返回消息，当前没有可导出的正文。' if thread.empty else
              '当前只读到标题。补充正文后，才能预览和导出这条会话。')
    else:
        area.addWidget(label('同步 ChatGPT 正文','title'))
        note='使用桌面版同步普通和已归档的 ChatGPT 会话，或从自己的文件导入。'
    area.addWidget(label(note,'muted',True))
    area.addWidget(rule())
    paths=[]
    selected=[]
    def action(key):
        selected.append(key)
        dlg.accept()
    connected=bool(parent.connection().get('id'))
    area.addWidget(label('Codex 桌面版  ·  '+('已连接' if connected else '未连接'),'smallBold'))
    area.addWidget(label(('保持 Codex 打开，点“刷新”或按 F5 即可增量同步。请保留专用会话。'
                          if connected else '首次连接会打开新的专用会话，请在里面点击一次“发送”。之后点“刷新”即可同步。')+
                          '每次刷新会向专用会话提交任务，使用 Codex 额度。无需网页登录。','muted',True))
    controls=row()
    if desktop_sync.default_source(parent.home):
        if connected:
            controls.addWidget(btn('立即同步',lambda: action('refresh'),'primary','refresh'))
        controls.addWidget(btn('重新连接' if connected else '连接桌面版',lambda: action('connect'),
                               'quiet' if connected else 'primary','db'))
    else:
        controls.addWidget(label('请切回默认数据源后连接桌面版。','sub',True))
    controls.addStretch()
    area.addLayout(controls)
    area.addWidget(rule())
    area.addWidget(label('从自己的数据文件导入','smallBold'))
    area.addWidget(label('支持 ChatGPT 数据 ZIP、conversations.json、分片 JSON 和 .cxsync 文件。相同会话会合并。','muted',True))
    buttons=row()
    choose_file=btn('选择数据文件',name='',image='folder')
    buttons.addWidget(choose_file)
    buttons.addStretch()
    area.addLayout(buttons)
    area.addWidget(rule())
    area.addWidget(label('缓存由当前 Windows 账户保护。请勿将专用会话用于其他工作。','sub',True))
    actions=row()
    actions.addStretch()
    actions.addWidget(btn('返回',dlg.reject,'quiet'))
    area.addLayout(actions)
    def pick():
        files,_=QFileDialog.getOpenFileNames(dlg,'选择 ChatGPT 会话文件','','会话文件 (*.zip *.json *.cxsync)')
        if files:
            paths.extend(files)
            dlg.accept()
    choose_file.clicked.connect(pick)
    dlg.exec()
    return selected[0] if selected else paths


def command(argv,default):
    parser=argparse.ArgumentParser(prog='CodexExporter --sync')
    parser.add_argument('--source',type=Path,default=default)
    parser.add_argument('files',type=Path,nargs='+')
    args=parser.parse_args(argv)
    try:
        if not args.source.is_absolute() or any(not p.is_absolute() for p in args.files):
            return 2
        r=catalog.sync(args.source,args.files)
        if sys.stdout:
            print(f'写入 {r.added} 条，跳过 {r.skipped} 条，异常 {len(r.errors)} 项')
        return int(bool(r.errors))
    except Exception:
        return 1


def inventory(argv,default):
    parser=argparse.ArgumentParser(prog='CodexExporter --inventory')
    parser.add_argument('--source',type=Path,default=default)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(argv)
    try:
        if not args.source.is_absolute() or not args.output.is_absolute() or args.output.suffix.lower()!='.json':
            return 2
        if args.output.resolve().is_relative_to(args.source.resolve()):
            return 2
        records,failed=catalog.inventory(args.source)
        if failed:
            return 1
        rows=[{k:rec[k] for k in ('id','updated','archived','count')} for rec in records.values()]
        with args.output.open('x',encoding='utf-8') as out:
            json.dump(rows,out,ensure_ascii=False)
        return 0
    except Exception:
        return 1

