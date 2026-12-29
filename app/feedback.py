"""A single, visible lifecycle for an export job, including very fast exports."""
from __future__ import annotations

from time import monotonic
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialog, QProgressBar, QPlainTextEdit, QApplication
from style import icon
from widgets import btn, label, row, col, panel


class ExportFeedback(QDialog):
    def __init__(self, owner, total, formats, destination):
        super().__init__(owner)
        self.owner = owner
        self.destination = destination
        self.running = True
        self.stopping = False
        self.clean = False
        self.remaining = 6
        self.started = monotonic()
        self.setWindowTitle('正在导出')
        self.setWindowFlags(Qt.Dialog | Qt.WindowTitleHint | Qt.WindowCloseButtonHint)
        if owner.testAttribute(Qt.WA_DontShowOnScreen):
            self.setAttribute(Qt.WA_DontShowOnScreen)
        self.setWindowModality(Qt.WindowModal)
        self.setFixedWidth(532)
        self.setStyleSheet('QDialog {background:#ffffff;}')
        box = col(self, 15, 24)
        head = row(gap=13)
        self.badge = label('')
        self.badge.setAlignment(Qt.AlignCenter)
        self.badge.setFixedSize(48, 48)
        self._badge('export', '#106d5a', '#e4f5ee')
        head.addWidget(self.badge)
        text = col(gap=4)
        self.title_label = label('正在导出…', 'title')
        self.overview = label(f'已选 {total} 条对话   ·   {formats}', 'muted')
        text.addWidget(self.title_label)
        text.addWidget(self.overview)
        head.addLayout(text, 1)
        box.addLayout(head)
        self.progress = QProgressBar()
        self.progress.setRange(0,0)
        self.progress.setFixedHeight(8)
        self.progress.setTextVisible(False)
        box.addWidget(self.progress)
        card = panel('note')
        info = col(card, 7, 14)
        self.item = label('正在核对导出记录…', 'smallBold')
        self.location = label('', 'muted')
        self.location.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.item.setTextInteractionFlags(Qt.TextSelectableByMouse)
        info.addWidget(self.item)
        info.addWidget(self.location)
        box.addWidget(card)
        self._fit(self.location, str(destination))
        self.issues = QPlainTextEdit()
        self.issues.setReadOnly(True)
        self.issues.setFixedHeight(128)
        self.issues.setStyleSheet('QPlainTextEdit{background:#fff9f1;border:1px solid #f2dfc0;padding:8px;font-size:13px;}')
        self.issues.hide()
        box.addWidget(self.issues)
        buttons = row(gap=8)
        self.hint = label('已用 0 秒', 'sub')
        buttons.addWidget(self.hint)
        buttons.addStretch()
        self.stop = btn('停止导出', self.request_stop)
        self.again = btn('继续导出', self.return_to_list, 'quiet')
        self.quit_btn = btn('退出', self.exit_app)
        self.folder = btn('打开文件夹', self.open_folder, 'primary', 'folder')
        self.folder.setStyleSheet('QPushButton#primary { font-size:14px; padding:9px 13px; }')
        for b in (self.stop,self.again,self.quit_btn,self.folder):
            b.setAutoDefault(False)
            buttons.addWidget(b)
            b.setVisible(b is self.stop)
        box.addLayout(buttons)
        self.elapsed = QTimer(self)
        self.elapsed.timeout.connect(self.update_time)
        self.elapsed.start(1000)
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.timeout.connect(self.tick)

    def _badge(self, name, color, background):
        self.badge.setPixmap(icon(name, color).pixmap(27,27))
        self.badge.setStyleSheet(f'background:{background};border-radius:24px;')

    @staticmethod
    def _fit(widget, text):
        widget.ensurePolished()
        widget.setText(widget.fontMetrics().elidedText(text, Qt.ElideMiddle, 433))
        widget.setToolTip(text)

    def center(self):
        self.adjustSize()
        bounds=self.frameGeometry()
        bounds.moveCenter(self.owner.frameGeometry().center())
        self.move(bounds.topLeft())

    def begin(self):
        self.open()
        self.center()

    def update_time(self):
        self.hint.setText(f'已用 {int(monotonic()-self.started)} 秒')

    def update_job(self, index, total, stage):
        if not self.running or self.stopping:
            return
        if index >= total:
            self.title_label.setText('正在确认导出结果…')
            self.progress.setRange(0,1)
            self.progress.setValue(1)
            return
        action, _, name = stage.partition('  ·  ')
        text = '正在读取对话' if action=='读取' else f'正在生成 {action}'
        self.title_label.setText(f'{text}   {index+1} / {total}')
        self._fit(self.item, name or '未命名对话')
        if total>1:
            self.progress.setRange(0,total)
            self.progress.setValue(index)
        # A single conversation has no meaningful percentage. Its busy bar
        # stays animated while Chromium prints or image data is being read.

    def request_stop(self):
        if self.running and not self.stopping:
            self.stopping=True
            self.title_label.setText('正在停止…')
            self.overview.setText('等待当前文件处理完毕，已保存的文件会保留。')
            self.stop.setEnabled(False)
            self.stop.setText('正在停止…')
            self.owner.cancel()

    def complete(self, result):
        self.elapsed.stop()
        self.running=False
        self.progress.hide()
        self.stop.hide()
        successful = result.written + result.updated
        self.clean = not (result.errors or result.notices or result.stopped)
        if result.errors:
            title = '部分导出失败' if successful or result.skipped else '导出失败'
            self._badge('info','#ac402e','#feece7')
        elif result.stopped:
            title = '已停止导出'
            self._badge('info','#9a5f14','#fff1d8')
        elif result.notices:
            title = '导出完成，图片需检查' if all('图片' in x for x in result.notices) else '导出完成，请查看提示'
            self._badge('info','#9a5f14','#fff1d8')
        else:
            title = '导出成功' if successful else '文件已是最新'
            self._badge('check','#096957','#def3eb')
        self.title_label.setText(title)
        self.setWindowTitle(title)
        if self.clean and not successful:
            self.overview.setText(f'已核对 {result.skipped} 份文件，内容没有变化，未重复生成。')
        else:
            self.overview.setText(f'新增 {result.written} 份   ·   更新 {result.updated} 份   ·   跳过 {result.skipped} 份'
                                  + (f'   ·   {len(result.errors)} 项异常' if result.errors else ''))
        if len(result.documents)==1:
            self._fit(self.item, result.documents[0])
        elif result.documents:
            self._fit(self.item, f'共 {len(result.documents)} 份文件   ·   {self.owner.export_formats}')
        else:
            self.item.setText('目标文件夹')
        issues=[]
        if result.errors:
            issues.append('未完成的项目\n'+'\n'.join('• '+s for s in result.errors))
        if result.notices:
            issues.append('导出提示\n'+'\n'.join('• '+s for s in result.notices))
        if issues:
            self.issues.setPlainText('\n\n'.join(issues))
            self.issues.show()
        self.again.show()
        self.quit_btn.show()
        self.folder.setVisible(self.destination.is_dir())
        if self.clean:
            self.hint.setText(f'{self.remaining} 秒后自动退出')
            self.timer.start(1000)
        else:
            self.hint.setText('已保留现有文件' if result.stopped else '请检查上方提示')
            self.again.setText('返回列表')
        self.again.setFocus()
        self.center()
        QApplication.alert(self, 5000)

    def tick(self):
        # A background job must not close before the user sees the result.
        if not self.timer.isActive() or not self.isVisible() or self.owner.feedback is not self:
            return
        if not self.isActiveWindow() or self.owner.isMinimized():
            return
        self.remaining-=1
        if self.remaining<=0:
            self.exit_app()
        else:
            self.hint.setText(f'{self.remaining} 秒后自动退出')

    def open_folder(self):
        self.timer.stop()
        if self.owner.open_dir(root=self.destination):
            if self.clean:
                self.exit_app()
        else:
            self.hint.setText('未能打开文件夹')

    def return_to_list(self):
        self.timer.stop()
        self.accept()

    def exit_app(self):
        if self.running or self.owner.feedback is not self:
            return
        self.timer.stop()
        self.accept()
        self.owner.close()

    def reject(self):
        if self.running:
            self.request_stop()
        else:
            self.return_to_list()

    def done(self, code):
        self.timer.stop()
        self.elapsed.stop()
        super().done(code)

