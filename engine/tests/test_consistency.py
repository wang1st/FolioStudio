# -*- coding: utf-8 -*-
"""f0 一致性模块的纯函数测试（不加载模型）。"""
import unittest
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

from pipeline import consistency as C


class TestConsistency(unittest.TestCase):
    def test_pitch_receipt_is_per_chapter(self):
        with tempfile.TemporaryDirectory() as d:
            chapters=[dict(index=i,sections=[dict(items=[dict(text="一句话")])]) for i in [1,2]]
            book=SimpleNamespace(out=Path(d),chapters=lambda:chapters)
            for i in [1,2]:
                data={f"{i:02d}_000_00000":dict(f0=78.0+i,dur=8)}
                with patch.object(C,"measure",return_value=data):
                    C.fix_book(book, [i],reassemble=False,log=lambda s:None)
            self.assertEqual(json.loads((book.out/"f0fix-01.json").read_text("utf8"))["target"],79.0)
            self.assertEqual(json.loads((book.out/"f0fix-02.json").read_text("utf8"))["chapters"],[2])
            self.assertEqual(json.loads((book.out/"f0fix.json").read_text("utf8"))["chapters"],[2])

    def test_pause_hum_cannot_dominate_pitch(self):
        import numpy as np
        from pipeline.pitch import voiced_pitch

        pitch = np.array([67.] * 85 + [85.] * 61 + [np.nan])
        rms = np.array([.008] * 85 + [1.] * 61 + [0.])
        self.assertEqual(voiced_pitch(pitch, rms), (85., 61))
        # A real, sustained low voice must not be discarded by its frequency.
        self.assertEqual(voiced_pitch(pitch, np.ones_like(rms)), (67., 146))
        self.assertEqual(voiced_pitch(pitch, np.zeros_like(rms))[1], 0)
        self.assertEqual(voiced_pitch(pitch[-8:], rms[-8:])[1], 0)

    def test_remeasure_cached_pre_filter_voice(self):
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)
            (out/"parts").mkdir()
            f=out/"parts"/"sample.wav"
            f.touch()
            (out/"f0_measure.json").write_text(json.dumps({"sample":{"mtime":f.stat().st_mtime_ns,"f0":67}}),"utf8")
            with patch.object(C,"measure_file",return_value=(85,6)) as measure:
                for _ in range(2):
                    self.assertEqual(C.measure(SimpleNamespace(out=out),log=lambda s:None)["sample"]["f0"],85)
                measure.assert_called_once()

    def test_book_median_ignores_short(self):
        m = {
            "a": {"f0": 70.0, "dur": 20},
            "b": {"f0": 80.0, "dur": 20},
            "c": {"f0": 90.0, "dur": 20},
            "short": {"f0": 40.0, "dur": 2.0},   # < min_dur，不参与
            "none": {"f0": None, "dur": 20},
        }
        self.assertAlmostEqual(C.book_median(m, min_dur=4.0), 80.0)

    def test_outliers_by_ratio(self):
        m = {
            "ok": {"f0": 78.0, "dur": 20},
            "high": {"f0": 95.0, "dur": 20},
            "low": {"f0": 67.0, "dur": 20},
            "short_out": {"f0": 120.0, "dur": 2.0},
        }
        out = C.outliers(m, median=78.0, tol=0.08, min_dur=4.0)
        ids = {o["id"] for o in out}
        self.assertEqual(ids, {"high", "low"})
        self.assertFalse(any(o["id"] == "short_out" for o in out))
        # 按偏离程度排序，high 在前
        self.assertEqual(out[0]["id"], "high")

    def test_outliers_zero_median(self):
        self.assertEqual(C.outliers({"a": {"f0": 80.0, "dur": 20}},
                                    median=0.0), [])

    def test_tolerance_boundary(self):
        m = {"a": {"f0": 78.0 * 1.079, "dur": 20},
             "b": {"f0": 78.0 * 1.081, "dur": 20}}
        out = C.outliers(m, median=78.0, tol=0.08, min_dur=4.0)
        self.assertEqual([o["id"] for o in out], ["b"])


if __name__ == "__main__":
    unittest.main()
