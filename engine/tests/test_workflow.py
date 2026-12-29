"""Integration invariants for scheduling, resumability and delivery."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from pipeline import run
from pipeline.config import Book
from pipeline.records import append_log, iter_items, latest_records


class Workflow(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.book = Book(dict(slug="local", build=folder.name, out=folder.name,
                              voice={"ref": "unused"}, dest=folder.name))
        self.chapters = [dict(index=i, title=f"章{i}", sections=[
            dict(items=[dict(kind="text", text="原句。")])]) for i in (1, 2)]
        (self.root / "chapters.json").write_text(json.dumps(self.chapters), "utf8")

    def test_safe_batch(self):
        self.assertEqual(run.chapter_batches(self.book, [1, 2]), [[1, 2]])
        self.assertEqual(run.chapter_batches(self.book, [2, 1]), [2, 1])
        self.assertEqual(run.chapter_batches(self.book, [1, 1]), [1, 1])
        self.book.seed = "off"
        self.assertEqual(run.chapter_batches(self.book, [1, 2]), [1, 2])

    def test_batch_failure_retries_in_isolation(self):
        with patch("pipeline.run.synth_chapter", side_effect=[2, 0, 1, 2]) as launch, \
                patch("pipeline.run.assemble_book") as publish:
            self.assertEqual(run.run_all(self.book, log=lambda *_: None), 2)
            self.assertEqual([c.args[1] for c in launch.call_args_list], [[1, 2], 1, 2, 2])
            publish.assert_not_called()

    def test_read_once_per_status(self):
        with patch("pipeline.run.latest_records", return_value={}) as read:
            rows = run.status(self.book)
            read.assert_called_once()
        self.assertEqual([r["missing"] for r in rows], [["01_000_00000"], ["02_000_00000"]])

    def test_recover_partial_chinese_record(self):
        path = self.root / "manifest.jsonl"
        path.write_bytes(b'{"id":"one"}\n{"id":"\xe4\xb8')
        with append_log(path) as log:
            log.write('{"id":"two"}\n{"id":"one","dur":3}\n')
        broken = []
        rows = latest_records(path, damaged=broken)
        self.assertEqual(broken, [b'{"id":"\xe4\xb8\n'])
        self.assertEqual(set(rows), {"one", "two"})
        self.assertEqual(rows["one"]["dur"], 3)
        run.drop_chunks(self.book, {"one"}, log=lambda *_: None)
        self.assertEqual(set(latest_records(path)), {"two"})

    def test_ids_are_assigned_before_filtering(self):
        self.chapters[0]["sections"] *= 2
        self.assertEqual([jid for jid, _, _ in iter_items(self.chapters)],
                         ["01_000_00000", "01_001_00000", "02_000_00000"])
