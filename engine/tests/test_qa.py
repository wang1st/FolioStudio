"""QA regression fixtures. Never load a recognition or speech model."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import qa_book as qa
from pipeline import consistency
from pipeline.asr_text import expected_dur, norm


class TestQA(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.args = SimpleNamespace(model="large-v3", beam=5, short_ratio=.7,
                                    coverage=.82, ratio=.45)
        self.parts = self.root / "parts"
        self.parts.mkdir()

    def test_listened_homophones_cannot_hide_omissions_or_changes(self):
        job = dict(text="梨园，甲。", qa_key="sample")
        row = dict(id="1", qa_key="sample", flags=["ratio"], tail_hit=True,
                   cov=1, asr="离原甲", ratio=.33)
        review = dict(job, id="1", asr=row["asr"], listened=True, reason="已逐字复听")
        for changed in [{}, dict(review, listened=False), dict(review, qa_key="other"),
                        dict(review, asr="离元甲"), dict(review, text="梨源甲")]:
            self.assertEqual(qa.reviewed_homophones(row, job, changed)["flags"], ["ratio"])
        for bad in [dict(row, cov=.9),dict(row,flags=["coverage","ratio"]),
                    dict(row,asr="离甲"),dict(row,asr="里原甲")]:
            self.assertEqual(qa.reviewed_homophones(bad, job, dict(review,asr=bad["asr"])),bad)
        try:
            import pypinyin  # noqa: F401
        except ImportError:
            self.assertEqual(qa.reviewed_homophones(row,job,review),row)
        else:
            result = qa.reviewed_homophones(row,job,review)
            self.assertFalse(result["flags"])
            self.assertEqual(result["raw_flags"], ["ratio"])
            self.assertEqual(result["ratio"], .33)

    def test_annotations_are_not_spoken_digits(self):
        text = "银行{hang2}涨了5%"
        wav = self.parts / "sample.wav"
        wav.write_bytes(b"test")
        with patch.dict(os.environ, PRON_INPUT="inline"):
            self.assertEqual(norm(text), "银行涨了百分之五")
            self.assertEqual(len(norm("{xing2}。")), 1)
            inline = qa.qa_key({"text": text}, wav, self.args)
            ordinary = qa.qa_key({"text": "测试"}, wav, self.args)
        with patch.dict(os.environ, PRON_INPUT="encoded"):
            self.assertEqual(len(norm("银{hang2}")), 2)
            self.assertNotIn("二", norm("银{hang2}"))
            self.assertEqual(expected_dur("{yin2}" * 20), 20 / 3.4)
            self.assertNotEqual(inline, qa.qa_key({"text": text}, wav, self.args))
            self.assertEqual(ordinary, qa.qa_key({"text": "测试"}, wav, self.args))

    def test_flags_in_order_and_boundaries(self):
        job = {"id": "x", "chapter": 1, "text": "中" * 20, "qa_key": "abc"}
        def score(s, t):
            return qa.score(job, s, t, self.args)["flags"]

        self.assertEqual(score("川", .5), ["short", "coverage", "tail", "ratio"])
        self.assertEqual(score(job["text"], .7 * expected_dur(job["text"])), [])
        self.assertEqual(score("川" * 19, 20), ["ratio"])
        job["text"] = "中" * 14
        self.assertEqual(score(job["text"], .5), [])

    def test_cached_selection_keeps_flags_from_other_chapters(self):
        section = {"items": [{"text": "测试"}]}
        chapters = [{"index": i, "sections": [section]} for i in (1, 2)]
        (self.root / "chapters.json").write_text(json.dumps(chapters), "utf8")
        first, second = qa.load_ids(str(self.root))
        wav = self.parts / (first["id"] + ".wav")
        wav.write_bytes(b"cache hit")
        first.update(qa_key=qa.qa_key(first, wav, self.args), flags=[], cov=1)
        second.update(qa_key=None, flags=["missing"], cov=0)
        rows = [dict(first, flags=["short"]), first, second, dict(second, id="old")]
        log = self.root / "qa.jsonl"
        log.write_text("invalid\n" + "".join(json.dumps(r) + "\n" for r in rows), "utf8")
        cmd = ["qa", "--build", str(self.root), "--out", str(self.root), "--chapters", "1"]
        with patch.object(sys, "argv", cmd), patch.dict(sys.modules, {"faster_whisper": None}), \
                contextlib.redirect_stdout(io.StringIO()):
            qa.main()
        summary = json.loads((self.root / "qa_summary.json").read_text("utf8"))
        self.assertEqual((summary["checked"], summary["flagged"]), (2, 1))
        self.assertEqual(json.loads((self.root / "qa_flagged.jsonl").read_text("utf8")), second)

    def test_interrupted_log_does_not_swallow_next_row(self):
        ch = {"index": 1, "sections": [{"items": [{"text": "测试"}]}]}
        (self.root / "chapters.json").write_text(json.dumps([ch]), "utf8")
        log = self.root / "qa.jsonl"
        log.write_bytes(b'{"id":')
        cmd = ["qa", "--build", str(self.root), "--out", str(self.root)]
        with patch.object(sys, "argv", cmd), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as err:
                qa.main()
            self.assertEqual(err.exception.code, 2)
        self.assertEqual(json.loads(log.read_bytes().splitlines()[-1])["flags"], ["missing"])

    def test_pitch_cache_hits_avoid_rewrite_and_ignore_deleted_files(self):
        wav = self.parts / "keep.wav"
        wav.touch()
        rec = {"f0": 75, "dur": 6, "mtime": wav.stat().st_mtime_ns, "method": consistency.PITCH_VERSION}
        path = self.root / "f0_measure.json"
        path.write_text(json.dumps({"keep": rec, "gone": rec}), "utf8")
        book = SimpleNamespace(out=self.root)
        with patch("pipeline.consistency.replace_file") as write, \
                patch.dict(sys.modules, {"librosa": None}):
            self.assertEqual(consistency.measure(book, ["keep", "gone"]), {"keep": rec})
            self.assertEqual(consistency.measure(book, []), {})
            write.assert_not_called()
