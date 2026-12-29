"""User-initiated ways to supply cloud transcripts. No browser or account access."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from PySide6.QtWidgets import QDialog,QFileDialog
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from widgets import btn,label,col,row,rule
import catalog
import desktop_sync


EXPORT_HELP='https://help.openai.com/en/articles/7260999-exporting-your-chatgpt-history-and-data'


def choose(parent,thread=None):
    connection=parent.connection()
    blocked=connection.get('blocked')
    reason=desktop_sync.BLOCKED.get(blocked)
    connected=bool(connection.get('id'))
    default=desktop_sync.default_source(parent.home)
    installed=bool(desktop_sync.installed_cli()) if default else False
    dlg=QDialog(parent)
    dlg.setWindowTitle('同步 ChatGPT 正文')
    dlg.setFixedWidth(550)
    dlg.setStyleSheet('QDialog{background:white;}')
    area=col(dlg,12,24)
    if thread:
        area.addWidget(label(thread.title[:75],'section',True))
        note=('这条记录没有返回消息，当前没有可导出的正文。' if thread.empty else
              '当前只读到标题。补充正文后，才能预览和导出这条会话。')
    elif reason:
        area.addWidget(label('暂时无法同步 ChatGPT','title'))
        note=reason+' 本机已有会话仍可导出。'
    else:
        area.addWidget(label('同步 ChatGPT 正文','title'))
        note='可从自己的数据包导入，或连接支持会话读取的 Codex 桌面版。'
    area.addWidget(label(note,'muted',True))
    area.addWidget(rule())
    paths=[]
    selected=[]
    def action(key):
        selected.append(key)
        dlg.accept()
    offline=bool(reason) or not installed
    choose_file=btn('选择数据文件',name='primary' if offline else '',image='folder')
    def files():
        area.addWidget(label('导入 ChatGPT 数据包','smallBold'))
        area.addWidget(label('在支持导出的个人账号中，打开 ChatGPT 的「设置 → 数据控制 → 导出数据」。'
                             '下载后直接选择原始 ZIP，无需解压。也支持 conversations.json、分片 JSON 和 .cxsync。'
                             '要补充新会话，请导入更新的数据包。','muted',True))
        buttons=row()
        buttons.addWidget(choose_file)
        buttons.addWidget(btn('查看官方导出说明',lambda: QDesktopServices.openUrl(QUrl(EXPORT_HELP)),'text','open'))
        buttons.addStretch()
        area.addLayout(buttons)
    def desktop():
        controls=row()
        if not default:
            notice='当前是自选数据源。连接 Codex 需要切回默认目录。'
            controls.addWidget(btn('恢复默认数据源',lambda: action('default'),'quiet','db'))
        elif not installed:
            notice='未检测到支持任务队列的 Codex 桌面版。仅打开 ChatGPT 客户端无法自动同步。'
        elif reason:
            notice=('确认 Codex 已登录目标账号后，可新建专用会话重新检测一次。'
                    '若仍不可用，请导入数据包。检测和同步会使用 Codex 额度。')
            controls.addWidget(btn('重新检测',lambda: action('connect'),'quiet','refresh'))
        else:
            notice=('保持 Codex 在线，点“刷新”或按 F5 同步普通和归档会话。' if connected else
                    '首次连接会打开新的专用会话，核对请求后点一次“发送”。检测通过后自动同步。')
            notice+='连接和同步会使用 Codex 额度。'
            if connected or connection.get('pair'):
                controls.addWidget(btn('立即同步' if connected else '继续检测',lambda: action('refresh'),'primary','refresh'))
            controls.addWidget(btn('重新连接' if connection else '连接桌面版',lambda: action('connect'),
                                   'quiet' if connection else 'primary','db'))
        area.addWidget(label('Codex 桌面版  ·  '+('已连接' if connected else '未连接'),'smallBold'))
        area.addWidget(label(notice,'muted',True))
        if controls.count():
            controls.addStretch()
            area.addLayout(controls)
    first,second=(files,desktop) if offline else (desktop,files)
    first()
    area.addWidget(rule())
    second()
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

