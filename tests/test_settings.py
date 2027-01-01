"""Use isolated settings and locally generated silence. No inference or executables."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QFileDialog, QScrollArea, QMessageBox
from folio.core import Library, save, read, progress, import_options
from folio.design import setup
from folio.dialogs import Settings, ImportPreview


class SettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        setup(cls.app)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.lib = Library(self.root / "工作区")
        self.path = self.root / "preferences.json"

    def voice(self, folder):
        d = self.root / folder
        d.mkdir()
        wav = d / "demo.wav"
        with wave.open(str(wav), "wb") as w:
            w.setparams((1, 2, 8000, 0, "NONE", ""))
            w.writeframes(b"\0" * 32000)
        save(d / "prompt.txt", "仅用于测试")
        return dict(
            id="sample", name="旁白", ref=str(wav), prompt=str(d / "prompt.txt")
        )

    def test_failed_save_keeps_existing_state(self):
        self.lib.configure(default_tempo=0.82)
        previous = self.lib.settings_file.read_bytes()
        with (
            patch("folio.core.save", side_effect=PermissionError),
            self.assertRaises(PermissionError),
        ):
            self.lib.configure(default_tempo=1.05, default_voice="qinghe")
        self.assertEqual(self.lib.default_tempo, 0.82)
        self.assertEqual(self.lib.prefs["default_voice"], "yuanshan")
        self.assertEqual(self.lib.settings_file.read_bytes(), previous)

    def test_invalid_defaults_fall_back_without_changing_books(self):
        self.lib.configure(default_tempo="wrong", default_voice=["missing"])
        project = self.lib.create("本地书", [dict(title="开始", text="测试")])
        self.assertEqual(project["voice"], "yuanshan")
        self.assertEqual(project["tempo"], 0.90)

    def test_selective_import_and_new_project(self):
        existing = self.voice("old")
        candidate = self.voice("other")
        self.lib.prefs.update(last="preserved", local_voices=[existing])
        self.lib.configure()
        before = self.lib.settings_file.read_bytes()
        save(
            self.path,
            dict(
                last="ignored",
                device="cuda",
                default_tempo=1.30,
                hf_home=str(self.root),
                local_voices=[existing, candidate],
                unrelated="ignored",
            ),
        )
        with patch.object(
            QFileDialog, "getOpenFileName", return_value=(str(self.path), "")
        ):
            form = Settings(None, self.lib)
            self.addCleanup(form.close)

            def choose(preview):
                self.assertEqual(len(preview.boxes), 3)
                self.assertEqual(preview.selected(), [])
                for check, key, _ in preview.boxes:
                    check.setChecked(key != "device")
                return 1

            with patch.object(ImportPreview, "exec", choose):
                form.import_settings()
            self.assertEqual(before, self.lib.settings_file.read_bytes())
            self.assertEqual(len(self.lib.voices), 5)
            self.assertEqual(form.default_voice.count(), 6)
            form.default_voice.setCurrentIndex(5)
            form.default_tempo.setValue(0.82)
            form.accept()
        self.assertEqual(form.result(), 1)
        lib = Library(self.lib.home)
        self.assertEqual(lib.prefs["hf_home"], str(self.root))
        self.assertEqual(lib.prefs["device"], "auto")
        self.assertEqual(lib.prefs["last"], "preserved")
        self.assertNotIn("unrelated", lib.prefs)
        self.assertEqual(lib.prefs["local_voices"][0], existing)
        self.assertEqual(len(lib.voices), 6)
        self.assertEqual(next(iter(lib.projects.values()))["voice"], "yuanshan")
        new = lib.create("测试", [dict(title="一", text="第一章")])
        self.assertEqual(lib.voices[new["voice"]].name, "旁白 (2)")
        self.assertEqual(new["tempo"], 0.82)
        self.assertNotEqual(new["voice"], "local-sample")
        self.assertEqual(lib.prefs["default_voice"], new["voice"])
        self.assertTrue(lib.voices[new["voice"]].private)
        self.assertEqual(import_options(self.path, lib.prefs)[0], [("device", "cuda")])

    def test_cancel_or_missing_file_keeps_original_settings(self):
        candidate = self.voice("unchecked")
        save(self.path, dict(local_voices=[candidate]))
        self.lib.configure()
        before = self.lib.settings_file.read_bytes()
        form = Settings(None, self.lib)
        self.addCleanup(form.close)
        with (
            patch.object(
                QFileDialog, "getOpenFileName", return_value=(str(self.path), "")
            ),
            patch.object(ImportPreview, "exec", return_value=0),
        ):
            form.import_settings()
        self.assertFalse(form.pending_voices)
        form.pending_voices.append(candidate)
        Path(candidate["prompt"]).unlink()
        with patch.object(QMessageBox, "warning") as warn:
            form.accept()
            warn.assert_called_once()
        form.reject()
        self.assertEqual(before, self.lib.settings_file.read_bytes())
        self.assertEqual(len(self.lib.voices), 4)

    def test_settings_checks_do_not_execute_paths(self):
        script = self.root / "other.py"
        save(script, "raise AssertionError()")
        bad = dict(
            python=str(script),
            qa_python="//network/share/python.exe",
            ffmpeg="ffmpeg",
            model=str(self.root),
            hf_home="../cache",
            device="invalid",
            asr_model="https://invalid",
            local_voices=[None, {}],
        )
        save(self.path, bad)
        with patch("subprocess.Popen", side_effect=AssertionError):
            options, warnings = import_options(self.path, self.lib.prefs)
        self.assertFalse(options)
        self.assertEqual(len(warnings), 9)
        save(self.path, [])
        with self.assertRaises(ValueError):
            import_options(self.path, self.lib.prefs)

    def test_select_engine_paths_and_prepare(self):
        ffmpeg = self.root / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
        executable = self.root / ("python.exe" if os.name == "nt" else "python3.12")
        for path in (ffmpeg, executable):
            save(path, "not executed")
            path.chmod(0o700)
        save(self.root / "config.json", {})
        settings = dict(
            python=str(executable),
            ffmpeg=str(ffmpeg),
            model=str(self.root),
            hf_home=str(self.root),
        )
        save(self.path, settings)
        options, warnings = import_options(self.path, self.lib.prefs)
        self.assertFalse(warnings)
        self.assertEqual(dict(options), settings)
        self.lib.prefs.update(settings)
        project = next(iter(self.lib.projects.values()))
        revision = self.lib.revision(project)
        run = self.lib.prepare(project)
        cfg = read(run / "book.json")
        self.assertEqual(cfg["ffmpeg"], str(ffmpeg))
        self.assertEqual(cfg["hf_home"], str(self.root))
        self.lib.prefs.update(ffmpeg="ffmpeg", hf_home="cache")
        self.assertEqual(revision, self.lib.revision(project))
        self.assertNotIn("ffmpeg", read(self.lib.prepare(project) / "book.json"))

    def test_progress_uses_directory_entries_and_ignores_duplicates(self):
        out = self.root / "output"
        self.assertEqual(progress(self.root, 2), ([0, 0], {}))
        log = [
            {"chapter": 1, "id": "a"},
            {"chapter": 2, "id": "a"},
            {"chapter": 1, "id": "b"},
            {"chapter": 1, "id": "missing"},
        ]
        save(out / "manifest.jsonl", "\n".join(map(json.dumps, log)))
        save(out / "parts" / "a.wav", "test")
        (out / "parts" / "b.wav").mkdir()
        with patch.object(
            Path,
            "is_file",
            autospec=True,
            side_effect=lambda p: p.name == "manifest.jsonl",
        ):
            self.assertEqual(progress(self.root, 2), ([0, 1], {}))

    def test_settings_scrolls_at_smaller_heights(self):
        form = Settings(None, self.lib)
        self.addCleanup(form.close)
        self.assertTrue(form.advanced.isHidden())
        form.toggle.click()
        form.resize(650, 430)
        form.show()
        self.app.processEvents()
        area = form.findChild(QScrollArea)
        self.assertLessEqual(form.height(), 430)
        self.assertGreater(area.verticalScrollBar().maximum(), 0)
        self.assertEqual(area.horizontalScrollBar().maximum(), 0)
