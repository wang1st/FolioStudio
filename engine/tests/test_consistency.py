# -*- coding: utf-8 -*-
"""f0 一致性模块的纯函数测试（不加载模型）。"""
import unittest

from pipeline import consistency as C


class TestConsistency(unittest.TestCase):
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
