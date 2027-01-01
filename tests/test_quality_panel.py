"""Use a temporary project and fake audio transport. No speech engine required."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QMessageBox, QPushButton
from folio.batch import acquire
from folio.core import save, lines
from folio.design import setup
from folio.studio import Studio
from folio.preview import listen_candidates


class QualityPanel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        setup(cls.app)

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.w = Studio(Path(tmp.name))
        self.addCleanup(self.w.close)
        self.w.show()
        self.folder = self.w.run_dir / "output"
        self.path = self.folder / "parts" / "01_000_00000.wav"
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b"fixture")
        self.log = self.folder / "qa.jsonl"
        self.journal = self.folder / "listened.jsonl"
        self.row = dict(
            id=self.path.stem,
            chapter=1,
            flags=["ratio"],
            asr="离原甲",
            qa_key="fixture",
            cov=1,
            tail_hit=True,
            ratio=0.33,
            dur=2.1,
        )

    def populate(self, rows, source="梨园，甲。"):
        save(
            self.folder.parent / "build" / "chapters.json",
            [
                {
                    "index": 1,
                    "sections": [
                        {
                            "items": [
                                {"text": source if i == 0 else f"片段{i + 1}"}
                                for i in range(len(rows))
                            ]
                        }
                    ],
                }
            ],
        )
        save(
            self.log,
            "".join(
                json.dumps(dict(r, id=f"01_000_{i:05d}")) + "\n"
                for i, r in enumerate(rows)
            ),
        )
        self.w.tab(2)
        self.app.processEvents()

    def controls(self):
        self.app.processEvents()
        return {
            b.text().strip() or b.toolTip(): b
            for b in self.w.qa_area.findChildren(QPushButton)
            if not b.isHidden()
        }

    def labels(self):
        self.app.processEvents()
        return "\n".join(
            label.text()
            for label in self.w.qa_area.findChildren(QLabel)
            if not label.isHidden()
        )

    def play(self):
        def fake_load(path, *args):
            self.w.transport.path = path

        with patch.object(self.w.transport, "load", side_effect=fake_load):
            self.controls()["试听片段"].click()
        return self.controls()["确认同音"]

    def test_page_and_filter_keep_source_order(self):
        ready = dict(self.row, flags=[], ratio=0.98)
        done = dict(
            ready, reviewed=dict(reason="已听辨", listened=True), raw_flags=["ratio"]
        )
        self.populate([self.row, ready, dict(ready, ratio=0.75), done] + [ready] * 196)
        self.assertIn("梨园", self.labels())
        self.assertNotIn("片段2", self.labels())
        self.controls()["已复听 1"].click()
        self.assertIn("已听辨", self.labels())
        self.assertIn("原报警 相似度异常", self.labels())
        self.controls()["低相似 2"].click()
        self.assertLess(self.labels().index("梨园"), self.labels().index("片段3"))
        self.controls()["全部 200"].click()
        self.assertIn("片段12", self.labels())
        self.assertNotIn("片段13", self.labels())
        self.controls()["下一页"].click()
        self.assertIn("片段13", self.labels())
        self.assertNotIn("片段12", self.labels())

    def test_find_an_unflagged_name_by_text_or_transcript(self):
        self.w.listen_chars = {"傒": 1}
        self.populate([self.row, dict(self.row, flags=[], ratio=0.98, asr="子贼")])
        box = self.w.qa_area.findChild(QLineEdit)
        self.assertIn("抽听选字", self.controls())
        box.setText("子贼")
        self.assertIn("全部 1", self.controls())
        self.assertIn("片段2", self.labels())
        self.assertNotIn("梨园", self.labels())
        box.setText("梨园")
        self.assertIn("异常 1", self.controls())
        self.assertIn("梨园", self.labels())
        box.clear()
        self.assertIn("全部 2", self.controls())

    def test_unknown_han_hint_only_uses_the_spoken_copy(self):
        model = self.folder / "model"
        sample = "子傒、子傒。{zi3}{xi1}。㐀𠮷"
        self.assertFalse(listen_candidates(model, sample))
        save(model / "tokenizer.json", {"model": {"vocab": {"子": 1, "㐀": 2}}})
        self.assertEqual(listen_candidates(model, sample), {"傒": 2, "𠮷": 1})
        save(model / "tokenizer.json", "bad")
        self.assertFalse(listen_candidates(model, sample))

    def test_locate_character_wraps_without_editing(self):
        self.w.editor.setPlainText("序文。子傒和子异。")
        self.w.locate_character("傒")
        self.assertEqual(self.w.editor.textCursor().selectedText(), "傒")
        self.assertEqual(self.w.editor.toPlainText(), "序文。子傒和子异。")

    def test_transcript_additions_prompt_listening_without_changing_the_gate(self):
        self.populate([dict(self.row, asr="梨园甲谢谢大家", ratio=0.93, flags=[])])
        self.assertIn("转写末尾可能多出一句", self.labels())
        self.assertIn("异常 0", self.controls())
        self.populate([dict(self.row, asr="谢谢大家", flags=[])], "谢谢大家！")
        self.assertNotIn("转写末尾可能多出一句", self.labels())

    def test_acknowledgement_is_pending_only(self):
        self.populate([self.row])
        raw = self.log.read_bytes()
        self.assertFalse(self.controls()["确认同音"].isEnabled())
        confirm = self.play()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            confirm.click()
        self.assertFalse(self.journal.exists())
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            confirm.click()
        (review,) = list(lines(self.journal))
        self.assertTrue(review["listened"])
        self.assertTrue(review["reason"])
        self.assertEqual(review["text"], "梨园，甲。")
        for key in ["id", "asr", "qa_key"]:
            self.assertEqual(review[key], self.row[key])
        self.assertEqual(raw, self.log.read_bytes())
        self.assertFalse((self.w.run_dir / "verified.json").exists())
        self.w.tab(2)
        self.assertIn("待重新质检", self.labels())
        self.assertNotIn("确认同音", self.controls())

    def test_chapter_pitch_and_narrow_filter_bar(self):
        self.w.resize(1080, 710)
        save(self.folder / "f0fix.json", dict(chapters=[2], target=201))
        self.populate([self.row] * 200)
        self.assertNotIn("音高基准", self.labels())
        self.assertLessEqual(
            self.w.qa_area.widget().width(), self.w.qa_area.viewport().width()
        )
        save(self.folder / "f0fix.json", dict(chapters=[1], target=111))
        self.w.tab(2)
        self.assertIn("111 Hz", self.labels())
        save(self.folder / "f0fix-01.json", dict(chapters=[1], target=112))
        self.w.tab(2)
        self.assertIn("112 Hz", self.labels())
        self.assertNotIn("111 Hz", self.labels())

    def test_ineligible_alerts(self):
        for changed in [
            dict(flags=["ratio", "coverage"]),
            dict(asr="离原"),
            dict(cov=0.7),
            dict(tail_hit=False),
            dict(qa_key=None),
        ]:
            self.populate([dict(self.row, **changed)])
            self.assertNotIn("确认同音", self.controls())
        for size in (1, 13):
            self.populate([dict(self.row, asr="里" * size)], "李" * size)
            self.assertNotIn("确认同音", self.controls())

    def test_busy_or_changed_clip_fails_closed(self):
        self.populate([self.row])
        confirm = self.play()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            with acquire(self.w.lib.home):
                confirm.click()
            self.assertFalse(self.journal.exists())
            self.w.launching = True
            confirm.click()
            self.w.launching = False
            self.assertFalse(self.journal.exists())
            self.path.write_bytes(b"new")
            confirm.click()
            self.assertFalse(self.journal.exists())
            confirm = self.play()
            with self.log.open("a", encoding="utf-8") as f:
                f.write(json.dumps(dict(self.row, qa_key="new-key")) + "\n")
            confirm.click()
            self.assertFalse(self.journal.exists())
