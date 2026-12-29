"""Codex desktop conversation exporter. No server, login, or browser profile."""
from __future__ import annotations

import os
import sys
import threading
from pathlib import Path
from PySide6.QtCore import Qt, QTimer, QSettings, QThread, Signal, QUrl, QSize
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QFileDialog, QLineEdit,
    QSizePolicy, QMessageBox, QButtonGroup, QStackedWidget
)

import reader
import desktop_sync
import catalog
import exporter
import sync_dialog
from style import THEME, icon
from feedback import ExportFeedback
from widgets import row, col, label, panel, btn, pict, rule, ThreadList, FormatButton, text_dialog


APP_VERSION='1.3.1'


class Worker(QThread):
    progress = Signal(int,int,str)
    def __init__(self, action, owner):
        super().__init__(owner)
        self.action=action
        self.stop=threading.Event()
        self.problem=''
        self.result=None

    def run(self):
        try:
            self.result=self.action(self)
        except Exception as exc:
            self.problem=str(exc) or type(exc).__name__


def default_home():
    return Path(os.environ.get('CODEX_HOME') or Path.home()/'.codex').expanduser()


def preview_text(t):
    messages=reader.read(t)
    parts=[]
    count=0
    for m in messages:
        count+=len(m.text)
        tag = '我' if m.role=='user' else ('ChatGPT' if t.source=='chatgpt' else 'Codex')
        parts.append(f'━━   {tag}   ━━\n{m.text[:160000]}')
        if m.images:
            parts.append(f'［附图 {len(m.images)} 张］')
        if count>160000:
            parts.append('预览到此为止，导出会包含后续消息。')
            break
    return len(messages), '\n\n'.join(parts) or '没有可预览的对话内容。'


class Window(QMainWindow):
    def __init__(self, settings=None):
        super().__init__()
        self.setWindowTitle('Codex 对话导出  '+APP_VERSION)
        self.setWindowIcon(icon('brand'))
        self.settings=settings if settings is not None else QSettings(QSettings.IniFormat,QSettings.UserScope,'CodexConversationExport','Preferences')
        self.home=Path(self.settings.value('source',str(default_home())))
        self.dest=Path(self.settings.value('output',str(Path.home()/'Documents'/'Codex 导出')))
        self.threads=[]
        self.filtered=[]
        self.worker=None
        self.action=''
        self.last=None
        self.outdir=None
        self.feedback=None
        self.export_formats=''
        self.close_pending=False
        self.scanned=False
        self.import_report=None
        self.sync_report=None
        self.local_notice=''
        self.resume_checked=False
        self.setMinimumSize(880,602)
        region=QApplication.primaryScreen().availableGeometry()
        self.resize(min(1112,region.width()-52), min(767,region.height()-65))
        shell=QWidget()
        shell.setObjectName('shell')
        self.setCentralWidget(shell)
        outer=col(shell,0)
        self.top=panel('bar')
        head=row(self.top,12)
        head.setContentsMargins(26,15,23,15)
        head.addWidget(pict('brand',39))
        titles=col(gap=2)
        titles.addWidget(label('Codex 对话导出','title'))
        self.source_hint=label('正在查找本地会话','sub')
        titles.addWidget(self.source_hint)
        head.addLayout(titles)
        head.addStretch()
        head.addWidget(btn('同步正文',self.sync_dialog,'','files'))
        head.addWidget(btn('数据源',self.change_source,'quiet','db'))
        self.refresh_btn=btn('刷新',self.refresh,'quiet','refresh')
        self.refresh_btn.setToolTip('刷新本地记录。已连接时同步 ChatGPT 正文（含归档，使用 Codex 额度）  F5')
        head.addWidget(self.refresh_btn)
        head.addWidget(btn('帮助',self.help,'quiet','help'))
        outer.addWidget(self.top)
        self.content=QWidget()
        body=row(self.content,16)
        body.setContentsMargins(22,18,22,18)
        body.addWidget(self.left(),1)
        body.addWidget(self.right())
        outer.addWidget(self.content,1)
        outer.addWidget(self.bottom())
        QShortcut(QKeySequence.Find,self,activated=self.search.setFocus)
        QShortcut(QKeySequence.Refresh,self,activated=self.refresh)
        self.count_selection()
        self.set_path()
        QTimer.singleShot(0,self.reload)

    def resizeEvent(self,event):
        super().resizeEvent(event)
        if hasattr(self,'formats'):
            for control in self.formats.values():
                control.setFixedHeight(54 if self.height()<655 else 66)

    def left(self):
        card=panel()
        layout=col(card,11)
        layout.setContentsMargins(18,17,18,13)
        head=row()
        head.addWidget(label('历史对话','section'))
        self.counter=label('0','counter')
        head.addWidget(self.counter)
        head.addStretch()
        group=panel('filters')
        filters=row(group,2,3)
        self.tabs=QButtonGroup(self)
        for i,name in enumerate(['全部','未归档','已归档']):
            b=btn(name,name='filter')
            b.setCheckable(True)
            self.tabs.addButton(b,i)
            filters.addWidget(b)
        self.tabs.button(0).setChecked(True)
        self.tabs.idClicked.connect(self.filter)
        head.addWidget(group)
        layout.addLayout(head)
        self.search=QLineEdit()
        self.search.addAction(icon('search','#71867e'),QLineEdit.LeadingPosition)
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText('搜索对话标题或项目文件夹')
        self.search.textChanged.connect(self.filter)
        self.search.setFixedHeight(39)
        layout.addWidget(self.search)
        toolbar=row(gap=4)
        self.select_all=btn('全选可导出项',self.pick_all,'text')
        self.clear=btn('清空选择',self.clear_all,'quiet')
        toolbar.addWidget(self.select_all)
        toolbar.addWidget(self.clear)
        toolbar.addStretch()
        toolbar.addWidget(label('按最近更新排序','tiny'))
        layout.addLayout(toolbar)
        layout.addWidget(rule())
        self.stack=QStackedWidget()
        self.list=ThreadList()
        self.list.change.connect(self.count_selection)
        self.list.preview.connect(self.preview)
        self.stack.addWidget(self.list)
        self.empty=label('正在加载…','muted',True)
        self.empty.setAlignment(Qt.AlignCenter)
        empty_box=QWidget()
        empty_layout=col(empty_box,12)
        empty_layout.addStretch()
        empty_layout.addWidget(self.empty)
        self.sync_entry=btn('同步正文或导入数据包',self.sync_dialog,'quiet','files')
        self.sync_entry.hide()
        empty_layout.addWidget(self.sync_entry,0,Qt.AlignCenter)
        empty_layout.addStretch()
        self.stack.addWidget(empty_box)
        self.stack.setCurrentIndex(1)
        layout.addWidget(self.stack,1)
        return card

    def right(self):
        card=panel()
        card.setFixedWidth(344)
        layout=col(card,7)
        layout.setContentsMargins(20,16,20,15)
        head=row()
        head.addWidget(label('导出格式','section'))
        head.addStretch()
        head.addWidget(label('可多选','tiny'))
        layout.addLayout(head)
        self.formats={}
        selected=self.settings.value('formats','md').split(',')
        for kind,short,caption,desc,fg,bg in [
            ('md','MD','Markdown','可编辑文本，图片单独保存','#0c6555','#d9efe7'),
            ('html','</>','HTML','单个网页，内嵌图片','#395e96','#e4ecfb'),
            ('pdf','PDF','PDF','A4 排版，适合打印','#a25437','#fae9df')]:
            w=FormatButton(short,caption,desc,fg,bg,kind in selected)
            self.formats[kind]=w
            w.toggled.connect(self.count_selection)
            layout.addWidget(w)
        layout.addSpacing(1)
        layout.addWidget(rule())
        head=row()
        head.addWidget(label('保存到','smallBold'))
        head.addStretch()
        head.addWidget(btn('更改目录',self.change_path,'text'))
        layout.addLayout(head)
        self.folder=btn('',self.change_path,'','folder')
        self.folder.setFixedHeight(39)
        self.folder.setStyleSheet('text-align:left; padding-left:10px;')
        layout.addWidget(self.folder)
        layout.addStretch(1)
        tip=panel('note')
        box=row(tip,9,10)
        box.addWidget(pict('lightning',18,'#0c735f'),0,Qt.AlignTop)
        desc=col(gap=4)
        desc.addWidget(label('增量导出已开启','smallBold'))
        desc.addWidget(label('同目录跳过已导出的内容，保留手动修改。','sub',True))
        tip.setMinimumHeight(71)
        box.addLayout(desc,1)
        layout.addWidget(tip)
        return card

    def bottom(self):
        bar=panel('bottom')
        area=row(bar,12)
        area.setContentsMargins(26,14,22,14)
        info=col(gap=4)
        self.status=label('选择要导出的对话','ready')
        self.status.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        info.addWidget(self.status)
        self.detail=label('单击对话可多选，点击右侧眼睛图标预览正文','sub')
        self.detail.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Preferred)
        info.addWidget(self.detail)
        area.addLayout(info,1)
        self.results=btn('查看详情',self.details,'text')
        self.results.hide()
        area.addWidget(self.results)
        self.stop_wait=btn('停止等待',self.cancel,'text')
        self.stop_wait.hide()
        area.addWidget(self.stop_wait)
        self.openbtn=btn('打开目录',self.open_dir,'quiet','open')
        area.addWidget(self.openbtn)
        self.start=btn('导出所选对话',self.export,'primary','export')
        self.start.setFixedWidth(208)
        area.addWidget(self.start)
        return bar

    def show_status(self,main,detail='',warn=False):
        self.status.setText(main)
        self.status.setToolTip(main)
        self.status.setObjectName('warn' if warn else 'ready')
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.detail.setText(detail)
        self.detail.setToolTip(detail)

    def set_path(self):
        self.folder.setText('  '+self.folder.fontMetrics().elidedText(str(self.dest),Qt.ElideMiddle,238))
        self.folder.setToolTip(str(self.dest))
        self.openbtn.setEnabled(self.dest.is_dir())

    def change_path(self):
        path=QFileDialog.getExistingDirectory(self,'选择导出目录',str(self.dest if self.dest.exists() else self.dest.parent))
        if path:
            self.dest=Path(path)
            self.set_path()
            self.settings.setValue('output',str(path))
            self.count_selection()

    def change_source(self):
        path=QFileDialog.getExistingDirectory(self,'选择 Codex 数据目录或 sessions 文件夹',str(self.home))
        if not path:
            return
        p=Path(path)
        if p.name.lower() in ('sessions','archived_sessions') and not (p/'sessions').is_dir():
            p=p.parent
        if not (any((p / folder).is_dir() for folder in ('sessions','archived_sessions'))
                or (p/'sqlite'/'codex.db').is_file()):
            QMessageBox.warning(self,'无法识别目录','请选择 Codex 的 .codex 数据目录，或其中的 sessions 文件夹。')
            return
        self.use_source(p)

    def use_source(self,p):
        self.home=p
        if desktop_sync.default_source(p):
            self.settings.remove('source')
        else:
            self.settings.setValue('source',str(p))
        self.resume_checked=False
        self.list.checked.clear()
        self.search.clear()
        self.tabs.button(0).setChecked(True)
        self.reload()

    def open_dir(self,checked=False,root=None):
        path=root or self.dest
        if path.is_dir() and QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            return True
        QMessageBox.information(self.feedback or self,'未能打开目录',str(path))
        return False

    def filter(self,*args):
        q=self.search.text().strip().casefold()
        group=self.tabs.checkedId()
        self.filtered=[t for t in self.threads if (not group or t.archived==(group==2))
                       and (not q or q in (t.title+' '+t.cwd+' '+t.source).casefold())]
        self.list.populate(self.filtered)
        self.counter.setText(str(len(self.filtered)))
        self.stack.setCurrentIndex(0 if self.filtered else 1)
        self.sync_entry.setVisible(not self.threads)
        if not self.threads:
            self.empty.setText('本机还没有可显示的对话\n\n可连接 Codex 桌面版，或直接导入自己的 ChatGPT 数据包。')
        else:
            self.empty.setText('没有匹配的对话\n\n试试其他关键词或切换归档筛选。')
        self.count_selection()

    def pick_all(self):
        self.list.checked.update(t.id for t in self.filtered if t.available)
        self.list.viewport().update()
        self.count_selection()

    def clear_all(self):
        self.list.checked.clear()
        self.list.viewport().update()
        self.count_selection()

    def selected_formats(self):
        return [f for f,b in self.formats.items() if b.isChecked()]

    def count_selection(self,*args):
        n=len(self.list.checked)
        m=len(self.selected_formats())
        hidden=n-sum(t.id in self.list.checked for t in self.filtered)
        self.clear.setEnabled(bool(n))
        self.select_all.setEnabled(any(t.available and t.id not in self.list.checked for t in self.filtered))
        self.start.setEnabled(bool(n and m and not self.worker))
        self.start.setText(f'导出 {n} 条对话' if n else '导出所选对话')
        if self.worker:
            return
        if not n and self.filtered and not any(t.available for t in self.filtered):
            self.show_status('当前列表暂无可导出的正文','点击会话或“同步正文”查看补充方式。',True)
        elif not n:
            self.show_status('选择要导出的对话','单击列表可多选，点击右侧眼睛图标预览正文')
        elif not m:
            self.show_status(f'已选 {n} 条对话','请至少选择一种导出格式', True)
        else:
            hint=f'已选 {n} 条对话  ·  {m} 种格式'
            note=(f'其中 {hidden} 条不在当前筛选结果中，仍会一起导出' if hidden else
                  f'最多生成 {m*n} 份文档，自动跳过未变化的内容')
            self.show_status(hint,note,bool(hidden))

    def launch(self,kind,job):
        if self.worker:
            return
        self.action=kind
        self.worker=Worker(job,self)
        self.worker.progress.connect(self.update_progress)
        self.worker.finished.connect(self.done)
        self.top.setEnabled(False)
        self.content.setEnabled(False)
        self.start.setEnabled(False)
        if kind=='export':
            self.results.hide()
            self.start.setText('正在导出…')
            self.feedback.begin()
        self.worker.start()

    def reload(self):
        if not self.worker and not self.feedback:
            self.search.blockSignals(True)
            self.search.clear()
            self.search.blockSignals(False)
            self.tabs.button(0).setChecked(True)
            self.show_status('正在刷新 Codex 和 ChatGPT 会话…',str(self.home))
            self.launch('scan',lambda worker:catalog.scan(self.home))

    def connection(self):
        try:
            return desktop_sync.state(self.home)
        except (desktop_sync.SyncIssue,OSError):
            return {}

    def refresh(self,checked=False):
        if self.worker or self.feedback:
            return
        link=self.connection()
        if not desktop_sync.default_source(self.home):
            self.local_notice='当前为自选目录。点“同步正文”可恢复默认数据源。'
            self.reload()
            return
        if link.get('blocked'):
            self.local_notice='自动同步不可用。点“同步正文”可导入 ZIP 或重新检测。'
            self.reload()
            return
        if not link:
            if not desktop_sync.installed_cli():
                self.local_notice='未检测到兼容的 Codex。点“同步正文”可导入 ChatGPT 数据包。'
                self.reload()
                return
            if QMessageBox.question(self,'连接桌面版',
                    '要启用 ChatGPT 正文同步吗？\n\n请在新打开的 Codex 专用会话中核对请求，点一次“发送”。'
                    '检测通过后会自动同步普通和归档会话。检测及以后刷新都会使用 Codex 额度。'
                    '\n\n选择“否”仅刷新本地列表。',QMessageBox.Yes|QMessageBox.No,QMessageBox.Yes)!=QMessageBox.Yes:
                self.reload()
                return
            self.connect_desktop()
            return
        self.desktop_refresh()

    def connect_desktop(self):
        try:
            desktop_sync.connect(self.home)
        except (OSError,desktop_sync.SyncIssue) as exc:
            self.show_status('无法连接桌面版',str(exc),True)
            return
        self.desktop_refresh()

    def desktop_refresh(self,resume=False):
        if self.worker or self.feedback:
            return
        home=self.home
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.tabs.button(0).setChecked(True)
        self.sync_report=None
        self.stop_wait.show()
        self.refresh_btn.setText('同步中…')
        self.show_status('正在同步 ChatGPT 正文…','普通与归档会话均会检查，已有正文可以继续保留。')
        def process(w):
            result=desktop_sync.run(home,w.progress.emit,w.stop,resume=resume)
            return catalog.scan(home),result
        self.launch('desktop',process)

    def sync_dialog(self,checked=False,thread=None):
        if self.worker or self.feedback:
            return
        paths=sync_dialog.choose(self,thread)
        if paths=='connect':
            self.connect_desktop()
        elif paths=='refresh':
            self.desktop_refresh()
        elif paths=='default':
            self.use_source(default_home())
        elif paths:
            self.show_status('正在同步正文…','只在本机读取文件，请稍候。')
            home=self.home
            self.launch('sync',lambda worker:catalog.sync(home,paths))

    def preview(self,t):
        if not self.worker:
            if not t.available:
                self.sync_dialog(thread=t)
                return
            self.show_status('正在读取预览…',t.title[:48])
            self.launch('preview',lambda worker:(t,preview_text(t)))

    def export(self):
        if self.worker or self.feedback is not None:
            return
        sel=[t for t in self.threads if t.available and t.id in self.list.checked]
        fmts=self.selected_formats()
        if not sel or not fmts:
            return
        self.settings.setValue('formats',','.join(fmts))
        self.settings.sync()
        self.outdir=self.dest
        self.export_formats=' / '.join(self.formats[f].caption for f in fmts)
        self.feedback=ExportFeedback(self,len(sel),self.export_formats,self.outdir)
        self.feedback.finished.connect(self.feedback_closed)
        self.show_status('准备导出…',str(self.dest))
        self.launch('export',lambda w: exporter.export_batch(sel,self.outdir,fmts,self.home,
                                                            w.progress.emit,w.stop.is_set))

    def feedback_closed(self,*args):
        panel=self.feedback
        self.feedback=None
        if panel:
            panel.deleteLater()

    def cancel(self):
        if self.worker:
            self.worker.stop.set()

    def update_progress(self,i,n,s):
        if self.action=='desktop' and self.worker and not self.close_pending:
            self.show_status(f'正在同步 ChatGPT 正文  ·  {i//60:02d}:{i%60:02d}',s)
        elif self.feedback and self.feedback.running:
            self.feedback.update_job(i,n,s)
            self.show_status(f'正在导出  ·  {min(i+1,n)} / {n}',s)

    def done(self):
        w=self.worker
        self.worker=None
        self.stop_wait.hide()
        self.refresh_btn.setText('刷新')
        self.top.setEnabled(True)
        self.content.setEnabled(True)
        self.set_path()
        self.count_selection()
        w.deleteLater()
        if self.close_pending:
            if self.feedback:
                self.feedback.accept()
            self.close()
            return
        if self.action=='export':
            self.last=(exporter.Summary(total=len(self.list.checked), errors=[w.problem])
                       if w.problem else w.result)
            self.results.show()
            self.feedback.complete(self.last)
            self.show_status(self.feedback.title_label.text()+'  ·  '+self.last.brief(),
                             f'已处理 {self.last.processed} / {self.last.total} 条对话  ·  {self.outdir}',
                             not self.feedback.clean)
        elif w.problem:
            if self.action=='scan':
                self.threads=[]
                self.list.checked.clear()
                self.filter()
                self.source_hint.setText('数据源打开失败')
            self.show_status('操作未完成',w.problem,True)
            QMessageBox.warning(self,'操作未完成',w.problem)
        elif self.action=='sync':
            self.import_report=w.result
            self.reload()
        elif self.action in ('scan','desktop'):
            local_notice,self.local_notice=self.local_notice,''
            old={t.id:t for t in self.threads}
            if self.action=='desktop':
                self.threads,self.sync_report=w.result
            else:
                self.threads=w.result
                self.sync_report=None
            self.list.checked.intersection_update(t.id for t in self.threads if t.available)
            local=sum(t.source=='codex' for t in self.threads)
            cloud=len(self.threads)-local
            ready=sum(t.available for t in self.threads)
            self.source_hint.setText(f'Codex {local}   ·   ChatGPT {cloud}   ·   可导出 {ready} 条')
            self.source_hint.setToolTip(str(self.home))
            self.filter()
            self.list.scrollToTop()
            new=sum(t.id not in old for t in self.threads)
            waiting=sum(t.source=='chatgpt' and not t.empty and (not t.available or t.stale) for t in self.threads)
            empty=sum(t.empty for t in self.threads)
            problems=list(getattr(self.threads,'problems',[]))
            note=[]
            link=self.connection()
            blocked=link.get('blocked')
            if waiting and not blocked:
                note.append(f'{waiting} 条待同步，点“同步正文”查看方式')
            if empty:
                note.append(f'{empty} 条未返回消息')
            warning=False
            if self.sync_report is not None:
                title,details,warning=self.sync_report.summary()
                note.insert(0,details)
            elif self.import_report is not None:
                report,self.import_report=self.import_report,None
                title=f'本地同步  ·  写入 {report.added} 条，跳过 {report.skipped} 条'
                problems.extend(report.errors)
            elif local_notice or blocked:
                title='仅刷新本机记录  ·  未同步 ChatGPT'
                note.insert(0,local_notice or '点“同步正文”可导入 ZIP 或重新检测。')
                warning=True
            elif self.scanned:
                title=f'本地已刷新  ·  新增 {new} 条，当前可导出 {ready} 条'
            else:
                title='选择要导出的对话'
                if link.get('id'):
                    note.insert(0,'已连接桌面版，点“刷新”同步正文及归档会话')
            self.scanned=True
            self.show_status(title,'  ·  '.join(note) or '单击列表可多选，点击右侧眼睛图标预览正文',bool(warning or waiting or problems))
            if problems:
                text_dialog(self,'有部分数据未读入',title,'\n'.join(problems))
            if not self.resume_checked:
                self.resume_checked=True
                if desktop_sync.default_source(self.home) and link.get('job'):
                    self.desktop_refresh(resume=True)
            if self.action=='desktop' and blocked and self.sync_report and self.sync_report.problem:
                self.sync_dialog()
        elif self.action=='preview':
            t,(count,body)=w.result
            info=f'正文预览  ·  {count} 条消息  ·  图片以数量标记'
            text_dialog(self,t.title[:85],info+('  ·  '+'  '.join(t.notes) if t.notes else ''),body)

    def details(self):
        if self.last:
            txt='保存目录\n'+str(self.outdir)
            if self.last.documents:
                txt+='\n\n本次核对的文件\n'+'\n'.join('• '+s for s in self.last.documents)
            if self.last.errors:
                txt+='\n\n未完成的项目\n'+'\n'.join('• '+s for s in self.last.errors)
            if self.last.notices:
                txt+='\n\n导出提示\n'+'\n'.join('• '+s for s in self.last.notices)
            if not self.last.errors and not self.last.notices:
                txt+='\n\n导出文件和增量索引均已检查。'
            text_dialog(self,'导出结果',self.last.brief(),txt,lambda:self.open_dir(root=self.outdir))

    def help(self):
        text_dialog(self,'使用说明','本地读取与导出    ·    v'+APP_VERSION,
            '1   选择对话\n点击“刷新”重新读取桌面会话目录并重置筛选。可搜索标题、项目名或 ChatGPT。单击行勾选，或使用“全选可导出项”。点眼睛图标查看正文。\n\n'
            '同步正文\n首次点击“同步正文”连接桌面版，在专用会话中核对并发送一次请求。工具检查通过后，保持 Codex 在线，用“刷新”或 F5 同步普通和归档会话。检测和同步会使用 Codex 额度。仅默认数据源可连接。若提示 UNAVAILABLE，可重新检测，或点“选择数据文件”导入自己的 ChatGPT ZIP。离线导入后要更新，请导入新的 ZIP。标有“有更新”的条目导出的是上次的正文。\n\n'
            '2   选择格式和目录\nMarkdown 可编辑，分享时记得同时复制 assets 文件夹。HTML 把图片嵌入单个离线网页。PDF 使用本机 Chrome 或 Edge 的独立临时配置打印，不会使用已有浏览器账号。\n\n'
            '导出后\n成功或文件已是最新时，结果窗口会显示 6 秒后自动退出。点击“继续导出”可留在列表，点击“打开文件夹”可直接查看文件。异常或停止时不会自动退出。\n\n'
            '3   重新导出\n选择原目录，工具会按会话和格式跳过未变化的文档，更新有新内容的文档。首次导出的文件名会一直保留。请保留 .codex-export 索引文件夹。手动修改过的文件不会被覆盖，需要时可移走原件后再导出。\n\n'
            '范围与隐私\n只导出本机可读的用户消息、最终答复与可访问的位图。同步的正文使用当前 Windows 用户数据保护保存。导出文档是明文，分享前请检查敏感内容。远程图片保留链接，缺失图片会提示。\n\n'
            '当前数据源\n'+str(self.home))

    def closeEvent(self,event):
        if self.worker:
            self.close_pending=True
            self.cancel()
            self.show_status('当前操作正在停止','请等当前会话处理完成后再关闭窗口。')
            event.ignore()
        else:
            if self.feedback:
                self.feedback.accept()
            event.accept()


def batch(arguments):
    """Explicit source, destination and formats. No saved GUI preferences are used."""
    import argparse
    parser=argparse.ArgumentParser(prog='CodexExporter --batch')
    parser.add_argument('--source',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--formats',nargs='+',choices=exporter.FORMATS,required=True)
    args=parser.parse_args(arguments)
    if not args.source.is_absolute() or not args.output.is_absolute():
        return 2
    try:
        threads=[t for t in catalog.scan(args.source) if t.available]
        if not threads:
            return 3
        result=exporter.export_batch(threads,args.output,args.formats,args.source)
        if sys.stdout:
            print(result.brief())
        return 1 if result.errors else 0
    except Exception as e:
        if sys.stderr:
            print(e, file=sys.stderr)
        return 1


def main():
    if sys.argv[1:2]==['--sync']:
        return sync_dialog.command(sys.argv[2:],default_home())
    if sys.argv[1:2]==['--inventory']:
        return sync_dialog.inventory(sys.argv[2:],default_home())
    if sys.argv[1:2]==['--batch']:
        return batch(sys.argv[2:])
    app=QApplication(sys.argv)
    app.setStyle('Fusion')
    app.setStyleSheet(THEME)
    window=Window()
    window.show()
    return app.exec()


if __name__=='__main__':
    try:
        sys.exit(main())
    except Exception as e:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0,str(e),'Codex 对话导出',0x10)
        raise

