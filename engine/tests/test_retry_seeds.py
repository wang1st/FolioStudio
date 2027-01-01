"""Exercise the supervisor's retry cursors without a model or a real book."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from f0fix_worker import previous_takes, take_order, save_chunk
from pipeline.records import latest_records, replace_file
from pipeline import run
from pipeline.config import Book


class RetrySeeds(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.book = Book(dict(slug="test", build=folder.name, out=folder.name,
                              voice={"ref": "unused"}, dest=folder.name))
        self.book.f0fix_enabled = False
        chapters = [dict(index=i, title=str(i), sections=[]) for i in [1, 2]]
        (self.root / "chapters.json").write_text(json.dumps(chapters), "utf-8")
        self.jid = "01_000_00000"
        self.launch = self.mock(run, "synth_chapter", 0)
        self.mock(run, "status", [])
        self.mock(run.qa, "run_qa", 2)
        self.mock(run.qa, "flagged", [{"chapter": 1, "id": self.jid}])

    def mock(self, module, name, result):
        p = patch.object(module, name, return_value=result)
        self.addCleanup(p.stop)
        return p.start()

    def attempt(self, chapters=(1,), rounds=3):
        self.launch.reset_mock()
        rc = run.run_all(self.book, list(chapters), rounds=rounds, log=lambda *_: None)
        self.assertEqual(rc, 2)
        return [(c.args[1], c.kwargs.get("retry_index", 0))
                for c in self.launch.call_args_list]

    def test_pitch_can_checkpoint_while_the_manifest_is_open(self):
        path = self.root / "manifest.jsonl"
        (self.root / "parts").mkdir()
        original = json.dumps({"id": self.jid, "f0": 100}) + "\n"
        path.write_text(original, "utf8")
        row = dict(id=self.jid, f0=78)
        with path.open("rb"):
            save_chunk(str(path), latest_records(path), row, [0.0] * 480, 48000)
        self.assertTrue(path.read_text("utf8").startswith(original))
        self.assertEqual(latest_records(path)[self.jid], row)
        self.assertTrue((self.root / "parts" / (self.jid + ".wav")).is_file())

    def test_only_transient_windows_locks_are_retried(self):
        busy = PermissionError()
        busy.winerror = 32
        with patch("pipeline.records.os.replace", side_effect=[busy, None, OSError()]), \
                patch("pipeline.records.time.sleep") as wait:
            replace_file("one", "two")
            with self.assertRaises(OSError):
                replace_file("one", "two")
            wait.assert_called_once()

    def test_batch_failure_isolation_and_restart(self):
        self.launch.side_effect = [2, 0, 2, 2, 0, 2]
        self.assertEqual(self.attempt([1, 2]), [([1, 2], 0), (1, -3), (2, -3), (2, -6)])
        self.assertEqual(self.attempt([1, 2], rounds=1), [(1, 0), (2, -9)])

    def test_first_qa_pair_is_preserved_and_resume_advances(self):
        self.assertEqual(self.attempt(), [(1, 0), (1, 1), (1, 2)])
        self.assertEqual(self.attempt()[1:], [(1, 3), (1, 4)])

    def test_recover_after_legacy_row_removed_and_replacement_failed(self):
        path = self.root / "manifest.jsonl"
        path.write_text(json.dumps({"id": self.jid, "qa_retry": 2}), "utf-8")
        self.launch.side_effect = [0, 2, 0, 0, 0]
        self.assertEqual(self.attempt(), [(1, 0), (1, 3)])
        self.assertEqual(path.read_bytes(), b"")
        self.assertEqual(self.attempt(), [(1, -3), (1, 4), (1, 5)])

    def test_pitch_history_survives_only_as_cursor_after_rejection(self):
        old = {"take": 1, "takes": [{"k": 3, "f0": 80}], "next_k": 8}
        log = {"chosen": old}
        def order(record):
            return take_order(previous_takes(record, log), 80, .08, 2)
        self.assertEqual(order({"f0fix": old, "qa_retry": 1}), [3, 8])
        self.assertEqual(order({"qa_retry": 2}), [8, 9])
        self.assertEqual(order({}), [0, 1])
        del old["next_k"]
        self.assertEqual(order({"qa_retry": -3}), [4, 5])
