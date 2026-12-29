"""Folio's project editor, native media inspector and production queue."""

import copy
from datetime import datetime
import html
from pathlib import Path
import re
import shutil

from PySide6.QtCore import Qt, QTimer, QUrl, QThreadPool, QRunnable, Signal, QObject
from PySide6.QtGui import (
    QDesktopServices,
    QKeySequence,
    QShortcut,
    QTextCursor,
    QColor,
    QTextBlockFormat,
    QTextCharFormat,
)
from PySide6.QtWidgets import (
    QMainWindow,
    QWidget,
    QStackedWidget,
    QScrollArea,
    QPlainTextEdit,
    QComboBox,
    QLineEdit,
    QSlider,
    QProgressBar,
    QFileDialog,
    QMessageBox,
    QInputDialog,
    QLabel,
    QMenu,
    QSizePolicy,
    QTextEdit,
)

from .core import Library, progress, exports, lines, read, clean_title
from .design import (
    ACCENT,
    MUTE,
    INK,
    Cover,
    Avatar,
    emblem,
    layout,
    line,
    panel,
    button,
    text,
    icon,
)
from .transport import Transport
from .dialogs import Form, Settings, override, new_voice
from .runner import Runner
from .ingest import read_source
from .preview import annotate as scan


def clear(box):
    while box.count():
        part = box.takeAt(0)
        if part.widget():
            part.widget().hide()
            part.widget().deleteLater()
        elif part.layout():
            clear(part.layout())


def scroll():
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    inside = QWidget()
    area.setWidget(inside)
    return area, layout(inside, gap=6)


def elide(label, value, length):
    label.setText(label.fontMetrics().elidedText(value, Qt.ElideRight, max(30, length)))
    label.setToolTip(value)


def show_folder(path):
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


class Imported(QObject):
    finished = Signal(object, str)


class Importer(QRunnable):
    def __init__(self, path):
        super().__init__()
        self.path = path
        self.events = Imported()

    def run(self):
        try:
            self.events.finished.emit(read_source(self.path), "")
        except Exception as exc:
            self.events.finished.emit(None, str(exc) or "请检查文档格式")


class Studio(QMainWindow):
    def __init__(self, home):
        super().__init__()
        self.setWindowTitle("Folio Studio   ·   有声书工作台")
        self.setMinimumSize(1050, 700)
        self.resize(1440, 894)
        self.setAcceptDrops(True)
        self.lib = Library(home)
        self.runner = Runner(self.lib)
        self.runner.done.connect(self.finished)
        self.runner.output.connect(self.log_output)
        self.runner.stage.connect(self.staged)
        self.project = None
        self.index = 0
        self.importing = False
        self.autosave = QTimer(self, interval=550, singleShot=True)
        self.autosave.timeout.connect(self.commit)
        self.ticker = QTimer(self, interval=1800)
        self.ticker.timeout.connect(self.refresh)
        self.hide_note = QTimer(self, interval=5000, singleShot=True)
        self.hide_note.timeout.connect(lambda: self.notice.hide())
        self._build()
        chosen = self.lib.prefs.get("last")
        self.select(
            self.lib.projects.get(chosen) or next(iter(self.lib.projects.values()))
        )
        self.shortcuts = []
        for seq, fn in [
            ("Ctrl+O", self.import_file),
            ("Ctrl+S", self.commit),
            ("Ctrl+N", self.new_book),
            ("Ctrl+Return", lambda: self.start("本章")),
            ("Ctrl+1", lambda: self.navigate(0)),
            ("Ctrl+2", lambda: self.navigate(1)),
            ("Ctrl+3", lambda: self.navigate(2)),
            ("Ctrl+4", lambda: self.navigate(3)),
            ("Ctrl+,", self.settings),
            ("Ctrl+Space", self.transport.play),
        ]:
            key = QShortcut(QKeySequence(seq), self)
            key.activated.connect(fn)
            self.shortcuts.append(key)
        if self.lib.errors:
            self.notify("有无法读取的项目，已保留原文件。" + self.lib.errors[0])

    def _build(self):
        central = panel("ground")
        self.setCentralWidget(central)
        row = layout(central, True)
        rail = panel("rail")
        rail.setFixedWidth(78)
        nav = layout(rail, margin=(9, 16, 9, 15), gap=9)
        logo = QLabel()
        logo.setPixmap(emblem(38))
        logo.setAlignment(Qt.AlignCenter)
        nav.addWidget(logo)
        nav.addSpacing(19)
        self.navs = []
        for i, (key, label) in enumerate(
            [("studio", "制作"), ("books", "书库"), ("mic", "声线"), ("jobs", "任务")]
        ):
            btn = button(" ", role="nav", tip=f"{label}   Ctrl+{i + 1}")
            btn.setText("")
            btn.setCheckable(True)
            btn.setFixedSize(60, 67)
            parts = layout(btn, margin=(3, 9, 3, 7), gap=4)
            image = QLabel()
            image.setAlignment(Qt.AlignCenter)
            title = text(label, 12, MUTE, 500)
            title.setAlignment(Qt.AlignCenter)
            parts.addWidget(image)
            parts.addWidget(title)
            btn.clicked.connect(lambda _, n=i: self.navigate(n))
            self.navs.append((btn, image, title, key))
            nav.addWidget(btn)
        nav.addStretch()
        prefs = button("", "gear", tip="引擎设置   Ctrl+,", size=22)
        prefs.clicked.connect(self.settings)
        nav.addWidget(prefs, 0, Qt.AlignHCenter)
        nav.addWidget(text("v1.0", 11, "#819099"), 0, Qt.AlignHCenter)
        row.addWidget(rail)
        row.addWidget(line(True))
        main = layout()
        row.addLayout(main, 1)
        head = panel("toolbar")
        head.setFixedHeight(70)
        top = layout(head, True, (23, 0, 22, 0), 12)
        top.addWidget(text("Folio Studio", 20, INK, 650))
        top.addSpacing(3)
        top.addWidget(text("/", 18, "#59626b"))
        self.current = button("", "down", tip="切换项目")
        self.current.setLayoutDirection(Qt.RightToLeft)
        self.current.setMinimumWidth(94)
        self.current.setMaximumWidth(255)
        self.current.clicked.connect(self.book_menu)
        top.addWidget(self.current)
        self.saved = text("已保存", 12, MUTE)
        top.addWidget(self.saved)
        top.addStretch()
        self.openbtn = button(
            "导入书稿", "upload", "secondary", "导入本地文档   Ctrl+O"
        )
        self.openbtn.clicked.connect(self.import_menu)
        self.exportbtn = button("导出", "export", "secondary", "导出已通过检查的 MP3")
        self.exportbtn.clicked.connect(self.export_audio)
        self.startbtn = button("开始制作", "play", "primary")
        self.startbtn.setMinimumHeight(38)
        self.startbtn.clicked.connect(self.start_menu)
        for b in [self.openbtn, self.exportbtn, self.startbtn]:
            top.addWidget(b)
        main.addWidget(head)
        main.addWidget(line())
        self.notice = text("", 13, ACCENT, 500, True)
        self.notice.setContentsMargins(23, 7, 18, 7)
        self.notice.hide()
        main.addWidget(self.notice)
        self.pages = QStackedWidget()
        main.addWidget(self.pages, 1)
        self.pages.addWidget(self.editor_page())
        shelf, self.shelf = self.collection(
            "项目书库",
            "各项目独立保存原文、校音和制作进度。",
            "新建项目",
            self.new_book,
        )
        self.pages.addWidget(shelf)
        library, self.cards = self.collection(
            "声线库",
            "选择本书的参考声线。试听播放的是实际参考录音。",
            "添加本机声线",
            self.add_voice,
        )
        self.pages.addWidget(library)
        self.pages.addWidget(self.jobs_page())
        main.addWidget(line())
        holder = panel("toolbar")
        bottom = layout(holder)
        self.transport = Transport()
        bottom.addWidget(self.transport)
        self.transport.issue.connect(self.notify)
        main.addWidget(holder)

    def collection(self, title, description, action, fn):
        page = QWidget()
        col = layout(page, margin=(36, 28, 36, 18), gap=12)
        head = layout(horizontal=True)
        head.addWidget(text(title, 26, INK, 600))
        head.addStretch()
        add = button(action, "plus", "secondary")
        add.clicked.connect(fn)
        head.addWidget(add)
        col.addLayout(head)
        col.addWidget(text(description, 14, MUTE))
        col.addSpacing(6)
        area, box = scroll()
        box.setSpacing(12)
        col.addWidget(area, 1)
        return page, box

    def editor_page(self):
        page = QWidget()
        row = layout(page, True)
        side = panel()
        side.setFixedWidth(250)
        col = layout(side, margin=(15, 23, 15, 13), gap=13)
        self.book_info = layout(horizontal=True, gap=14)
        col.addLayout(self.book_info)
        col.addSpacing(3)
        col.addWidget(line())
        titlebar = layout(horizontal=True)
        self.chapter_count = text("章节", 14, INK, 600)
        titlebar.addWidget(self.chapter_count)
        titlebar.addStretch()
        plus = button("", "plus", tip="新增章节")
        plus.clicked.connect(self.new_chapter)
        titlebar.addWidget(plus)
        col.addLayout(titlebar)
        self.query = QLineEdit()
        self.query.setPlaceholderText("搜索章节或原文")
        self.query.setClearButtonEnabled(True)
        self.query.textChanged.connect(self.filter_chapters)
        col.addWidget(self.query)
        chapter_scroll, self.chapters = scroll()
        self.chapters.setSpacing(4)
        col.addWidget(chapter_scroll, 1)
        self.side = side
        row.addWidget(side)
        row.addWidget(line(True))
        center = layout()
        row.addLayout(center, 1)
        tabbar = layout(horizontal=True, margin=(22, 0, 20, 0), gap=17)
        self.tabs = []
        for n, label in enumerate(["原文编辑", "多音字", "质检记录"]):
            tab = button(label, role="tab")
            tab.setFixedHeight(54)
            tab.setCheckable(True)
            tab.clicked.connect(lambda _, i=n: self.tab(i))
            self.tabs.append(tab)
            tabbar.addWidget(tab)
        tabbar.addStretch()
        self.more = button("", "dots", tip="章节操作", size=21)
        self.more.clicked.connect(self.chapter_menu)
        tabbar.addWidget(self.more)
        center.addLayout(tabbar)
        center.addWidget(line())
        self.workspace = QStackedWidget()
        center.addWidget(self.workspace, 1)
        editor = QWidget()
        body = layout(editor, margin=(33, 29, 32, 16), gap=14)
        self.kicker = text("", 12, ACCENT, 600)
        body.addWidget(self.kicker)
        self.heading = text("", 25, INK, 600)
        self.heading.setMinimumWidth(0)
        self.heading.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        body.addWidget(self.heading)
        self.editor = QTextEdit()
        self.editor.setAcceptRichText(False)
        self.editor.setAccessibleName("章节原文")
        self.editor.setPlaceholderText("在这里粘贴或输入本章原文…")
        self.editor.setStyleSheet(
            "QTextEdit{background:transparent;border:none;color:#dce3e8;font-size:18px;}"
        )
        self.editor.document().setDocumentMargin(1)
        self.editor.textChanged.connect(self.draft)
        self.editor.setContextMenuPolicy(Qt.CustomContextMenu)
        self.editor.customContextMenuRequested.connect(self.context_menu)
        body.addWidget(self.editor, 1)
        self.pron_bar = layout(horizontal=True, gap=8)
        body.addLayout(self.pron_bar)
        body.addWidget(line())
        strip = layout(horizontal=True, gap=6)
        self.count = text("", 12, MUTE)
        strip.addWidget(self.count)
        strip.addStretch()
        annotate = button("标注读音", "pen", tip="选中文字后设置读音")
        annotate.clicked.connect(self.set_reading)
        strip.addWidget(annotate)
        self.play_ch = button("听本章", "play", "secondary")
        self.play_ch.clicked.connect(self.listen_chapter)
        strip.addWidget(self.play_ch)
        body.addLayout(strip)
        self.workspace.addWidget(editor)
        self.review_area, self.review = scroll()
        self.review.setContentsMargins(23, 19, 23, 19)
        self.qa_area, self.qa = scroll()
        self.qa.setContentsMargins(23, 19, 23, 19)
        self.workspace.addWidget(self.review_area)
        self.workspace.addWidget(self.qa_area)
        row.addWidget(line(True))
        row.addWidget(self.inspector())
        return page

    def inspector(self):
        frame = panel()
        frame.setFixedWidth(283)
        col = layout(frame, margin=(20, 0, 20, 18), gap=15)
        label = text("制作参数", 15, INK, 600)
        label.setFixedHeight(39)
        label.setContentsMargins(0, 13, 0, 0)
        col.addWidget(label)
        col.addWidget(line())
        head = layout(horizontal=True)
        head.addWidget(text("演播声线", 13, MUTE, 500))
        head.addStretch()
        view = button("声线库", "arrow", size=14)
        view.setLayoutDirection(Qt.RightToLeft)
        view.clicked.connect(lambda: self.navigate(2))
        head.addWidget(view)
        col.addLayout(head)
        self.voice_box = layout(horizontal=True, gap=9)
        col.addLayout(self.voice_box)
        self.voice_note = text("", 12, MUTE, wrap=True)
        col.addWidget(self.voice_note)
        rate = layout(horizontal=True)
        rate.addWidget(text("朗读速度", 13, MUTE))
        rate.addStretch()
        self.tempo_label = text("", 14, ACCENT, 600)
        rate.addWidget(self.tempo_label)
        col.addLayout(rate)
        self.tempo = QSlider(Qt.Horizontal)
        self.tempo.setRange(70, 135)
        self.tempo.setAccessibleName("朗读速度")
        self.tempo.valueChanged.connect(self.change_speed)
        self.tempo.sliderReleased.connect(self.commit)
        col.addWidget(self.tempo)
        col.addSpacing(1)
        col.addWidget(line())
        self.specs = {}
        for a, b in [
            ("语音引擎", "VoxCPM2"),
            ("交付格式", "MP3  ·  320 kbps"),
            ("采样率", "48 kHz"),
            ("质检", "音高 + 全量 ASR"),
        ]:
            spec = layout(horizontal=True)
            spec.addWidget(text(a, 13, MUTE))
            spec.addStretch()
            self.specs[a] = text(b, 13, INK, 500)
            spec.addWidget(self.specs[a])
            col.addLayout(spec)
        col.addStretch()
        col.addWidget(line())
        status = layout(horizontal=True)
        status.addWidget(text("全书进度", 14, INK, 600))
        status.addStretch()
        self.pct = text("", 14, ACCENT, 600)
        status.addWidget(self.pct)
        col.addLayout(status)
        self.meter = QProgressBar()
        self.meter.setTextVisible(False)
        col.addWidget(self.meter)
        self.overview = text("", 12, MUTE, wrap=True)
        col.addWidget(self.overview)
        self.task_btn = button("查看制作任务", "jobs", "secondary")
        self.task_btn.clicked.connect(lambda: self.navigate(3))
        col.addWidget(self.task_btn)
        return frame

    def jobs_page(self):
        page = QWidget()
        col = layout(page, margin=(32, 22, 32, 20), gap=14)
        bar = layout(horizontal=True, gap=9)
        bar.addWidget(text("制作任务", 25, INK, 600))
        bar.addStretch()
        self.job_folder = button("工作目录", "folder", "secondary")
        self.job_folder.clicked.connect(
            lambda: show_folder(
                self.runner.root if self.runner.job else self.lib.folder(self.project)
            )
        )
        self.cancel = button("停止任务", "stop", "danger")
        self.cancel.clicked.connect(self.stop)
        self.cancel.hide()
        bar.addWidget(self.job_folder)
        bar.addWidget(self.cancel)
        col.addLayout(bar)
        self.job_title = text("尚未启动制作", 16, INK, 500, True)
        col.addWidget(self.job_title)
        self.job_meter = QProgressBar()
        self.job_meter.setTextVisible(False)
        self.job_meter.setValue(0)
        col.addWidget(self.job_meter)
        self.job_status = text(
            "完成引擎设置后，可以制作单章或全书。", 13, ACCENT, wrap=True
        )
        col.addWidget(self.job_status)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setAccessibleName("制作日志")
        self.log.setPlaceholderText("运行时会在这里显示分段、注音、合成和质检记录。")
        self.log.setMaximumBlockCount(700)
        self.log.setStyleSheet(
            "font:13px 'Cascadia Mono','Consolas',monospace; color:#c4ced9; background:#101316;padding:15px;"
        )
        col.addWidget(self.log, 3)
        col.addWidget(text("运行历史", 15, INK, 600))
        area, self.history = scroll()
        col.addWidget(area, 2)
        return page

    def notify(self, message):
        self.notice.setText(message)
        self.notice.show()
        self.hide_note.start()

    def navigate(self, index):
        self.commit()
        self.pages.setCurrentIndex(index)
        for i, (btn, image, title, key) in enumerate(self.navs):
            btn.setChecked(i == index)
            color = ACCENT if i == index else MUTE
            image.setPixmap(icon(key, color).pixmap(23, 23))
            title.setStyleSheet(f"color:{color};font-size:12px;font-weight:500;")
        if index == 1:
            self.library_cards()
        elif index == 2:
            self.voice_cards()
        elif index == 3:
            self.history_rows()

    def select(self, project):
        self.commit()
        self.project = project
        self.lib.prefs["last"] = project["id"]
        self.lib.configure()
        self.current.setText(
            self.current.fontMetrics().elidedText(project["title"], Qt.ElideRight, 181)
            + "  "
        )
        self.current.setToolTip(project["title"] + " · 切换项目")
        self.tempo.blockSignals(True)
        self.tempo.setValue(round(project["tempo"] * 100))
        self.tempo.blockSignals(False)
        self.tempo_label.setText(f"{project['tempo']:.2f}×")
        self.query.blockSignals(True)
        self.query.clear()
        self.query.blockSignals(False)
        self.book_banner()
        self.voice_controls()
        self.show_chapter(0, commit=False)
        self.navigate(0)

    def book_banner(self):
        clear(self.book_info)
        p = self.project
        self.book_info.addWidget(Cover(p["title"], 68))
        stack = layout(gap=5)
        title = text("", 16, INK, 600)
        elide(title, p["title"], 130)
        stack.addWidget(title)
        self.book_words = text("", 12, MUTE)
        stack.addWidget(self.book_words)
        manage = button("项目信息", "pen", size=13)
        manage.setStyleSheet("font-size:12px;text-align:left;padding:0;color:#82d6be;")
        manage.clicked.connect(self.info)
        manage.setFixedHeight(27)
        stack.addWidget(manage)
        self.book_info.addLayout(stack, 1)
        self.book_count()

    def book_count(self):
        chs = self.project["chapters"]
        size = sum(len(c["text"].strip()) for c in chs)
        self.chapter_count.setText(f"章节目录   {len(chs)}")
        self.book_words.setText(f"{len(chs)} 章   ·   {size:,} 字")

    def show_chapter(self, index, commit=True):
        if commit:
            self.commit()
        self.index = index
        ch = self.project["chapters"][index]
        self.kicker.setText(
            f"CHAPTER   {index + 1:02d}     /     {len(self.project['chapters']):02d}"
        )
        self.heading.setText(ch["title"])
        self.heading.setToolTip(ch["title"])
        self.editor.blockSignals(True)
        self.editor.setPlainText(ch["text"])
        cursor = self.editor.textCursor()
        cursor.select(QTextCursor.Document)
        fmt = QTextBlockFormat()
        fmt.setLineHeight(154, QTextBlockFormat.ProportionalHeight.value)
        cursor.mergeBlockFormat(fmt)
        cursor.movePosition(QTextCursor.Start)
        self.editor.setTextCursor(cursor)
        self.editor.document().clearUndoRedoStacks()
        self.editor.blockSignals(False)
        self.count_words()
        self.update_marks()
        self.refresh()
        self.tab(0)
        if index + 1 in self.audio:
            self.listen_chapter(False)
        elif self.voice:
            self.preview(self.voice, False)

    @property
    def voice(self):
        return self.lib.voices.get(self.project["voice"])

    def filter_chapters(self):
        q = self.query.text().strip().lower()
        key = (
            self.project["id"],
            self.index,
            tuple(self.audio),
            tuple(bool(x) for x in self.have),
            q,
            tuple(
                (c["title"], c["text"] if q else "") for c in self.project["chapters"]
            ),
        )
        if key == getattr(self, "_chapter_key", None):
            return
        self._chapter_key = key
        clear(self.chapters)
        for i, ch in enumerate(self.project["chapters"]):
            if q and q not in (ch["title"] + ch["text"]).lower():
                continue
            outline = panel("soft" if i == self.index else "empty")
            if i == self.index:
                outline.setStyleSheet(
                    "QFrame#soft{background:#203833;border:1px solid #305349;}"
                )
            item = layout(outline, True, (7, 5, 6, 5), 6)
            code = text(f"{i + 1:02d}", 12, ACCENT if i == self.index else MUTE, 500)
            code.setFixedWidth(23)
            item.addWidget(code)
            label = button(ch["title"])
            label.setStyleSheet(
                "QPushButton{text-align:left;padding:0;font-size:13px;color:"
                + (ACCENT if i == self.index else "#d5dce1")
                + ";} QPushButton:hover{color:white;}"
            )
            label.setText(
                label.fontMetrics().elidedText(ch["title"], Qt.ElideRight, 129)
            )
            label.setMinimumWidth(10)
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            label.setToolTip(ch["title"])
            label.clicked.connect(lambda _, n=i: self.show_chapter(n))
            item.addWidget(label, 1)
            marker = text(
                "✓" if i + 1 in self.audio else "◌" if self.have[i] else "○",
                14,
                ACCENT if i + 1 in self.audio or self.have[i] else "#77838e",
            )
            marker.setToolTip(
                "已通过质检"
                if i + 1 in self.audio
                else "制作中"
                if self.have[i]
                else "待制作"
            )
            item.addWidget(marker)
            self.chapters.addWidget(outline)
        if not self.chapters.count():
            self.chapters.addWidget(text("没有匹配的章节", 13, MUTE))
        self.chapters.addStretch()

    def count_words(self):
        n = len(self.editor.toPlainText().strip())
        sec = round(n / 3.4 / self.project["tempo"])
        self.count.setText(f"{n:,} 字    ·    约 {sec // 60:02d}:{sec % 60:02d}")

    def update_marks(self):
        raw = self.editor.toPlainText()
        self.preview_text, marks = scan(self.lib, self.project, raw)
        selections = []
        unique = {}
        cursor = QTextCursor(self.editor.document())
        # Qt positions are UTF-16 code units, including surrogate pairs.
        start = units = 0
        for pos, word, py in marks[:800]:
            units += len(raw[start:pos].encode("utf-16-le")) // 2
            start = pos
            cursor.setPosition(units)
            cursor.setPosition(
                units + len(word.encode("utf-16-le")) // 2, QTextCursor.KeepAnchor
            )
            sel = QTextEdit.ExtraSelection()
            sel.cursor = QTextCursor(cursor)
            sel.format.setUnderlineStyle(QTextCharFormat.SingleUnderline)
            sel.format.setUnderlineColor(QColor("#56b8a7"))
            sel.format.setToolTip(py)
            selections.append(sel)
            unique[word] = py
        self.editor.setExtraSelections(selections)
        clear(self.pron_bar)
        if not unique:
            return
        self.pron_bar.addWidget(text("读音", 12, MUTE))
        budget = max(130, self.editor.width() - 150)
        for i, (word, py) in enumerate(unique.items()):
            label = word + "   " + py
            item = button(label, tip="调整本书读音 · " + word)
            item.setStyleSheet(
                "QPushButton {background:#1b302e;color:#86dec8;font-size:12px;padding:0 10px;} QPushButton:hover{background:#294840;}"
            )
            item.setFixedHeight(29)
            span = item.fontMetrics().horizontalAdvance(label) + 34
            if i >= 3 or budget < span:
                item.deleteLater()
                break
            item.clicked.connect(lambda _, w=word: self.set_reading(w))
            self.pron_bar.addWidget(item)
            budget -= span
        self.pron_bar.addStretch()
        see = button(f"查看 {len(marks)} 处", "arrow", size=13)
        see.setLayoutDirection(Qt.RightToLeft)
        see.clicked.connect(lambda: self.tab(1))
        self.pron_bar.addWidget(see)

    def draft(self):
        self.project["chapters"][self.index]["text"] = self.editor.toPlainText()
        self.editor.setExtraSelections([])
        self.count_words()
        self.book_count()
        self.saved.setText("保存中…")
        self.play_ch.setEnabled(False)
        self.autosave.start()

    def commit(self):
        if self.project:
            if self.autosave.isActive():
                self.update_marks()
            self.autosave.stop()
            self.lib.store(self.project)
            self.saved.setText("已保存")
            self.refresh()

    def change_speed(self, value):
        self.project["tempo"] = value / 100
        self.tempo_label.setText(f"{value / 100:.2f}×")
        self.count_words()
        self.autosave.start()

    def refresh(self):
        folder = self.lib.run_folder(self.project)
        self.run_dir = folder
        self.audio = exports(folder)
        n = len(self.project["chapters"])
        try:
            self.have, self.totals = progress(folder, n)
        except (OSError, ValueError):
            return
        self.filter_chapters()
        self.play_ch.setEnabled(self.index + 1 in self.audio)
        percent = len(self.audio) * 100 // n
        self.pct.setText(f"{percent}%")
        self.meter.setValue(percent)
        self.overview.setText(
            f"已交付 {len(self.audio)} / {n} 章    ·    已合成 {sum(self.have)} 段"
        )
        if self.runner.active:
            job = self.runner.job
            target = self.lib.projects[job["project"]]
            try:
                h, totals = progress(self.runner.root, len(target["chapters"]))
                ready = sum(h[i - 1] for i in job["chapters"])
                goal = sum(totals.get(i, 0) for i in job["chapters"])
                self.job_meter.setRange(0, max(1, goal))
                self.job_meter.setValue(ready)
                self.job_status.setText(
                    f"{self.phase}    /    已合成 {ready} 段，计划 {goal or '待分段'} 段"
                )
            except (OSError, ValueError, IndexError):
                pass

    def voice_controls(self):
        clear(self.voice_box)
        voice = self.voice
        self.voice_box.addWidget(Avatar(self.project["voice"], 35))
        picker = QComboBox()
        chevron = QLabel(picker)
        chevron.setPixmap(icon("down", MUTE).pixmap(16, 16))
        chevron.setAttribute(Qt.WA_TransparentForMouseEvents)
        arrow = layout(picker, True, (0, 0, 7, 0), 0)
        arrow.addStretch()
        arrow.addWidget(chevron)
        picker.setAccessibleName("演播声线")
        picker.setMinimumWidth(90)
        picker.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        for v in self.lib.voices.values():
            picker.addItem(
                v.name + (" · 私人" if v.private else "  ·  " + v.gender + "声"), v.id
            )
        picker.setCurrentIndex(picker.findData(self.project["voice"]))
        picker.activated.connect(lambda i: self.choose_voice(picker.itemData(i)))
        self.voice_box.addWidget(picker, 1)
        listen = button("", "play", "secondary", "试听声线")
        listen.setStyleSheet("QPushButton#secondary{padding:0;}")
        listen.clicked.connect(lambda: self.preview(self.voice))
        self.voice_box.addWidget(listen)
        self.voice_note.setText(voice.description if voice else "请选择一个可用的声线")

    def choose_voice(self, key):
        self.project["voice"] = key
        self.voice_controls()
        self.commit()
        self.preview(self.voice, False)
        if self.pages.currentIndex() == 2:
            self.voice_cards()

    def preview(self, voice, play=True):
        if voice:
            self.transport.load(
                voice.ref,
                voice.name,
                "本机私有参考" if voice.private else "参考声线试听",
                play,
                self.lib.prefs["ffmpeg"],
            )

    def listen_chapter(self, play=True):
        if self.index + 1 in self.audio:
            self.transport.load(
                self.audio[self.index + 1],
                self.heading.text(),
                "本章成品  ·  MP3",
                play,
                self.lib.prefs["ffmpeg"],
            )

    def tab(self, n):
        if self.autosave.isActive():
            self.commit()
        self.workspace.setCurrentIndex(n)
        for i, button_ in enumerate(self.tabs):
            button_.setChecked(i == n)
        if n == 1:
            self.readings()
        if n == 2:
            self.quality()

    def context_menu(self, pos):
        menu = self.editor.createStandardContextMenu()
        menu.addSeparator()
        menu.addAction("设定所选词读音", self.set_reading)
        menu.exec(self.editor.mapToGlobal(pos))

    def set_reading(self, word=None):
        if not isinstance(word, str):
            word = self.editor.textCursor().selectedText().strip()
        if override(self, self.project, word):
            self.update_marks()
            self.commit()
            self.tab(1)

    def readings(self):
        clear(self.review)
        head = layout(horizontal=True)
        head.addWidget(text("本书词典", 18, weight=600))
        head.addStretch()
        add = button("添加读音", "plus", "secondary")
        add.clicked.connect(self.set_reading)
        head.addWidget(add)
        self.review.addLayout(head)
        self.review.addWidget(
            text("按最长短语匹配。同长时优先采用本书读音。", 13, MUTE, wrap=True)
        )
        for word, py in self.project["overrides"].items():
            row = layout(horizontal=True, gap=7)
            row.addWidget(text(word + "    " + py, 14, ACCENT, wrap=True), 1)
            edit = button("", "pen", tip="编辑")
            edit.clicked.connect(lambda _, w=word: self.set_reading(w))
            remove = button("", "minus", tip="移除本条读音")
            remove.clicked.connect(lambda _, w=word: self.remove_rule(w))
            row.addWidget(edit)
            row.addWidget(remove)
            self.review.addLayout(row)
        self.review.addSpacing(14)
        self.review.addWidget(text("本章朗读预览", 17, weight=600))
        self.review.addWidget(
            text(
                "花括号表示引擎接收的拼音。注音仅作用于朗读副本。", 12, MUTE, wrap=True
            )
        )
        run = self.run_dir
        preview = self.preview_text
        formatted = re.sub(
            r"(\{[a-zA-Zvü]+[1-5]\})",
            r'<span style="color:#74e2c3">\1</span>',
            html.escape(preview),
        )
        view = QTextEdit()
        view.setReadOnly(True)
        view.setHtml(
            '<div style="font-size:16px;line-height:165%">'
            + formatted.replace("\n", "<br>")
            + "</div>"
        )
        view.setStyleSheet("background:#191d21;border-radius:10px;padding:12px;")
        view.setMinimumHeight(172)
        self.review.addWidget(view, 1)
        audit = read(run / "output" / "pron_audit.json", {})
        if audit:
            self.review.addWidget(
                text(
                    f"全书规则命中 {audit['rule_hits']} 次   ·   复听建议 {len(audit['listen_review'])} 处",
                    13,
                    ACCENT,
                )
            )
            for item in audit["listen_review"]:
                if item["chapter"] == self.index + 1:
                    self.segment(
                        self.review, item["id"], item["phrase"] + "  ·  建议复听"
                    )
            for char, items in audit["uncovered_watch"].items():
                self.review.addWidget(
                    text(
                        "待核对　"
                        + "　".join(f"{x['word']} × {x['count']}" for x in items),
                        12,
                        MUTE,
                        wrap=True,
                    )
                )
        go = button("运行全书读音审计", "target", "secondary")
        go.clicked.connect(lambda: self.start("校音"))
        self.review.addWidget(go)

    def remove_rule(self, word):
        self.project["overrides"].pop(word, None)
        if word in self.project.get("pause_before", []):
            self.project["pause_before"].remove(word)
        self.update_marks()
        self.commit()
        self.readings()

    def segment(self, box, jid, description):
        row = layout(horizontal=True, gap=5)
        row.addWidget(text(description, 13, INK, wrap=True), 1)
        path = self.run_dir / "output" / "parts" / (jid + ".wav")
        listen = button("", "play", tip="试听片段")
        listen.setEnabled(path.is_file())
        listen.clicked.connect(lambda: self.transport.load(path, jid, "原始片段"))
        row.addWidget(listen)
        redo = button("重录")
        redo.clicked.connect(lambda: self.start("重录", jid))
        row.addWidget(redo)
        box.addLayout(row)

    def quality(self):
        clear(self.qa)
        folder = self.run_dir / "output"
        summary = read(folder / "qa_summary.json", {})
        row = next(
            (r for r in summary.get("chapters", []) if r["chapter"] == self.index + 1),
            None,
        )
        self.qa.addWidget(text("本章质检", 18, weight=600))
        if row:
            self.qa.addWidget(
                text(
                    f"检查 {row['n']} 段    ·    异常 {row['flagged']} 段    ·    平均覆盖率 {row['mean_cov']:.1%}",
                    14,
                    ACCENT,
                    wrap=True,
                )
            )
        else:
            self.qa.addWidget(
                text(
                    "当前版本尚无识别记录。合成后检查音高、内容缺漏与尾句。",
                    14,
                    MUTE,
                    wrap=True,
                )
            )
        f0 = read(folder / "f0fix.json", {})
        if f0:
            self.qa.addWidget(
                text(
                    f"本次音高基准 {f0.get('target', 0)} Hz    ·    仍有 {len(f0.get('residual', []))} 段偏离",
                    13,
                    MUTE,
                )
            )
        sources = read(self.run_dir / "build" / "chapters.json", [])
        findings = {
            r["id"]: r
            for r in lines(folder / "qa.jsonl")
            if r.get("chapter") == self.index + 1
        }
        if len(sources) > self.index:
            for s, section in enumerate(sources[self.index]["sections"]):
                for i, item in enumerate(section["items"]):
                    jid = f"{self.index + 1:02d}_{s:03d}_{i:05d}"
                    info = findings.get(jid)
                    self.qa.addWidget(line())
                    self.segment(self.qa, jid, f"{i + 1:02d}   {item['text']}")
                    if info:
                        flags = info.get("flags", [])
                        self.qa.addWidget(
                            text(
                                "、".join(flags)
                                if flags
                                else "通过   ·   " + str(info["dur"]) + " 秒",
                                12,
                                "#f3ad85" if flags else ACCENT,
                            )
                        )
                        mismatch = info.get("ratio", 1) < 1
                        if mismatch and not flags:
                            self.qa.addWidget(
                                text(
                                    "转写有差异，建议试听并核对数字、专名与否定词。",
                                    12,
                                    "#f3c188",
                                    wrap=True,
                                )
                            )
                        if (flags or mismatch) and info.get("asr"):
                            self.qa.addWidget(
                                text("识别文本　" + info["asr"], 12, MUTE, wrap=True)
                            )
        run = button("制作并检查本章", "play", "secondary")
        run.clicked.connect(lambda: self.start("本章"))
        self.qa.addWidget(run)
        self.qa.addStretch()

    def info(self):
        form = Form(self, "项目信息")
        form.entry("title", "书名", self.project["title"])
        form.entry("author", "作者", self.project["author"])
        form.body.addWidget(
            text(
                "更改书名或作者会生成独立制作版本，已有成品仍留在原目录。",
                12,
                MUTE,
                wrap=True,
            )
        )
        form.ok()
        if form.exec():
            self.project.update(form.values())
            self.project["title"] = clean_title(self.project["title"])
            self.select(self.project)

    def new_book(self):
        value, ok = QInputDialog.getText(self, "新建项目", "书名")
        if ok and value.strip():
            project = self.lib.create(value, [dict(title="第一章", text="")])
            self.select(project)
            self.editor.setFocus()

    def new_chapter(self):
        if self.runner.active:
            self.notify("请在任务结束后调整章节结构")
            return
        title, ok = QInputDialog.getText(self, "新增章节", "章节标题")
        if ok and title.strip():
            chs = self.project["chapters"]
            chs.append(dict(title=clean_title(title), text=""))
            self.query.clear()
            self.show_chapter(len(chs) - 1)
            self.book_count()
            self.editor.setFocus()

    def chapter_menu(self):
        menu = QMenu(self)
        menu.addAction("重命名本章", self.rename)
        menu.addAction("在末尾新增章节", self.new_chapter)
        for delta, title in [(-1, "上移一章"), (1, "下移一章")]:
            a = menu.addAction(
                title, lambda checked=False, d=delta: self.move_chapter(d)
            )
            a.setEnabled(
                not self.runner.active
                and 0 <= self.index + delta < len(self.project["chapters"])
            )
        menu.addSeparator()
        menu.addAction(
            "打开项目目录", lambda: show_folder(self.lib.folder(self.project))
        )
        self.popup(menu, self.more)

    def move_chapter(self, delta):
        chs = self.project["chapters"]
        i = self.index
        chs.insert(i + delta, chs.pop(i))
        self.show_chapter(i + delta)

    def rename(self):
        name, ok = QInputDialog.getText(
            self, "重命名章节", "章节标题", text=self.heading.text()
        )
        if ok and name.strip():
            self.project["chapters"][self.index]["title"] = clean_title(name)
            self.show_chapter(self.index)

    def popup(self, menu, anchor):
        menu.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))
        menu.deleteLater()

    def book_menu(self):
        menu = QMenu(self)
        for p in self.lib.projects.values():
            menu.addAction(
                p["title"], lambda checked=False, project=p: self.select(project)
            )
        menu.addSeparator()
        menu.addAction("新建项目", self.new_book)
        menu.addAction("打开书库", lambda: self.navigate(1))
        self.popup(menu, self.current)

    def library_cards(self):
        clear(self.shelf)
        for p in reversed(self.lib.projects.values()):
            card = panel("card")
            row = layout(card, True, 17, 17)
            row.addWidget(Cover(p["title"], 53))
            info = layout(gap=6)
            info.addWidget(text(p["title"], 17, weight=600, wrap=True))
            v = self.lib.voices.get(p["voice"])
            info.addWidget(
                text(
                    f"{len(p['chapters'])} 章    ·    "
                    + (v.name if v else "缺少声线")
                    + f"    ·    {p['tempo']:.2f}×",
                    13,
                    MUTE,
                )
            )
            row.addLayout(info, 1)
            open_book = button("打开", "arrow", "secondary")
            open_book.clicked.connect(lambda _, data=p: self.select(data))
            row.addWidget(open_book)
            self.shelf.addWidget(card)
        self.shelf.addStretch()

    def voice_cards(self):
        clear(self.cards)
        for v in self.lib.voices.values():
            card = panel("card")
            row = layout(card, True, 21, 19)
            row.addWidget(Avatar(v.id, 55))
            info = layout(gap=6)
            sub = layout(horizontal=True, gap=12)
            sub.addWidget(text(v.name, 18, weight=600))
            sub.addWidget(
                text(
                    "仅本机 · 不公开"
                    if v.private
                    else f"合成{v.gender}声   ·   {v.f0:.0f} Hz",
                    12,
                    ACCENT,
                )
            )
            sub.addStretch()
            info.addLayout(sub)
            info.addWidget(text(v.description, 13, MUTE, wrap=True))
            row.addLayout(info, 1)
            listen = button("试听", "play", "secondary")
            listen.clicked.connect(lambda _, voice=v: self.preview(voice))
            row.addWidget(listen)
            active = v.id == self.project["voice"]
            choose = button(
                "已选用" if active else "选用",
                "check" if active else "mic",
                "primary" if active else "secondary",
            )
            choose.setFixedWidth(110)
            choose.clicked.connect(lambda _, k=v.id: self.choose_voice(k))
            row.addWidget(choose)
            self.cards.addWidget(card)
        self.cards.addStretch()

    def add_voice(self):
        if new_voice(self, self.lib):
            self.voice_cards()
            self.voice_controls()

    def settings(self):
        if self.runner.active:
            self.notify("制作过程中已锁定引擎设置")
            return
        if Settings(self, self.lib).exec():
            self.refresh()
            self.notify("已保存本机设置")

    def import_menu(self):
        menu = QMenu(self)
        menu.addAction("导入文档或章节 JSON", self.import_file)
        menu.addAction(
            "导入多章文件夹",
            lambda: self.import_path(
                QFileDialog.getExistingDirectory(self, "选择书稿文件夹")
            ),
        )
        menu.addAction("新建空白项目", self.new_book)
        self.popup(menu, self.openbtn)

    def import_file(self):
        path = QFileDialog.getOpenFileName(
            self,
            "导入书稿",
            "",
            "文档 (*.txt *.md *.markdown *.docx *.pdf *.epub *.json)",
        )[0]
        self.import_path(path)

    def import_path(self, path):
        if self.importing or not path:
            return
        self.importing = True
        self.openbtn.setEnabled(False)
        self.notify("正在本地读取文档…")
        job = Importer(Path(path))
        job.events.finished.connect(self.imported)
        QThreadPool.globalInstance().start(job)

    def imported(self, result, error):
        self.openbtn.setEnabled(True)
        self.importing = False
        if error:
            self.notify("未导入 · " + error)
            return
        title, chs = result
        self.select(self.lib.create(title, chs))
        self.notify(f"已导入 {len(chs)} 章。原文件保持不变。")

    def dragEnterEvent(self, e):
        urls = e.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.import_path(e.mimeData().urls()[0].toLocalFile())

    def export_audio(self):
        self.commit()
        if not self.audio:
            self.notify("当前版本没有通过质检的成品。请先开始制作。")
            return
        count = len(self.audio)
        msg = f"可导出 {count} / {len(self.project['chapters'])} 章，未通过质检的章节会跳过。"
        if self.voice and self.voice.private:
            msg += "\n\n本机私人声线仅限私用，请勿对外发布。"
        if QMessageBox.question(self, "确认本地导出", msg) != QMessageBox.Yes:
            return
        target = QFileDialog.getExistingDirectory(self, "选择保存目录")
        if target:
            try:
                folder = Path(target) / (
                    self.project["title"]
                    + "_"
                    + datetime.now().strftime("%Y%m%d-%H%M%S")
                )
                folder.mkdir()
                for f in self.audio.values():
                    shutil.copy2(f, folder / f.name)
                self.notify(f"已导出 {count} 章")
                show_folder(folder)
            except OSError as exc:
                self.notify("导出中断 · " + str(exc))

    def start_menu(self):
        if self.runner.active:
            self.navigate(3)
            return
        menu = QMenu(self)
        menu.addAction("制作本章    Ctrl+Enter", lambda: self.start("本章"))
        menu.addAction("制作全书 / 断点续跑", lambda: self.start("全书"))
        menu.addSeparator()
        menu.addAction("只做分段与读音审计", lambda: self.start("校音"))
        self.popup(menu, self.startbtn)

    def start(self, mode, jid=None):
        if self.runner.active:
            self.navigate(3)
            return
        self.commit()
        issues = self.lib.problems(self.project, mode != "校音")
        if issues:
            self.notify(" · ".join(issues))
            if any("Python" in i or "模型" in i or "FFmpeg" in i for i in issues):
                self.settings()
            return
        selected = (
            [self.index + 1]
            if mode in ("本章", "重录")
            else list(range(1, len(self.project["chapters"]) + 1))
        )
        if (
            mode == "重录"
            and QMessageBox.question(
                self,
                "重新合成此段",
                "新录音成功后会替换该段，并重新质检与组装本章。继续吗？",
            )
            != QMessageBox.Yes
        ):
            return
        self.transport.release()
        if self.voice:
            self.preview(self.voice, False)
        self.log.clear()
        self.job_title.setText(
            f"{self.project['title']}    /    {mode}    ·    {len(selected)} 章"
        )
        self.cancel.show()
        self.startbtn.setText("  制作中")
        self.phase = "准备"
        self.job_meter.setRange(0, 0)
        self.job_status.setText("正在准备…")
        try:
            self.runner.run(copy.deepcopy(self.project), mode, selected, jid)
        except (OSError, ValueError, KeyError) as exc:
            self.runner.active = False
            self.finished(False, str(exc))
            return
        self.navigate(3)
        self.ticker.start()

    def staged(self, name):
        self.phase = name
        self.job_status.setText("正在执行 · " + name)

    def log_output(self, data):
        self.log.moveCursor(QTextCursor.End)
        self.log.insertPlainText(data.replace("\r\n", "\n").replace("\r", "\n"))
        self.log.ensureCursorVisible()

    def history_rows(self):
        clear(self.history)
        jobs = list(lines(self.lib.home / "jobs.jsonl"))
        for row in jobs[-60:][::-1]:
            label = datetime.fromtimestamp(row["time"]).strftime("%m-%d  %H:%M")
            detail = layout(horizontal=True, gap=22)
            detail.addWidget(text(label, 12, MUTE))
            detail.addWidget(
                text(row["title"] + "   /   " + row["mode"], 13, INK, wrap=True), 1
            )
            detail.addWidget(
                text(
                    "已启动" if row["status"] == "运行中" else row["status"],
                    12,
                    MUTE,
                    wrap=True,
                )
            )
            folder = self.lib.home / "projects" / row["project"] / "runs" / row["run"]
            open_run = button("", "folder", tip="打开本次制作目录")
            open_run.clicked.connect(lambda _, d=folder: show_folder(d))
            detail.addWidget(open_run)
            self.history.addLayout(detail)
        if not jobs:
            self.history.addWidget(text("尚无任务", 13, MUTE))
        self.history.addStretch()

    def stop(self):
        if (
            QMessageBox.question(
                self,
                "停止制作",
                "将停止当前处理。已经写入的完整分段可在下次制作时复用。",
            )
            == QMessageBox.Yes
        ):
            self.runner.stop()

    def finished(self, ok, msg):
        self.ticker.stop()
        self.cancel.hide()
        self.startbtn.setText("  开始制作")
        self.job_status.setText(
            msg if ok else msg + "   ·   可在修正后重新制作，已完成的片段将被复用"
        )
        self.job_meter.setRange(0, 100)
        self.job_meter.setValue(100 if ok else 0)
        self.refresh()
        self.history_rows()
        if ok and self.runner.job and self.runner.root == self.run_dir:
            if self.runner.job["mode"] == "校音":
                self.navigate(0)
                self.tab(1)
            elif self.index + 1 in self.audio:
                self.listen_chapter(False)
        self.notify(msg)

    def closeEvent(self, e):
        if self.runner.active:
            e.ignore()
            self.navigate(3)
            self.stop()
            return
        self.commit()
        self.transport.release()
        super().closeEvent(e)
