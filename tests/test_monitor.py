"""Follow the same batch across two independent windows."""

import os
import tempfile
import shutil
import subprocess
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtTest import QTest
from PySide6.QtCore import QEventLoop, QTimer
from folio.runner import Runner

from folio.batch import acquire
from folio.core import Library, save, read
from folio.design import setup
from folio.dialogs import Settings
from folio.monitor import request_stop, stage
from folio.reading import narration_text
from folio.studio import Studio


class MonitorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        setup(cls.app)

    def test_production_phases(self):
        job = dict(active=True, current=1, stage="复核")
        for sample, expected in [
            (
                "[9/12] 01_000_00001 f0 80 -> 90 takes=1\n  01_000_00002 k=0",
                "音高重录 9/12 段",
            ),
            ("[20/30] 01_000_00019 elapsed=1m flagged=0", "语音识别核对 20/30 段"),
            ("parts=30 level_median=0.1 book_rate=3.0", "组装章节与写入标签"),
        ]:
            self.assertEqual(stage(job, sample), expected)
            self.assertEqual(stage(dict(job, active=False), sample), "复核")

    def test_follow_and_pause(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            lib = Library(home)
            p = next(iter(lib.projects.values()))
            run = lib.prepare(p)
            save(
                run / "build/chapters.json",
                [{"index": 1, "sections": [{"items": [{}, {}]}]}],
            )
            save(run / "output/parts/01_000_00000.wav", "mock")
            save(
                run / "output/manifest.jsonl",
                '{"id":"01_000_00000","chapter":1}' + "\n",
            )
            save(run / "session.log", "[1/2] mock rtf=1.00")
            job = dict(
                active=True,
                project=p["id"],
                id="4" * 32,
                current=1,
                run=run.name,
                started=time.time(),
                failed=[],
            )
            save(home / "production.json", job)
            with acquire(home):
                for i in range(2):
                    w = Studio(home)
                    w.show()
                    self.app.processEvents()
                    self.assertTrue(w.editor.isReadOnly())
                    self.assertFalse(w.voice_picker.isEnabled())
                    w.start("全书")
                    self.assertEqual(w.pages.currentIndex(), 3)
                    self.assertTrue(w.report.isVisible())
                    self.assertEqual(w.report.topLevelItem(0).text(2), "1 / 2")
                    self.assertEqual(w.job_meter.value(), 1)
                    self.assertIn("语音合成", w.job_status.text())
                    w.detail_btn.click()
                    self.assertTrue(w.log.isVisible())
                    w.detail_btn.click()
                    self.assertTrue(w.report.isVisible())
                    self.assertFalse(request_stop(home, dict(job, id="a" * 32)))
                    self.assertFalse(list(home.glob("stop-*")))
                    if i == 1:
                        with patch.object(
                            QMessageBox, "question", return_value=QMessageBox.Yes
                        ):
                            w.stop()
                        self.assertTrue((home / ("stop-" + job["id"])).is_file())
                        save(
                            home / "production.json",
                            dict(job, active=False, stage="已暂停"),
                        )
                        w.refresh()
                        self.assertFalse(w.editor.isReadOnly())
                        self.assertTrue(w.voice_picker.isEnabled())
                        self.assertFalse(w.ticker.isActive())
                        self.assertIn("已暂停", w.job_status.text())
                    w.close()
                    self.app.processEvents()

    @unittest.skipUnless(shutil.which("ffmpeg"), "requires FFmpeg")
    def test_single_chapter_decoder(self):
        with tempfile.TemporaryDirectory() as d:
            lib = Library(Path(d))
            run = lib.prepare(next(iter(lib.projects.values())))
            save(
                run / "output/qa_summary.json",
                dict(chapters=[dict(chapter=1, n=1, flagged=0)]),
            )
            save(run / "build/chapters.json", [{"sections": [{"items": [{}]}]}])
            mp3 = run / "audio/01_check.mp3"
            mp3.parent.mkdir()
            mp3.write_bytes(b"bad")
            for valid in (False, True):
                if valid:
                    subprocess.run(
                        [
                            shutil.which("ffmpeg"),
                            "-v",
                            "error",
                            "-nostdin",
                            "-y",
                            "-f",
                            "lavfi",
                            "-i",
                            "sine=frequency=300:duration=0.25",
                            "-ar",
                            "48000",
                            "-b:a",
                            "320k",
                            str(mp3),
                        ],
                        check=True,
                    )
                worker = Runner(lib)
                worker.root = run
                worker.active = True
                worker.cancelled = False
                worker.job = dict(mode="本章", chapters=[1])
                worker.checked = {}
                worker.steps = [("decode", 1)]
                results = []
                loop = QEventLoop()
                worker.done.connect(lambda ok, msg: (results.append(ok), loop.quit()))
                timeout = QTimer(singleShot=True)
                timeout.timeout.connect(loop.quit)
                timeout.start(10000)
                worker._advance()
                if not results:
                    loop.exec()
                timeout.stop()
                self.assertEqual(results, [valid])
                self.assertEqual((run / "verified.json").is_file(), valid)

    def test_inspection_is_read_only(self):
        with tempfile.TemporaryDirectory() as d:
            lib = Library(Path(d))
            dlg = Settings(None, lib)
            dlg.inspect_only()
            self.assertTrue(dlg.fields["model"].isReadOnly())
            self.assertFalse(dlg.device.isEnabled())
            self.assertFalse(dlg.default_voice.isEnabled())
            dlg.fields["model"].setText("test")
            dlg.accept()
            self.assertFalse(lib.prefs["model"])
            dlg.close()

    def test_autosave_updates_pronunciation(self):
        with tempfile.TemporaryDirectory() as d:
            w = Studio(Path(d))
            w.editor.setPlainText("有一天，孩子长大了。")
            QTest.qWait(750)
            self.assertIn("{zhang3}", w.preview_text)
            self.assertEqual(
                read(w.lib.folder(w.project) / "project.json")["chapters"][0]["text"],
                w.editor.toPlainText(),
            )
            w.close()

    def test_reading_does_not_change_source(self):
        source = "公元前221年。\n\n1. 史料\n\n□　残文"
        self.assertEqual(narration_text({}, source), source)
        self.assertEqual(
            narration_text({"reading_profile": "history-v1"}, source),
            "公元前二二一年。一、史料。方框，残文。",
        )
        self.assertEqual(
            narration_text({"reading_profile": "history-v1"}, "钅咸虎。"), "鍼虎。"
        )
        self.assertEqual(narration_text({}, "钅咸虎。"), "钅咸虎。")
