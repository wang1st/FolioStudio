"""Run EPUB picker interaction checks on synthetic text only."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPlainTextEdit, QPushButton

from folio.design import setup
from folio.import_dialog import ImportDialog


class PickerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        setup(cls.app)

    def setUp(self):
        self.rows = [
            dict(title="目录", text="第一章"),
            dict(title="落日", text="落日。\n\n晚霞。"),
            dict(title="远山", text="远山近水。"),
            dict(title="书后", text="（1998年）□"),
        ]
        meta = dict(
            author="佚名",
            selected=[False, True, True, False],
            kinds=["目录", "正文", "正文", "后记"],
            omitted={"图注": 3},
        )
        self.dialog = ImportDialog(None, "山海", self.rows, meta)
        self.dialog.resize(710, 500)
        self.dialog.show()
        self.app.processEvents()
        self.addCleanup(self.dialog.close)

    def test_suggested_rows_and_scope(self):
        d = self.dialog
        self.assertEqual(d.selection(), ("山海", self.rows[1:3], "佚名", False))
        self.assertIn("11 字", d.summary.text())
        self.assertEqual(d.preview.toPlainText(), self.rows[1]["text"])
        buttons = {b.text().strip(): b for b in d.findChildren(QPushButton)}
        buttons["全选"].click()
        self.assertEqual(d.selection()[1], self.rows)
        buttons["清空"].click()
        self.assertFalse(d.confirm.isEnabled())
        d.body_only.click()
        self.assertTrue(d.confirm.isEnabled())
        d.title.setText("  ")
        self.assertFalse(d.confirm.isEnabled())

    def test_order_keyboard_and_history_option(self):
        d = self.dialog
        d.listing.setCurrentItem(d.listing.topLevelItem(3))
        QTest.keyClick(d.listing, Qt.Key_Space)
        self.assertEqual(d.preview.toPlainText(), self.rows[3]["text"])
        d.title.setText("  海  ")
        d.author.setText(" 甲 ")
        d.history.click()
        self.assertEqual(d.selection(), ("海", self.rows[1:], "甲", True))
        self.assertEqual(self.rows[3]["text"], "（1998年）□")
        d.confirm.click()
        self.assertEqual(d.result(), d.DialogCode.Accepted)

    def test_full_preview_does_not_change_selection(self):
        d = self.dialog
        snapshots = []

        def close_popup():
            popup = self.app.activeModalWidget()
            if popup is not None:
                snapshots.append(popup.findChild(QPlainTextEdit).toPlainText())
                popup.reject()

        QTimer.singleShot(0, close_popup)
        d.listing.itemDoubleClicked.emit(d.listing.topLevelItem(0), 0)
        self.assertEqual(snapshots, [self.rows[0]["text"]])
        self.assertEqual(d.selection()[1], self.rows[1:3])
