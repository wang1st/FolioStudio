"""Native controls and the Folio visual language. All dimensions are logical pixels."""

import math
import random
from PySide6.QtCore import Qt, QSize, QRectF, QPointF
from PySide6.QtGui import (
    QIcon,
    QPixmap,
    QPainter,
    QColor,
    QPen,
    QPainterPath,
    QFont,
    QLinearGradient,
    QBrush,
    QFontDatabase,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QWidget,
    QLabel,
    QHBoxLayout,
    QVBoxLayout,
    QPushButton,
    QFrame,
)

INK = "#eef2f5"
ACCENT = "#74e2c3"
MUTE = "#9ba6b4"
DARK = "#102620"
ALIGN = Qt.AlignmentFlag
ICONS = {
    "studio": "M3 5h18v14H3z M7 9v6 M11 8v8 M15 11v2 M18 10v4",
    "books": "M3 4h4v16H3z M10 4h3v16h-3z M16 5l3-1 3 15-3 1z",
    "mic": "M9 6a3 3 0 0 1 6 0v6a3 3 0 0 1-6 0z M5 11v1a7 7 0 0 0 14 0v-1 M12 19v3 M9 22h6",
    "jobs": "M9 6h12 M9 12h12 M9 18h12 M3 5l1 1 2-2 M3 11l1 1 2-2 M3 17l1 1 2-2",
    "gear": "M9 3h6l.6 2.5 2.2 1.3 2.6-.4 2 4-1.9 1.7v2.3l1.3 1.8-2.5 4-2.7-.8-2 1.2L14 22h-4l-.6-2.4-2.2-1.2-2.4.6-2.4-4 1.7-1.8V11L2 9l2.5-4 2.5.8 1.7-1z M15.3 12a3.3 3.3 0 1 1-6.6 0 3.3 3.3 0 1 1 6.6 0",
    "plus": "M12 5v14 M5 12h14",
    "minus": "M5 12h14",
    "arrow": "M5 12h14 M13 6l6 6-6 6",
    "down": "M6 9l6 6 6-6",
    "folder": "M3 6V4h7l2 3h9v13H3z M3 10h18",
    "check": "M4 12l5 5L20 6",
    "play": "M7 4l13 8-13 8z",
    "pause": "M6 5h4v14H6z M14 5h4v14h-4z",
    "stop": "M5 5h14v14H5z",
    "next": "M5 6l10 6-10 6z M19 5v14",
    "prev": "M19 6L9 12l10 6z M5 5v14",
    "wave": "M3 10v4 M7 6v12 M11 3v18 M15 8v8 M19 5v14 M22 10v4",
    "upload": "M12 16V3 M7 8l5-5 5 5 M4 15v5h16v-5",
    "export": "M12 3v13 M7 11l5 5 5-5 M4 16v4h16v-4",
    "volume": "M3 9h4l5-4v14l-5-4H3z M16 8a6 6 0 0 1 0 8 M19 5a10 10 0 0 1 0 14",
    "pen": "M4 16l12-12 4 4-12 12H4z M13 7l4 4 M13 20h8",
    "search": "M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0 M15 15l6 6",
    "lock": "M5 10h14v11H5z M8 10V7a4 4 0 0 1 8 0v3 M12 14v3",
    "info": "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M12 11v5 M12 7v.4",
    "sliders": "M4 7h8 M16 7h4 M4 17h3 M11 17h9 M12 4v6h4V4z M7 14v6h4v-6z",
    "return": "M4 11l6-6 M4 11l6 6 M4 11h10a6 6 0 0 1 6 6v2",
    "target": "M20 12a8 8 0 1 1-16 0 8 8 0 1 1 16 0 M12 2v5 M12 17v5 M2 12h5 M17 12h5",
    "dots": "M5 11v2 M12 11v2 M19 11v2",
    "page": "M6 3h8l5 5v13H6z M14 3v6h5 M9 13h7 M9 17h5",
}


def icon(key, color=INK):
    fill = color if key in ("play", "pause", "stop") else "none"
    src = f'<svg viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg"><path d="{ICONS[key]}" fill="{fill}" stroke="{color}" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"/></svg>'
    pix = QPixmap(72, 72)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    QSvgRenderer(src.encode()).render(painter)
    painter.end()
    return QIcon(pix)


def emblem(size=44):
    pix = QPixmap(size * 3, size * 3)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size * 3 / 48, size * 3 / 48)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(ACCENT))
    p.drawRoundedRect(QRectF(0, 0, 48, 48), 13, 13)
    p.setPen(QPen(QColor("#112a29"), 3.8, Qt.SolidLine, Qt.RoundCap))
    for x, y, h in [
        (10, 17, 12),
        (17, 11, 21),
        (24, 17, 20),
        (31, 11, 21),
        (38, 17, 12),
    ]:
        p.drawLine(x, y, x, y + h)
    p.end()
    pix.setDevicePixelRatio(3)
    return pix


def setup(app):
    app.setStyle("Fusion")
    if not QFontDatabase.families():
        import os
        from pathlib import Path

        for name in ("msyh.ttc", "msyhbd.ttc", "seguisym.ttf"):
            path = Path(os.getenv("WINDIR", "")) / "Fonts" / name
            if path.is_file():
                QFontDatabase.addApplicationFont(str(path))
    fonts = QFontDatabase.families()
    family = next(
        (
            s
            for s in (
                "Microsoft YaHei UI",
                "PingFang SC",
                "Noto Sans CJK SC",
                "Microsoft YaHei",
                "WenQuanYi Micro Hei",
            )
            if s in fonts
        ),
        app.font().family(),
    )
    app.setFont(QFont(family, 10))
    app.setWindowIcon(QIcon(emblem(128)))
    app.setStyleSheet(STYLE)


def text(value, size=13, color=INK, weight=400, wrap=False):
    label = QLabel(value)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(wrap)
    label.setStyleSheet(
        f"font-size:{size}px; color:{color}; font-weight:{weight}; background:transparent;"
    )
    return label


def panel(name="pane"):
    frame = QFrame()
    frame.setObjectName(name)
    return frame


def layout(parent=None, horizontal=False, margin=0, gap=0):
    box = (QHBoxLayout if horizontal else QVBoxLayout)(parent)
    box.setContentsMargins(*((margin,) * 4 if isinstance(margin, int) else margin))
    box.setSpacing(gap)
    return box


def button(title="", glyph=None, role="quiet", tip=None, size=17):
    btn = QPushButton(("  " if glyph and title else "") + title)
    btn.setObjectName(role)
    btn.setCursor(Qt.PointingHandCursor)
    btn.setMinimumHeight(34)
    btn.setAccessibleName(tip or title or glyph or "")
    if glyph:
        btn.setIcon(icon(glyph, DARK if role in ("primary", "round") else INK))
        btn.setIconSize(QSize(size, size))
    if not title:
        btn.setFixedSize(34, 34)
        btn.setStyleSheet("padding:0;")
    if tip:
        btn.setToolTip(tip)
    return btn


def line(vertical=False):
    f = panel("line")
    (f.setFixedWidth if vertical else f.setFixedHeight)(1)
    return f


class Cover(QWidget):
    """An original landscape drawn at the screen's native resolution."""

    def __init__(self, title, width=78, image=None):
        super().__init__()
        self.art = QPixmap(str(image)) if image and image.is_file() else QPixmap()
        if not self.art.isNull():
            self.art = self.art.scaled(
                width * 2,
                int(width * 2.76),
                Qt.IgnoreAspectRatio,
                Qt.SmoothTransformation,
            )
        self.title = title
        self.setFixedSize(width, int(width * 1.38))

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(self.width() / 100, self.height() / 138)
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(0, 0, 100, 138), 6, 6)
        p.setClipPath(shape)
        if not self.art.isNull():
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            p.drawPixmap(0, 0, 100, 138, self.art)
            p.end()
            return
        p.setPen(Qt.NoPen)
        grad = QLinearGradient(0, 0, 0, 138)
        for stop, c in [
            (0, "#254c5b"),
            (0.52, "#8eacab"),
            (0.7, "#ebbd91"),
            (1, "#325767"),
        ]:
            grad.setColorAt(stop, QColor(c))
        p.fillRect(0, 0, 100, 138, grad)
        p.setBrush(QColor("#ffe0ab"))
        p.drawEllipse(QPointF(69, 75), 14, 14)
        for i, c in enumerate(("#658d90", "#3a6b76", "#1c4758", "#112f42")):
            path = QPainterPath(QPointF(0, 140))
            for x in range(102):
                y = (
                    80
                    + i * 12
                    + math.sin((x + i * 20) / 21) * 10
                    + math.cos((x + i * 14) / 9) * 3
                )
                path.lineTo(x, y)
            path.lineTo(100, 140)
            p.fillPath(path, QColor(c))
        p.setPen(QColor("#f5f7e9"))
        font = p.font()
        font.setPixelSize(15)
        font.setBold(True)
        p.setFont(font)
        p.drawText(
            QRectF(11, 14, 82, 50),
            ALIGN.AlignTop | ALIGN.AlignHCenter | Qt.TextWrapAnywhere,
            self.title[:10],
        )
        p.end()


class Avatar(QWidget):
    def __init__(self, key, size=38):
        super().__init__()
        self.key = key
        self.setFixedSize(size, size)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(self.width() / 60, self.height() / 60)
        a, b = {
            "yuanshan": ("#abe6d8", "#155965"),
            "linxi": ("#b7cdff", "#3e4a90"),
            "qinghe": ("#ffe2ba", "#ac626a"),
            "mowan": ("#e0befb", "#63409a"),
        }.get(self.key, ("#b7bcc4", "#414959"))
        g = QLinearGradient(8, 0, 48, 60)
        g.setColorAt(0, QColor(a))
        g.setColorAt(1, QColor(b))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(g))
        p.drawEllipse(QRectF(0.5, 0.5, 59, 59))
        p.setPen(QPen(QColor("#feffff"), 2.3, Qt.SolidLine, Qt.RoundCap))
        rng = random.Random(self.key)
        for i in range(9):
            h = 3 + rng.random() * 12 * (1 - abs(i - 4) / 6)
            p.drawLine(QPointF(12 + i * 4.5, 30 - h), QPointF(12 + i * 4.5, 30 + h))
        p.end()


STYLE = """
QWidget { color:#e2e7ed; font-size:14px; selection-background-color:#33564f; selection-color:#effffb; }
QMainWindow,QDialog,QMessageBox,QInputDialog,#ground { background:#121518; }
#rail { background:#101315; }
#pane,QMenu { background:#191d21; }
#toolbar { background:#16191d; }
#card { background:#1d2227; border:1px solid #30373e; border-radius:12px; }
#soft { background:#23282e; border-radius:8px; }
#line { background:#30353a; }
QScrollArea,QStackedWidget,QAbstractScrollArea,QScrollArea > QWidget > QWidget {border:none;background:transparent;}
QPushButton { border:none; color:#c8cfd7; border-radius:7px; padding:0 10px; font-weight:500; }
QPushButton:focus,QComboBox:focus,QLineEdit:focus { border:1px solid #62c8b1; }
QPushButton#quiet,QPushButton#nav,QPushButton#tab { background:transparent; }
QPushButton:hover,QPushButton#quiet:hover,QPushButton#nav:hover,QPushButton#tab:hover { background:#293037;color:white; }
QPushButton#nav { color:#99a4ae;font-size:12px; }
QPushButton#nav:checked { background:#1e3834;color:#7be4c6; }
QPushButton#tab { padding:0 8px;color:#9ea8b2;border-radius:0;border:0;border-bottom:2px solid transparent; }
QPushButton#tab:checked { color:#7be4c6; border-bottom:2px solid #7be4c6;font-weight:600; }
QPushButton#secondary { background:#242a30;border:1px solid #383f48;color:#eef0f4;padding:0 13px; }
QPushButton#secondary:hover {background:#323940;}
QPushButton#primary,QPushButton#round { background:#74e2c3; color:#102620; font-weight:600; padding:0 15px; }
QPushButton#primary:hover,QPushButton#round:hover {background:#99efd6;}
QPushButton#round { border-radius:22px;padding:0; }
QPushButton#danger {color:#ffa797; background:#412928;}
QPushButton:disabled,QPushButton#primary:disabled,QPushButton#round:disabled { color:#76808c;background:#282d33; }
QLineEdit,QComboBox,QSpinBox,QDoubleSpinBox,QPlainTextEdit { background:#13171b;border:1px solid #333b43;border-radius:6px;padding:7px 10px; }
QComboBox { padding-right:18px; min-height:21px; }
QComboBox::drop-down { width:22px;border:none; }
QComboBox QAbstractItemView,QMenu { background:#22282e; color:#e3e9ee;border:1px solid #374249;padding:5px;outline:none; }
QComboBox QAbstractItemView::item,QMenu::item { padding:8px 14px;min-height:22px; }
QMenu::item:selected { background:#334e48; }
QSlider::groove:horizontal {height:4px;border-radius:2px;background:#414a53;}
QSlider::sub-page:horizontal {background:#74e2c3;border-radius:2px;}
QSlider::handle:horizontal {background:#e0fff6;border:2px solid #74e2c3; width:10px;margin:-5px 0;border-radius:7px;}
QScrollBar:vertical { background:transparent;width:7px;margin:0; }
QScrollBar::handle:vertical {background:#424c55;border-radius:3px;min-height:24px;}
QScrollBar::add-line,QScrollBar::sub-line { width:0;height:0; }
QScrollBar::add-page,QScrollBar::sub-page {background:transparent;}
QToolTip {background:#242a30;color:#f0f4fa;border:1px solid #434c55;padding:5px;}
QProgressBar { background:#353b43; border:none; border-radius:3px;height:6px;max-height:6px; }
QProgressBar::chunk { background:#74e2c3;border-radius:3px; }
"""
