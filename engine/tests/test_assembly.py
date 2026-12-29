"""Check continuous assembly on tiny local WAVs without an encoder or GPU."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import soundfile as sf

import assemble as A
from pipeline.assemble_book import assemble_book
from pipeline.config import Book
from pipeline.tag import tag_chapters


class TestAssembly(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.book = Book(dict(slug="test", build=tmp.name, out=tmp.name,
                              dest=tmp.name, cover=str(self.root / "absent.jpg"),
                              voice={"ref": "test.wav"}))
        parts = self.root / "parts"
        parts.mkdir()
        self.samples, self.items, self.files = {}, [], []
        with (self.root / "manifest.jsonl").open("w", encoding="utf8") as log:
            for k, gain in enumerate([0.6, 0.05, 0.18]):
                jid = f"01_000_{k:05d}"
                path = parts / f"{jid}.wav"
                audio = gain * np.sin(np.arange(1600) / 20)
                if k == 0:
                    audio = np.column_stack((audio, audio * 0.25))
                sf.write(str(path), audio, 8000)
                self.files.append(path)
                self.samples[jid] = A.read_mono(path)[0]
                self.items.append(dict(kind="heading" if k == 1 else "text",
                                       text="示例。", para=k, id=jid))
                print(json.dumps(dict(id=jid, dur=0.2)), file=log)
        ch = dict(index=1, title="测试", sections=[dict(items=self.items)])
        (self.root / "chapters.json").write_text(json.dumps([ch]), "utf8")

    def assemble(self, **kw):
        with patch("assemble.encode"):
            return assemble_book(self.book, log=lambda *_: None, **kw)

    def test_stream_matches_memory_and_releases_wav(self):
        self.assertEqual(self.assemble()["rc"], 0)
        expected = A.build_track(self.items, A.match_levels(self.samples, log=lambda *_: None),
                                 sr=8000, pause_scale=1.0, para_pause=1.0)
        wav = self.root / "mixwork" / "01.wav"
        actual, rate = sf.read(str(wav), dtype="float32")
        self.assertEqual(rate, 8000)
        np.testing.assert_array_equal(actual, expected)
        wav.unlink()

    def test_only_changed_wav_needs_new_measurement(self):
        self.assemble()
        with patch("assemble.rms", wraps=A.rms) as measure:
            self.assemble()
            measure.assert_not_called()
            wav = self.files[1]
            sf.write(str(wav), np.ones(1600) * 0.9, 8000)
            os.utime(wav, (1, 1))
            self.assemble()
            self.assertEqual(measure.call_count, 1)

    def test_partial_gate_and_file_safety(self):
        self.files[0].unlink()
        note = self.root / "未完成的文章.mp3"
        note.write_bytes(b"unrelated file")
        self.assertEqual(self.assemble()["rc"], 2)
        self.assertEqual(self.assemble(allow_partial=True)["rc"], 0)
        self.assertTrue(note.exists())

    def test_encoded_syllables_count_once_for_tempo(self):
        self.items[0]["text"] = "{chang2}" * 20
        self.book.pron_input = "encoded"
        ch = dict(index=1, title="测试", sections=[dict(items=self.items)])
        with patch.object(self.book, "chapters", return_value=[ch]), patch("assemble.encode"):
            logs = []
            assemble_book(self.book, log=logs.append)
        self.assertIn("book_rate=100.00", logs[0])

    def test_mixed_sample_rates_do_not_publish(self):
        sf.write(str(self.files[-1]), np.ones(1600), 16000)
        with self.assertRaisesRegex(ValueError, "16000 Hz"):
            self.assemble()

    def test_tag_reads_book_once(self):
        src = self.root / "01_测试.mp3"
        src.write_bytes(b"original")
        with patch.object(self.book, "chapters", wraps=self.book.chapters) as chapters, \
                patch("pipeline.tag.run_ffmpeg", side_effect=RuntimeError("error")):
            with self.assertRaises(RuntimeError):
                tag_chapters(self.book)
            chapters.assert_called_once()
        self.assertEqual(src.read_bytes(), b"original")
