"""Exercise the real Qt window and isolated data directories without a model."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtTest import QTest
from PySide6.QtCore import Qt

from folio.core import Library, save, certify, exports, read, clean_title
from folio.preview import annotate
from folio.studio import Studio
from folio.design import setup


class ProjectTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.lib = Library(Path(folder.name))
        self.project = next(iter(self.lib.projects.values()))

    def test_version_isolation(self):
        p = self.project
        initial = self.lib.run_folder(p)
        for k, v in (
            ("voice", "mowan"),
            ("tempo", 0.82),
            ("overrides", {"华山": "hua4 shan1"}),
        ):
            self.assertNotEqual(initial, self.lib.run_folder({**p, k: v}))
        p["chapters"][0]["text"] += "\n原文"
        self.assertNotEqual(initial, self.lib.run_folder(p))

    def test_title_length(self):
        self.assertLessEqual(len(clean_title("海" * 100).encode()), 210)
        self.assertNotIn("/", clean_title("../../章"))

    def test_per_book_readings_and_context(self):
        source = "🌊长大，长大衣，重新，看守门员。"
        self.project["overrides"] = {"长大": "zhang3 da4"}
        self.project["pause_before"] = ["长大"]
        copy, hits = annotate(self.lib, self.project, source)
        self.assertEqual(hits[0], (1, "长大", "zhang3 da4"))
        self.assertIn("，{zhang3}{da4}", copy)
        self.assertIn("{chang2}{da4}{yi1}", copy)
        self.assertIn("看守门员", copy)
        self.assertIn("重新", source)
        run = self.lib.prepare(self.project)
        self.assertTrue(read(run / "overrides.json")["rules"][0]["pause_before"])

    def test_offline_and_online_dependencies(self):
        self.assertFalse(self.lib.problems(self.project, False))
        self.assertTrue(self.lib.problems(self.project))
        self.assertEqual(len(self.lib.voices), 4)
        self.assertFalse(any(v.private for v in self.lib.voices.values()))

    def test_incomplete_and_stale_export(self):
        run = self.lib.prepare(self.project)
        save(run / "build" / "chapters.json", [{"sections": [{"items": [{}, {}]}]}])
        audio = run / "audio" / "01_test.mp3"
        audio.parent.mkdir()
        audio.write_bytes(b"test")
        for count, flags in ((1, 0), (2, 1), (2, 0)):
            save(
                run / "output" / "qa_summary.json",
                {"chapters": [dict(chapter=1, n=count, flagged=flags)]},
            )
            if flags or count != 2:
                with self.assertRaises(ValueError):
                    certify(run, [1])
                self.assertFalse(exports(run))
            else:
                certify(run, [1])
                self.assertEqual(exports(run), {1: audio})
        audio.write_bytes(b"modified")
        self.assertFalse(exports(run))


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        setup(cls.app)

    def test_editor_keyboard_and_reopen(self):
        with tempfile.TemporaryDirectory() as d:
            w = Studio(Path(d))
            w.resize(1100, 715)
            w.show()
            w.activateWindow()
            self.app.processEvents()
            try:
                w.editor.setPlainText("🌊长大以后，重新出发。")
                w.editor.setFocus()
                QTest.keyClick(w.editor, Qt.Key_S, Qt.ControlModifier)
                self.app.processEvents()
                self.assertFalse(w.autosave.isActive())
                selections = w.editor.extraSelections()
                self.assertEqual(selections[0].cursor.selectedText(), "长大")
                self.assertIn("{zhang3}", w.preview_text)
                w.choose_voice("qinghe")
                w.move_chapter(1)
                self.assertEqual(w.index, 1)
                w.tab(1)
                w.tab(2)
                w.tab(0)
                for i in [1, 2, 3, 0]:
                    w.navigate(i)
                    self.assertEqual(w.pages.currentIndex(), i)
                w.query.setText("出发")
                w.select(w.lib.create("另一本", [dict(title="开头", text="测试")]))
                self.assertEqual(w.editor.toPlainText(), "测试")
            finally:
                w.close()
                self.app.processEvents()
            restored = next(
                p for p in Library(d).projects.values() if len(p["chapters"]) > 1
            )
            self.assertEqual(restored["chapters"][1]["text"], "🌊长大以后，重新出发。")
            self.assertEqual(restored["voice"], "qinghe")

    def test_duplicate_voice_validation(self):
        from folio.dialogs import new_voice

        with tempfile.TemporaryDirectory() as d:
            w = Studio(Path(d))
            try:
                with (
                    patch("folio.dialogs.Form.exec", side_effect=[1, 0]),
                    patch("folio.dialogs.Form.values", return_value={"name": ""}),
                    patch.object(QMessageBox, "warning") as warning,
                ):
                    new_voice(w, w.lib)
                    warning.assert_called_once()
            finally:
                w.close()
                self.app.processEvents()
