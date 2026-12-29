"""Regression coverage for short documents, retries and interrupted exports."""
import json
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
import soundfile as sf

import assemble
import pron_layer
from f0fix_worker import save_chunk, take_order
from pipeline.asr_text import norm
from pipeline.assemble_book import chapter_status
from pipeline.config import Book
from pipeline.run import run_all


class TestSpokenNumbers(unittest.TestCase):
    def test_spoken_pause_is_opt_in(self):
        rule = {"from": "才过了", "to": "才过了", "pinyin": "cái guò le"}
        self.assertEqual(pron_layer._replacement(rule, "voxcpm"), "{cai2}{guo4}{le5}")
        rule["pause_before"] = True
        self.assertEqual(pron_layer._replacement(rule, "voxcpm"), "，{cai2}{guo4}{le5}")

    def test_amounts_and_percent(self):
        self.assertEqual(norm("3万、7%"), norm("三万、百分之七"))
        self.assertEqual(norm("1,005.25"), norm("一千零五点二五"))
        self.assertNotEqual(norm("5%"), norm("百分之十五"))

    def test_calendar(self):
        self.assertEqual(norm("２０２６年12月25号"), norm("二零二六年十二月二十五号"))
        self.assertEqual(norm("1月6日，15天"), norm("一月六日，十五天"))


class TestResume(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.book = Book({"slug": "test", "build": tmp.name, "out": tmp.name,
                          "voice": {"ref": "test.wav"}, "dest": tmp.name})
        self.ch = {"title": "测试", "index": 1, "sections": [
            {"items": [{"kind": "text", "text": "测试。"}]}]}
        (self.root / "chapters.json").write_text(json.dumps([self.ch]), "utf-8")
        (self.root / "parts").mkdir()
        self.mp3 = self.root / "01_测试.mp3"
        self.mp3.write_bytes(b"existing MP3")
        self.jid = "01_000_00000"
        self.manifest = self.root / "manifest.jsonl"
        self.rec = {"id": self.jid, "chapter": 1, "dur": 1.0}
        self.wav = self.root / "parts" / (self.jid + ".wav")

    def test_previous_good_seed_and_retry(self):
        prev = {"take": 2, "takes": [{"k": 2, "f0": 67}, {"k": 9, "f0": 72.4}]}
        self.assertEqual(take_order(prev, 77.36, .08, 3), [9, 10, 11])
        self.assertEqual(take_order(prev, 77.36, .04, 2), [10, 11])
        self.assertEqual(take_order({"next_k": 14}, 77.36, .08, 2), [14, 15])

    def test_checkpoint_stales_previous_mp3(self):
        save_chunk(str(self.manifest), {}, self.rec, np.zeros(16000), 16000)
        self.assertEqual(json.loads(self.manifest.read_text("utf-8")), self.rec)
        self.assertEqual(sf.info(str(self.wav)).frames, 16000)
        os.utime(self.mp3, (1, 1))
        s = chapter_status(self.book, self.ch)
        self.assertEqual(s["have"], 1)
        self.assertIsNone(s["mp3"])
        save_chunk(str(self.manifest), {}, self.rec, None, 16000)
        self.assertEqual(sf.info(str(self.wav)).frames, 16000)

    def test_missing_manifest(self):
        sf.write(str(self.wav), np.zeros(16000), 16000)
        self.assertEqual(chapter_status(self.book, self.ch)["missing"], [self.jid])

    def test_cached_flags_and_same_duration_replacement(self):
        model = Mock()
        model.transcribe.side_effect = [
            ([SimpleNamespace(text="")], None),
            ([SimpleNamespace(text="测试")], None),
        ]
        dependencies = {"faster_whisper": SimpleNamespace(WhisperModel=lambda *a, **k: model),
                        "soxr": Mock()}
        args = ["qa_book", "--device", "cpu", "--build", str(self.root), "--out", str(self.root)]
        with patch.dict(sys.modules, dependencies), patch.dict(os.environ), \
                patch.object(sys, "argv", args), redirect_stdout(io.StringIO()):
            import qa_book
            sf.write(str(self.wav), np.zeros(16000), 16000)
            for _ in range(2):
                with self.assertRaises(SystemExit) as cm:
                    qa_book.main()
                self.assertEqual(cm.exception.code, 2)
            self.assertEqual(model.transcribe.call_count, 1)
            sf.write(str(self.wav), np.full(16000, .1), 16000)
            qa_book.main()
            self.assertEqual(model.transcribe.call_count, 2)
            self.wav.unlink()
            with self.assertRaises(SystemExit) as cm:
                qa_book.main()
            self.assertEqual(cm.exception.code, 2)
            flag = json.loads((self.root / "qa_flagged.jsonl").read_text("utf-8"))
            self.assertEqual(flag["flags"], ["missing"])

    def test_ffmpeg_initialization_retry_only(self):
        err = subprocess.CompletedProcess([], 0xC0000142, stderr="")
        ok = subprocess.CompletedProcess([], 0, stderr="")
        with patch("assemble.time.sleep"), patch("assemble.subprocess.run",
                                                  side_effect=[err, ok]) as run:
            self.assertIs(assemble.run_ffmpeg("-version"), ok)
            self.assertEqual(run.call_count, 2)
        with patch("assemble.subprocess.run",
                   return_value=subprocess.CompletedProcess([], 1, stderr="bad filter")) as run:
            with self.assertRaisesRegex(RuntimeError, "bad filter"):
                assemble.encode(str(self.wav), str(self.mp3))
            self.assertEqual(run.call_count, 1)
        self.assertEqual(self.mp3.read_bytes(), b"existing MP3")

    def test_failed_qa_does_not_publish(self):
        save_chunk(str(self.manifest), {}, self.rec, np.zeros(16000), 16000)
        with patch("pipeline.run.synth_chapter", return_value=0) as synth, \
                patch("pipeline.run.qa.run_qa", return_value=1), \
                patch("pipeline.run.assemble_book") as encode:
            self.assertEqual(run_all(self.book, log=lambda *_: None), 2)
            synth.assert_called_once()
            encode.assert_not_called()
        self.assertEqual(self.mp3.read_bytes(), b"existing MP3")
