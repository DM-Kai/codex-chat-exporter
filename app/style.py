"""Desktop theme and small scalable line icons."""
from PySide6.QtCore import Qt, QByteArray, QSize
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

paths = {
    'refresh':'<path d="M20 11a8 8 0 1 0-2 6M20 4v7h-7"/>',
    'help':'<circle cx="12" cy="12" r="9"/><path d="M9 9a3 3 0 1 1 4 3c-1 .5-1 1.5-1 2m0 3v.1"/>',
    'folder':'<path d="M3 18V6a1 1 0 0 1 1-1h6l2 2h8c1 0 1 1 1 2v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z"/>',
    'search':'<circle cx="10.5" cy="10.5" r="6.8"/><path d="m16 16 5 5"/>',
    'arrow':'<path d="M5 12h14m-6-6 6 6-6 6"/>',
    'export':'<path d="M12 3v12m-5-5 5 5 5-5M4 15v4c0 1 1 2 2 2h12c1 0 2-1 2-2v-4"/>',
    'preview':'<path d="M2 12s3-7 10-7 10 7 10 7-3 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>',
    'files':'<rect x="7" y="7" width="13" height="14" rx="2"/><path d="M16 4H5a2 2 0 0 0-2 2v10m8-4h5m-5 4h4"/>',
    'check':'<path d="m4 12 5 5L20 6" stroke-width="2.6"/>',
    'open':'<path d="M10 5H5c-1 0-2 1-2 2v12c0 1 1 2 2 2h12c1 0 2-1 2-2v-6m-6-10h8v8m0-8L10 14"/>',
    'info':'<circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-9v.2"/>',
    'db':'<ellipse cx="12" cy="6" rx="8" ry="3.3"/><path d="M4 6v12c0 4.4 16 4.4 16 0V6M4 12c0 4.4 16 4.4 16 0"/>',
    'lightning':'<path d="M14 2 4 14h7l-1 8 10-12h-7z"/>',
    'list':'<path d="M9 6h11M9 12h11M9 18h11M4 6h.4M4 12h.4M4 18h.4"/>',
    'close':'<path d="m6 6 12 12M18 6 6 18"/>',
    'brand':'<rect stroke="none" fill="#0b6659" x="0" y="0" width="24" height="24" rx="6"/>'
            '<path d="M6 5.75h10m-10 4h6m-6 4h4M16 10v8m-3-3 3 3 3-3" stroke="#fff" stroke-width="1.65"/>',
}


def icon(name, color='#476058'):
    body = paths[name]
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" stroke="{color}" fill="none" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
    engine = QSvgRenderer(QByteArray(svg.encode()))
    out = QIcon()
    for s in (16, 20, 24, 32, 40, 48, 64, 128, 256) if name=='brand' else (16,20,24,32,40):
        pic = QPixmap(QSize(s,s))
        pic.fill(Qt.transparent)
        painter = QPainter(pic)
        engine.render(painter)
        painter.end()
        out.addPixmap(pic)
    return out


THEME = """
* { font-family:"Microsoft YaHei UI","Microsoft YaHei","Segoe UI",sans-serif; color:#203932;
    font-size:14px; outline:0; }
QMainWindow, QDialog, QWidget#shell { background:#f2f5f4; }
QFrame#bar {background:#ffffff;border:none;border-bottom:1px solid #dfe7e4}
QFrame#bottom { background:#ffffff; border-top:1px solid #dee7e4; }
QFrame#card { background:#ffffff; border:1px solid #dce6e2; border-radius:14px; }
QLabel { background:transparent; border:none; }
QLabel#title {font-size:20px; font-weight:700; letter-spacing:0.3px; color:#19352d}
QLabel#section {font-size:17px; font-weight:700;}
QLabel#sub {font-size:12px;color:#647b74}
QLabel#muted {color:#5e756d;font-size:13px}
QLabel#smallBold {font-size:13px;font-weight:600;}
QLabel#counter {background:#e7f4ef;color:#106859;font-size:12px;border-radius:9px;padding:2px 8px;font-weight:600;}
QLabel#tiny {color:#70827b;font-size:12px;}
QLabel#ready {font-size:14px;color:#0c6758;font-weight:600}
QLabel#warn {font-size:14px;color:#a56010;font-weight:600}
QFrame#rule {background-color:#e8eeeb; border:none;}
QFrame#note {background:#f2f8f6;border-radius:9px;}
QPushButton { background:#fff; border:1px solid #d6e2de; border-radius:8px; padding:7px 12px;
    font-size:13px; font-weight:500; }
QPushButton:hover { background:#f1f8f5; border-color:#94bbaf; }
QPushButton:pressed { background:#dfefea; }
QPushButton:focus { border:1px solid #479e8b; }
QPushButton:disabled {color:#9fabaa; background:#f5f7f6;}
QPushButton#text, QPushButton#quiet { background:transparent; border:1px solid transparent; padding:3px 6px; }
QPushButton#text { color:#096a59; font-weight:600; }
QPushButton#quiet { color:#536d65; }
QPushButton#text:hover, QPushButton#quiet:hover { background:#eaf5f1; }
QPushButton#text:focus, QPushButton#quiet:focus { border-color:#91b5ad; }
QPushButton#text:disabled, QPushButton#quiet:disabled { color:#a3afaa; background:transparent; }
QPushButton#primary { background:#096957; font-size:15px; border:none; border-radius:10px;
    color:#fff; padding:13px 16px; font-weight:600; }
QPushButton#primary:hover { background:#065444; }
QPushButton#primary:pressed { background:#0c4f43; }
QPushButton#primary:disabled { background:#c7d7d2; color:#f8fbfa; }
QPushButton#filter {background:transparent; border:none; border-radius:6px; font-size:12px; color:#537067; padding:5px 10px;}
QPushButton#filter:hover {color:#075642;}
QPushButton#filter:checked {background:#fff; color:#076755; font-weight:600; border:1px solid #d6e4df; padding:4px 9px;}
QFrame#filters {background:#f1f5f3; border-radius:8px}
QLineEdit {background:white; border:1px solid #cfddd7; padding:7px; border-radius:8px; font-size:13px;
    selection-background-color:#107363; selection-color:white; }
QLineEdit:focus {border:1px solid #349580;}
QPlainTextEdit, QTextBrowser {background:white; border:1px solid #d8e2df; padding:14px; border-radius:9px; font-size:14px;}
QListWidget {border:0; background:white;}
QListWidget::item {border:0;}
QScrollBar:vertical {width:10px; margin:0; background:transparent;}
QScrollBar::handle:vertical {background:#cddad5; border:2px solid white; border-radius:4px; min-height:30px}
QScrollBar::handle:vertical:hover {background:#9ab6ab}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;}
QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical {background:transparent}
QProgressBar{background:#e3ebe8;border:0;border-radius:3px;}
QProgressBar::chunk{background:#0c856d;border-radius:3px;}
QToolTip{background:#204037;color:white;padding:6px;border:0;}
"""

