"""Reusable desktop controls for the conversation list and export options."""
from pathlib import Path
from datetime import datetime
from PySide6.QtCore import Qt, QSize, QRect, Signal, QEvent
from PySide6.QtGui import QPainter, QColor, QPen, QFont, QFontMetrics, QKeyEvent
from PySide6.QtWidgets import (QWidget, QFrame, QHBoxLayout, QVBoxLayout, QLabel, QPushButton,
                               QListWidget, QListWidgetItem, QStyledItemDelegate, QStyle,
                               QAbstractItemView, QDialog, QPlainTextEdit)
from style import icon


def row(parent=None, gap=8, margin=0):
    box = QHBoxLayout(parent)
    box.setContentsMargins(margin,margin,margin,margin)
    box.setSpacing(gap)
    return box


def col(parent=None, gap=8, margin=0):
    box = QVBoxLayout(parent)
    box.setContentsMargins(margin,margin,margin,margin)
    box.setSpacing(gap)
    return box


def label(text, name='', wrap=False):
    w = QLabel(text)
    w.setTextFormat(Qt.PlainText)
    w.setObjectName(name)
    if wrap:
        w.setWordWrap(True)
    return w


def pict(name, size=18, color='#617b72'):
    w = label('')
    w.setPixmap(icon(name,color).pixmap(size*2,size*2))
    w.setFixedSize(size,size)
    w.setScaledContents(True)
    return w


def btn(text, fn=None, name='', image=None):
    w = QPushButton(text)
    w.setObjectName(name)
    w.setCursor(Qt.PointingHandCursor)
    if image:
        w.setIcon(icon(image, '#ffffff' if name=='primary' else '#47665e'))
        w.setIconSize(QSize(18,18))
    if fn:
        w.clicked.connect(fn)
    return w


def panel(name='card'):
    f = QFrame()
    f.setObjectName(name)
    return f


def rule():
    w = panel('rule')
    w.setFixedHeight(1)
    return w


def font(px, bold=False):
    f = QFont('Microsoft YaHei UI')
    f.setPixelSize(px)
    if bold:
        f.setWeight(QFont.DemiBold)
    return f


def toggle_mark(p, r, tick):
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor('#11705d' if tick else '#b9c9c3'),1.25))
    p.setBrush(QColor('#11705d' if tick else '#ffffff'))
    p.drawRoundedRect(r,4.5,4.5)
    if tick:
        p.setPen(QPen(QColor('white'),1.85,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
        c = r.center()
        p.drawLine(c.x()-4,c.y(),c.x()-1,c.y()+3)
        p.drawLine(c.x()-1,c.y()+3,c.x()+5,c.y()-3)


class FormatButton(QPushButton):
    def __init__(self, name, caption, description, fg, bg, checked=False):
        super().__init__()
        self.short,self.caption,self.description = name,caption,description
        self.fg,self.bg = QColor(fg),QColor(bg)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(66)
        self.setAccessibleName(caption+' '+description)

    def paintEvent(self,event):
        p=QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        on=self.isChecked()
        edge = '#42a28a' if on else '#dce6e1'
        if self.underMouse() or self.hasFocus():
            edge='#167a66'
        p.setPen(QPen(QColor(edge),1.25 if on else 1))
        p.setBrush(QColor('#f2faf6' if on else '#ffffff'))
        p.drawRoundedRect(self.rect().adjusted(1,1,-1,-1),10,10)
        p.translate(0,(self.height()-66)//2)
        p.setPen(Qt.NoPen)
        p.setBrush(self.bg)
        p.drawRoundedRect(QRect(12,15,42,36),7,7)
        p.setPen(self.fg)
        p.setFont(font(12,True))
        p.drawText(QRect(12,15,42,36),Qt.AlignCenter,self.short)
        p.setPen(QColor('#203932'))
        p.setFont(font(14,True))
        p.drawText(QRect(65,9,self.width()-106,24),Qt.AlignLeft|Qt.AlignVCenter,self.caption)
        p.setPen(QColor('#607970'))
        p.setFont(font(12))
        p.drawText(QRect(65,32,self.width()-104,22),Qt.AlignLeft|Qt.AlignVCenter,self.description)
        toggle_mark(p,QRect(self.width()-32,24,17,17),on)
        p.end()


class ItemPainter(QStyledItemDelegate):
    def __init__(self, parent):
        super().__init__(parent)
        self.view=parent
        self.eye=icon('preview','#3d786b')

    def sizeHint(self,option,index):
        return QSize(1,67)

    def paint(self,p,opt,index):
        t=index.data(Qt.UserRole)
        if t is None:
            return
        p.save()
        r=opt.rect
        is_on=t.id in self.view.checked
        hover=bool(opt.state & QStyle.State_MouseOver)
        focus=bool(opt.state & QStyle.State_HasFocus)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor('#e6f4ef' if is_on else '#f2f7f4' if hover else '#ffffff'))
        p.setPen(QPen(QColor('#8abbad')) if focus else Qt.NoPen)
        p.drawRoundedRect(r.adjusted(1,1,-2,-1),8,8)
        p.translate(r.topLeft())
        w=r.width()
        if not is_on and not hover:
            p.setPen(QColor('#edf1ef'))
            p.drawLine(14,66,w-14,66)
        if t.available:
            toggle_mark(p,QRect(13,24,17,17),is_on)
        else:
            p.setPen(QPen(QColor('#bf976a'),2))
            p.drawLine(16,33,27,33)
        p.setFont(font(14, True))
        p.setPen(QColor('#173e34' if is_on else '#243b34'))
        p.drawText(QRect(44,8,w-88,24),Qt.AlignVCenter|Qt.AlignLeft,
                   p.fontMetrics().elidedText(t.title,Qt.ElideRight,w-89))
        p.setFont(font(12))
        p.setPen(QColor('#9c6122' if not t.available or t.stale else '#597469'))
        date=datetime.fromtimestamp(t.updated).strftime('%Y-%m-%d  %H:%M')
        project=Path(t.cwd).name if t.cwd else ''
        origin='ChatGPT' if t.source=='chatgpt' else 'Codex'
        sync=('未返回消息' if t.empty else '待同步正文' if not t.available else
              '有更新，需同步' if t.stale else '正文有提示' if t.notes else '')
        details='   ·   '.join(x for x in (date,origin,sync,'已归档' if t.archived else '',project) if x)
        p.drawText(QRect(44,33,w-88,22),Qt.AlignVCenter|Qt.AlignLeft,
                   p.fontMetrics().elidedText(details,Qt.ElideRight,w-88))
        p.setOpacity(1 if hover or focus else .75)
        self.eye.paint(p,QRect(w-33,24,18,18))
        p.restore()


class ThreadList(QListWidget):
    change=Signal()
    preview=Signal(object)
    def __init__(self):
        super().__init__()
        self.checked=set()
        self.setItemDelegate(ItemPainter(self))
        self.setMouseTracking(True)
        self.setSelectionMode(QAbstractItemView.NoSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setUniformItemSizes(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSpacing(0)
        self.viewport().setCursor(Qt.PointingHandCursor)
        self.setAccessibleName('对话列表，空格键多选，回车键预览')

    def populate(self, threads):
        self.clear()
        for t in threads:
            item=QListWidgetItem()
            item.setData(Qt.UserRole,t)
            item.setData(Qt.AccessibleTextRole,t.title)
            item.setToolTip(t.title[:125]+('\n单击勾选，右侧眼睛图标可预览' if t.available else '\n单击查看同步正文的方法'))
            self.addItem(item)

    def flip(self,t):
        if not t.available:
            self.preview.emit(t)
            return
        self.checked.symmetric_difference_update((t.id,))
        self.viewport().update()
        self.change.emit()

    def mousePressEvent(self,event):
        super().mousePressEvent(event)
        if event.button()==Qt.LeftButton:
            point=event.position().toPoint()
            item=self.itemAt(point)
            if item:
                t=item.data(Qt.UserRole)
                if point.x() >= self.viewport().width()-45:
                    self.preview.emit(t)
                else:
                    self.flip(t)

    def keyPressEvent(self,event:QKeyEvent):
        item=self.currentItem()
        if item and event.key() in (Qt.Key_Enter,Qt.Key_Return,Qt.Key_Space):
            t=item.data(Qt.UserRole)
            if event.key()==Qt.Key_Space:
                self.flip(t)
            else:
                self.preview.emit(t)
        else:
            super().keyPressEvent(event)


def text_dialog(owner, title, subtitle, text, open_dir=None):
    dialog=QDialog(owner)
    dialog.setWindowTitle(title)
    dialog.resize(730,520)
    dialog.setMinimumSize(560,410)
    layout=col(dialog,12,20)
    head=label(title,'section')
    head.setWordWrap(True)
    layout.addWidget(head)
    layout.addWidget(label(subtitle,'muted',True))
    view=QPlainTextEdit()
    view.setReadOnly(True)
    view.setPlainText(text)
    layout.addWidget(view,1)
    buttons=row()
    buttons.addStretch()
    if open_dir:
        buttons.addWidget(btn('打开文件夹',open_dir,'','folder'))
    buttons.addWidget(btn('关闭',dialog.accept,'primary'))
    layout.addLayout(buttons)
    dialog.exec()

