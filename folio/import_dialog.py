"""Select EPUB chapters without changing the manuscript or spine order."""

from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHeaderView,
    QLineEdit,
    QPlainTextEdit,
    QSizePolicy,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
)

from .design import ACCENT, MUTE, button, layout, line, panel, text


def _reader():
    view = QPlainTextEdit()
    view.setAccessibleName("原文预览")
    view.setReadOnly(True)
    view.setStyleSheet(
        "QPlainTextEdit {border:none;background:transparent;color:#dde3e9;"
        "font-size:15px;padding:3px;}"
    )
    return view


class ImportDialog(QDialog):
    def __init__(self, parent, title, rows, meta):
        super().__init__(parent)
        self.setWindowTitle("导入书稿 · 选择章节")
        self.setMinimumSize(680, 480)
        area = self.screen().availableGeometry()
        self.resize(min(1020, area.width() - 60), min(710, area.height() - 85))
        self.setStyleSheet("""
            QDialog QTreeWidget::indicator:unchecked, QDialog QCheckBox::indicator:unchecked {
                width:13px;height:13px;border-radius:3px;
                background:#191f24;border:1px solid #6b7985;
            }
            QDialog QCheckBox {spacing:8px;}
        """)
        self.rows = rows
        self.suggested = meta["selected"]
        self.counts = [sum(len(x) for x in r["text"].split()) for r in rows]

        frame = layout(self, margin=20, gap=12)
        top = layout(horizontal=True, gap=8)
        top.addWidget(text("选择朗读章节", 20, weight=600))
        top.addStretch()
        omitted = meta.get("omitted", {})
        hints = [f"已略过 {v} 处{k}" for k, v in omitted.items() if v]
        note = text("   ·   ".join(hints), 12, MUTE, wrap=True)
        note.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        top.addWidget(note, 1)
        frame.addLayout(top)
        book = layout(horizontal=True, gap=9)
        self.title = QLineEdit(title)
        self.author = QLineEdit(meta.get("author", ""))
        self.author.setPlaceholderText("可选")
        self.title.setAccessibleName("书名")
        self.author.setAccessibleName("作者")
        book.addWidget(text("书名", 13, MUTE))
        book.addWidget(self.title, 3)
        book.addSpacing(6)
        book.addWidget(text("作者", 13, MUTE))
        book.addWidget(self.author, 1)
        frame.addLayout(book)

        panes = QSplitter(Qt.Horizontal)
        panes.setChildrenCollapsible(False)
        panes.setHandleWidth(12)
        panes.setStyleSheet("QSplitter::handle {background:transparent;}")
        frame.addWidget(panes, 1)
        left = panel()
        left.setMinimumWidth(310)
        col = layout(left, margin=(10, 8, 10, 8), gap=6)
        tools = layout(horizontal=True, gap=3)
        self.body_only = button("只选正文", role="secondary")
        self.body_only.clicked.connect(lambda: self._choose(self.suggested))
        tools.addWidget(self.body_only)
        for label, state in [("全选", True), ("清空", False)]:
            control = button(label)
            control.clicked.connect(
                lambda _, pick=state: self._choose([pick] * len(self.rows))
            )
            tools.addWidget(control)
        tools.addStretch()
        col.addLayout(tools)
        self.listing = QTreeWidget()
        self.listing.setAccessibleName("章节列表，空格勾选，双击展开原文")
        self.listing.setRootIsDecorated(False)
        self.listing.setUniformRowHeights(True)
        self.listing.setHeaderLabels(["  章节", "类别", "字数"])
        self.listing.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.listing.setStyleSheet("""
            QTreeWidget {background:transparent;outline:0;font-size:13px;}
            QTreeWidget::item {height:33px;padding:0 4px; border:none;}
            QTreeWidget::item:hover {background:#232d32;}
            QTreeWidget::item:selected {background:#25413c;color:#b1f1e0;}
            QHeaderView::section {background:#191d21;color:#9ba6b4;
                border:none;border-bottom:1px solid #333a42;padding:6px 5px;font-size:12px;}
        """)
        header = self.listing.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for section, width in ((1, 68), (2, 66)):
            header.setSectionResizeMode(section, QHeaderView.Fixed)
            header.resizeSection(section, width)
        self.listing.headerItem().setTextAlignment(2, Qt.AlignRight | Qt.AlignVCenter)
        for i, row in enumerate(rows):
            kind = meta["kinds"][i]
            item = QTreeWidgetItem(
                [f"{i + 1:02d}   {row['title']}", kind, f"{self.counts[i]:,}"]
            )
            item.setToolTip(0, row["title"])
            item.setForeground(1, QColor(ACCENT if kind == "正文" else MUTE))
            item.setForeground(2, QColor(MUTE))
            item.setTextAlignment(2, Qt.AlignRight | Qt.AlignVCenter)
            self.listing.addTopLevelItem(item)
        col.addWidget(self.listing, 1)
        col.addWidget(text("勾选要朗读的章节，双击展开原文。", 12, MUTE))
        panes.addWidget(left)
        right = panel()
        right.setMinimumWidth(210)
        side = layout(right, margin=(14, 15, 12, 10), gap=10)
        self.caption = text("原文预览", 12, ACCENT, 600)
        side.addWidget(self.caption)
        self.heading = text("", 16, weight=600)
        self.heading.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        side.addWidget(self.heading)
        side.addWidget(line())
        self.preview = _reader()
        side.addWidget(self.preview, 1)
        panes.addWidget(right)
        panes.setSizes([545, 423])

        self.history = QCheckBox("按年代读年份，合读短标题与表格")
        frame.addWidget(self.history)
        frame.addWidget(
            text(
                "开启后仅调整合成副本，□ 读作“方框”。原文和原书文件保持不变。",
                12,
                MUTE,
                wrap=True,
            )
        )
        frame.addWidget(line())
        actions = layout(horizontal=True, gap=10)
        self.summary = text("", 14, ACCENT, 500)
        actions.addWidget(self.summary, 1)
        cancel = button("取消")
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        self.confirm = button("导入所选", "upload", "primary")
        self.confirm.clicked.connect(self.accept)
        actions.addWidget(self.confirm)
        frame.addLayout(actions)
        self.listing.currentItemChanged.connect(self._peek)
        self.listing.itemDoubleClicked.connect(self._expand)
        self.listing.itemChanged.connect(self._refresh)
        self.title.textChanged.connect(self._refresh)
        self._choose(self.suggested)
        if rows:
            initial = next((i for i, v in enumerate(self.suggested) if v), 0)
            self.listing.setCurrentItem(self.listing.topLevelItem(initial))
        self.listing.setFocus()

    def _choose(self, flags):
        with QSignalBlocker(self.listing):
            for i, checked in enumerate(flags):
                self.listing.topLevelItem(i).setCheckState(
                    0, Qt.Checked if checked else Qt.Unchecked
                )
        self._refresh()

    def _picked(self):
        return [
            i
            for i in range(len(self.rows))
            if self.listing.topLevelItem(i).checkState(0) == Qt.Checked
        ]

    def _refresh(self):
        picked = self._picked()
        count = sum(self.counts[i] for i in picked)
        self.summary.setText(
            f"已选 {len(picked)} / {len(self.rows)} 章    ·    {count:,} 字"
        )
        self.confirm.setEnabled(bool(picked and self.title.text().strip()))

    def _peek(self, item):
        if item is None:
            return
        i = self.listing.indexOfTopLevelItem(item)
        self.caption.setText(
            f"原文预览    /    {i + 1:02d}    ·    {self.counts[i]:,} 字"
        )
        self.heading.setText(self.rows[i]["title"])
        self.heading.setToolTip(self.rows[i]["title"])
        self.preview.setPlainText(self.rows[i]["text"])

    def _expand(self, item):
        row = self.rows[self.listing.indexOfTopLevelItem(item)]
        popup = QDialog(self)
        popup.setWindowTitle("原文预览")
        popup.resize(min(760, self.width() - 44), self.height() - 46)
        col = layout(popup, margin=18, gap=12)
        label = text(row["title"], 18, weight=600)
        label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        label.setToolTip(row["title"])
        col.addWidget(label)
        col.addWidget(line())
        body = _reader()
        body.setPlainText(row["text"])
        col.addWidget(body, 1)
        back = button("返回目录", "return", "secondary")
        back.clicked.connect(popup.accept)
        col.addWidget(back, 0, Qt.AlignRight)
        popup.exec()
        popup.deleteLater()

    def selection(self):
        return (
            self.title.text().strip(),
            [self.rows[i] for i in self._picked()],
            self.author.text().strip(),
            self.history.isChecked(),
        )
