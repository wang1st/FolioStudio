# -*- coding: utf-8 -*-
"""Unit tests for the VoxCPM2 pipeline core (no GPU, no model load)."""
from pathlib import Path
import tempfile
import unittest

import numpy as np

import assemble as A
import pron_layer
import synth
from pipeline.chunk import chunk_text, cjk_count
from pipeline.config import Book


class TestChunk(unittest.TestCase):
    def test_small_overflow_is_not_remerged(self):
        src = "甲" * 118 + "。" + "乙" * 5 + "。"
        pieces = chunk_text(src)
        self.assertEqual("".join(pieces), src)
        self.assertTrue(all(cjk_count(p) <= 120 for p in pieces))

    def test_lossless_long(self):
        text = "天地玄黄，宇宙洪荒。" * 30
        chunks = chunk_text(text)
        self.assertEqual("".join(chunks), text)
        self.assertTrue(chunks)

    def test_limits(self):
        text = "无" * 400
        chunks = chunk_text(text)
        self.assertEqual("".join(chunks), text)
        for c in chunks:
            self.assertLessEqual(cjk_count(c), 120)
            self.assertLessEqual(len(c), 130)

    def test_tiny_stays(self):
        self.assertEqual(chunk_text('曰：“能。”'), ['曰：“能。”'])

class TestPron(unittest.TestCase):
    def test_guard(self):
        self.assertEqual(pron_layer.apply('禅让', 'voxcpm'), '禅让')

    def test_pinyin_whole_word(self):
        self.assertEqual(pron_layer.apply('般若', 'voxcpm'), '{bo1}{re3}')

    def test_liao_overlay(self):
        self.assertEqual(pron_layer.apply('了生脱死', 'voxcpm'),
                         '{liao3}{sheng1}{tuo1}{si3}')

    def test_no_char_loss(self):
        self.assertEqual(pron_layer.apply('参禅', 'voxcpm'), '参{chan2}')


class TestAssemble(unittest.TestCase):
    def test_fade(self):
        a = np.ones(1000, dtype=np.float32)
        b = A.fade_edges(a, 1000, ms=8)
        self.assertEqual(float(b[0]), 0.0)
        self.assertLess(float(b[7]), 1.0)
        self.assertAlmostEqual(float(b[500]), 1.0, places=5)
        self.assertEqual(float(b[-1]), 0.0)

    def test_build_track_pause(self):
        items = [{"id": "a", "kind": "text", "text": "第一句。", "para": 0},
                 {"id": "b", "kind": "text", "text": "第二句。", "para": 0}]
        audio = {"a": np.ones(1000, dtype=np.float32),
                 "b": np.ones(1000, dtype=np.float32)}
        track = A.build_track(items, audio, sr=1000, pause_scale=1.0,
                              para_pause=1.0, fade_ms=0)
        # lead 0.6 s + 1 s + gap 0.5 s + 1 s + tail 1.6 s
        self.assertEqual(len(track), 4700)


class _FakeTTS:
    """Short output for long text, complete output for sentence-sized parts."""
    def generate_with_prompt_cache(self, target_text, prompt_cache=None, **kw):
        n = len(target_text)
        dur = 3.0 if n > 60 else n / 3.4
        return np.ones(int(dur * 1000), dtype=np.float32), None, None


class TestShortGate(unittest.TestCase):
    def test_short_is_split(self):
        from types import SimpleNamespace
        args = SimpleNamespace(drift_tries=4, drift_ratio=1.5, short_ratio=0.7,
                               runaway_ratio=2.5, steps=10, cfg=2.0,
                               max_len_ratio=8.0, max_len_cap=1500)
        text = "了" * 110
        arr, f0, reason = synth.generate_checked(
            _FakeTTS(), text, None, None, args, 1000)
        self.assertIsNotNone(arr)
        self.assertGreater(len(arr) / 1000, 20)
        self.assertIn(reason, ("split", "ok"))


class TestBuild(unittest.TestCase):
    def test_build_lossless(self):
        from pipeline.build import build_book
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        text_dir = root / "text"
        (text_dir).mkdir(parents=True, exist_ok=True)
        (text_dir / "01_测试.txt").write_text(
            "# 测试\n\n第一段。\n\n" + "无" * 300 + "\n", encoding="utf-8")
        data = {
            "slug": "t", "title": "T", "author": "A", "narrator": "旁白",
            "build": str(root / "build"), "out": str(root / "out"),
            "dest": str(root / "dest"), "text_dir": str(text_dir),
            "voice": {"ref": str(root / "ref.wav")},
            "engine": {"backend": "voxcpm"},
            "chunk": {"max_cjk": 120, "max_raw": 130, "min_cjk": 20},
        }
        book = Book(data)
        r = build_book(book, log=lambda *a, **k: None)
        self.assertEqual(r["chapters"], 1)
        chapters = book.chapters()
        items = chapters[0]["sections"][0]["items"]
        self.assertEqual("".join(i["text"] for i in items),
                         "第一段。" + "无" * 300)
        for it in items:
            self.assertLessEqual(cjk_count(it["text"]), 120)
            self.assertLessEqual(len(it["text"]), 130)
