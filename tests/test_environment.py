"""Desktop onboarding is offline until the user chooses installation or production."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QPushButton

from folio.core import read
from folio.design import setup
from folio.dialogs import Settings
from folio.environment import install_summary, prepare
from folio.studio import Studio


def report(**missing):
    return dict(updates={}, missing=missing, suggestions={}, details={})


class SetupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        setup(cls.app)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.w = Studio(self.root)
        self.env = self.w.environment
        self.addCleanup(self.w.close)

    def wait(self):
        if self.env.job:
            loop = QEventLoop()
            self.env.finished.connect(loop.quit)
            timer = QTimer(loop, singleShot=True, interval=5000)
            timer.timeout.connect(loop.quit)
            timer.start()
            loop.exec()
            self.env.finished.disconnect(loop.quit)
            self.assertIsNone(self.env.job, "environment check timed out")

    def test_startup_is_silent_and_does_not_replace_book_defaults(self):
        result = report()
        result["updates"] = {
            "python": "picked",
            "default_voice": "ignore",
            "last": "ignore",
        }
        lib = self.w.lib
        lib.configure(default_tempo=0.82, default_voice="qinghe")
        before = dict(lib.prefs)
        with (
            patch("folio.environment.discover", return_value=result),
            patch("folio.environment.verify_runtime") as verify,
            patch("folio.environment.install_runtime") as install,
            patch("folio.environment.install_models") as models,
        ):
            self.assertTrue(self.env.start())
            self.wait()
            for mock in (verify, install, models):
                mock.assert_not_called()
        self.assertEqual(read(lib.settings_file), {**before, "python": "picked"})
        self.assertIn("已识别", self.w.envbtn.text())

    def test_do_not_race_manual_settings_or_busy_production(self):
        self.w.launching = True
        self.assertFalse(self.env.start())
        self.w.launching = False
        result = report()
        result["updates"]["ffmpeg"] = "candidate"
        with patch("folio.environment.discover", return_value=result):
            self.env.start()
            self.w.lib.configure(ffmpeg="chosen")
            self.wait()
        self.assertEqual(self.w.lib.prefs["ffmpeg"], "chosen")
        self.assertTrue(self.env.error)

    def test_first_production_joins_startup_and_verifies_only_once(self):
        with (
            patch("folio.environment.discover", side_effect=lambda *a: report()),
            patch("folio.environment.verify_runtime", return_value={}) as verify,
            patch.object(self.w.lib, "problems", return_value=[]),
            patch.object(self.w.runner, "run") as run,
        ):
            self.env.start()
            self.w.start("本章")
            run.assert_called_once()
            self.assertTrue(self.env.check(self.w))
            verify.assert_called_once()
            self.assertTrue(self.w.isEnabled())

    def test_cancel_during_verification_does_not_launch(self):
        def probe(home, prefs, progress, cancelled):
            limit = time.monotonic() + 3
            while not cancelled() and time.monotonic() < limit:
                time.sleep(0.02)
            return {}

        clicked = []

        def stop():
            for d in self.w.findChildren(QDialog):
                if d.isVisible() and d.windowTitle() == "准备制作":
                    btn = d.findChild(QPushButton)
                    clicked.append(btn.isEnabled())
                    btn.click()

        with (
            patch("folio.environment.discover", return_value=report()),
            patch("folio.environment.verify_runtime", side_effect=probe),
        ):
            QTimer.singleShot(700, stop)
            self.assertIsNone(self.env.check(self.w))
            self.assertEqual(clicked, [True])
            self.assertIsNone(self.env.verified)
            self.assertTrue(self.w.isEnabled())

    def test_missing_opens_guidance_only_for_render(self):
        with (
            patch(
                "folio.environment.discover", return_value=report(model="找不到权重")
            ),
            patch.object(self.w, "settings", return_value=False) as settings,
            patch.object(self.w.runner, "run") as run,
        ):
            self.w.start("本章")
            settings.assert_called_once_with(resume=True)
            run.assert_not_called()
            self.w.start("校音")
            run.assert_called_once()
            self.assertEqual(run.call_args.args[1], "校音")

    def test_selective_install_does_not_overwrite_unrelated_settings(self):
        message = install_summary(self.root, {"model", "asr_model"}, set())
        self.assertIn("8.05 GB", message)
        self.assertNotIn("PyTorch", message)
        with (
            patch("folio.environment.discover", return_value=report()),
            patch(
                "folio.environment.install_models",
                return_value={"asr_model": "whisper"},
            ) as models,
            patch(
                "folio.environment.install_runtime", return_value={"ffmpeg": "encoder"}
            ) as tools,
        ):
            data = prepare(
                self.root, {}, "install", {"ffmpeg", "asr_model"}, print, lambda: False
            )
        self.assertEqual(data["updates"], {"ffmpeg": "encoder", "asr_model": "whisper"})
        self.assertEqual(models.call_args.args[1], {"asr_model"})
        self.assertEqual(tools.call_args.args[1], {"ffmpeg"})

    def test_download_requires_explicit_confirmation(self):
        self.env.report = report(model="missing")
        form = Settings(self.w, self.w.lib)
        self.addCleanup(form.close)
        self.assertFalse(form.install_btn.isHidden())
        self.assertTrue(form.advanced.isHidden())
        with (
            patch.object(QMessageBox, "exec", return_value=0),
            patch.object(self.env, "start") as start,
        ):
            form.install_btn.click()
            start.assert_not_called()

    def test_background_install_keeps_working_after_dialog_closes(self):
        self.env.report = report(ffmpeg="missing")
        form = Settings(self.w, self.w.lib)
        gate = threading.Event()

        def install(*args):
            gate.wait(2)
            return {"ffmpeg": "tool"}

        with (
            patch("folio.environment.discover", return_value=report()),
            patch("folio.environment.install_runtime", side_effect=install),
        ):
            self.assertTrue(self.env.start("install", {"ffmpeg"}))
            self.assertEqual(form.back.text(), "后台继续")
            form.reject()
            form.deleteLater()
            self.app.processEvents()
            gate.set()
            self.wait()
        self.assertTrue(self.env.ready)
        self.assertEqual(self.w.lib.prefs["ffmpeg"], "tool")

    def test_cancelled_install_does_not_commit_partial_paths(self):
        before = dict(self.w.lib.prefs)
        with (
            patch("folio.environment.install_runtime", return_value={"ffmpeg": "temp"}),
            patch("folio.environment.install_models", side_effect=InterruptedError),
        ):
            self.env.start("install", {"ffmpeg", "model"})
            self.wait()
        self.assertEqual(before, self.w.lib.prefs)
        self.assertIn("停止", self.env.error)

    def test_suggested_replacement_remains_pending_until_saved(self):
        self.env.report = report(model="stale")
        self.env.report["suggestions"]["model"] = str(self.root)
        form = Settings(self.w, self.w.lib)
        self.assertTrue(form.install_btn.isHidden())
        form.repair_btn.click()
        self.assertEqual(form.values()["model"], str(self.root))
        form.reject()
        self.assertEqual(self.w.lib.prefs["model"], "")
