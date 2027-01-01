"""Batch supervision tests. All book data is temporary and no worker is launched."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from folio.batch import Batch, acquire, background, verify_copy
from folio.core import ENGINE, Library, certify, exports, lines, read, save


class BatchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / "本机工作区"
        self.delivery = self.root / "项目" / "成品"
        self.summary = self.delivery.parent / "制作进度.txt"
        self.lib = Library(self.home)
        self.lib.configure(python=sys.executable)
        self.chapters = [
            {"title": name, "text": name + "的段落。"}
            for name in ("开篇", "正文", "尾声")
        ]
        self.project = self.lib.create("本地示例", self.chapters)
        self.folder = self.lib.prepare(self.project)
        self.batch = Batch(self.home, self.folder, self.delivery)
        self.renders = []
        self.failures = {}
        self.qa_counts = {}
        self.calls = []
        self.decoded = []
        # A real file lock, logs, receipts, hashes, copies and status updates are
        # exercised. Only external processes and the Windows sleep request are mocked.
        if os.name == "nt":
            self.enterContext(patch("ctypes.windll.kernel32.SetThreadExecutionState"))
        self.enterContext(
            patch("folio.batch.subprocess.Popen", side_effect=self.worker)
        )
        self.enterContext(patch("folio.batch.subprocess.run", side_effect=self.decode))

    def build(self):
        save(
            self.folder / "build" / "chapters.json",
            [
                {
                    "index": i,
                    "title": ch["title"],
                    "sections": [{"items": [dict(text=ch["text"])]}],
                }
                for i, ch in enumerate(self.chapters, 1)
            ],
        )

    def render(self, i):
        title = self.chapters[i - 1]["title"]
        audio = self.folder / "audio" / f"{i:02d}_{title}.mp3"
        audio.parent.mkdir(exist_ok=True)
        audio.write_bytes(f"synthetic-{i}".encode())
        qa = self.folder / "output" / "qa_summary.json"
        rows = [r for r in read(qa, {}).get("chapters", []) if r["chapter"] != i]
        rows.append(dict(chapter=i, n=self.qa_counts.get(i, 1), flagged=0))
        save(qa, {"chapters": rows})
        return audio

    def worker(self, cmd, **kwargs):
        """Respond like an exited CLI, writing only its expected local outputs."""
        self.assertIn("pipeline.cli", cmd)
        self.assertEqual(kwargs["env"]["HF_HUB_OFFLINE"], "1")
        args = cmd[cmd.index("--book") + 2 :]
        self.calls.append(args[0])
        code = 0
        if args == ["build"]:
            self.build()
        elif args[0] == "all":
            self.assertEqual(args[1], "--chapters")
            i = int(args[2])
            self.renders.append(i)
            if self.failures.get(i):
                code = self.failures[i].pop(0)
            if not code:
                self.render(i)
        else:
            self.assertEqual(args, ["pron"])
        return Mock(returncode=code, poll=Mock(return_value=code))

    def decode(self, cmd, **kwargs):
        self.assertIn("-xerror", cmd)
        self.assertTrue(kwargs["check"])
        self.decoded.append(Path(cmd[cmd.index("-i") + 1]))
        return subprocess.CompletedProcess(cmd, 0)

    def test_workspace_lock_and_crash_detection(self):
        with acquire(self.home):
            self.batch.update("合成中")
            self.assertTrue(background(self.home)["active"])
            second = Batch(self.home, self.folder)
            with self.assertRaises(RuntimeError):
                second.start()
            self.assertEqual(background(self.home)["id"], self.batch.job["id"])
        status = background(self.home)
        self.assertFalse(status["active"])
        self.assertIn("中断", status["stage"])
        with acquire(self.home):
            pass

    def test_full_run_retries_only_the_failed_chapter_and_summarizes(self):
        self.failures[2] = [2]
        self.batch.start()
        self.assertEqual(self.calls[:2], ["build", "pron"])
        self.assertEqual(self.renders, [1, 2, 2, 3])
        self.assertEqual(len(self.decoded), 3)
        self.assertEqual(len(list(self.delivery.glob("*.mp3"))), 3)
        self.assertFalse(list(self.delivery.glob("*.partial")))
        for src in exports(self.folder).values():
            self.assertEqual(src.read_bytes(), (self.delivery / src.name).read_bytes())
        info = background(self.home)
        self.assertFalse(info["active"])
        self.assertEqual(info["current"], 0)
        self.assertEqual(info["verified"], [1, 2, 3])
        self.assertEqual(info["failed"], [])
        summary = self.summary.read_text("utf8")
        self.assertIn("3 / 3", summary)
        for ch in self.chapters:
            self.assertIn(ch["title"], summary)
        events = list(lines(self.home / "jobs.jsonl"))
        self.assertEqual([r["status"] for r in events], ["运行中", "已完成"])
        self.assertEqual(events[0]["id"], events[-1]["id"])

    def test_permanent_failure_does_not_block_other_chapters(self):
        self.failures[2] = [2] * 20
        with self.assertRaises(ValueError):
            self.batch.start()
        info = background(self.home)
        self.assertEqual(info["failed"], [2])
        self.assertEqual(info["verified"], [1, 3])
        self.assertFalse(info["active"])
        self.assertEqual(self.renders.count(1), 1)
        self.assertEqual(self.renders.count(3), 1)
        self.assertGreater(self.renders.count(2), 1)
        self.assertFalse(list(self.delivery.glob("02_*.mp3")))
        summary = self.summary.read_text("utf8")
        self.assertIn("2 / 3", summary)
        self.assertIn("待复", summary)
        self.renders.clear()
        self.failures.clear()
        Batch(self.home, self.folder, self.delivery).start()
        self.assertEqual(self.renders, [2])
        self.assertEqual(background(self.home)["verified"], [1, 2, 3])

    def test_successful_exit_cannot_hide_incomplete_qa(self):
        self.qa_counts[2] = 0
        with self.assertRaises(ValueError):
            self.batch.start()
        self.assertEqual(background(self.home)["failed"], [2])
        self.assertEqual(set(exports(self.folder)), {1, 3})
        self.assertFalse(list(self.delivery.glob("02_*.mp3")))

    def test_pause_between_chapters_and_resume(self):
        def pause(cmd, **kwargs):
            result = self.decode(cmd, **kwargs)
            self.batch.stop_file.touch()
            return result

        with patch("folio.batch.subprocess.run", side_effect=pause):
            with self.assertRaises(InterruptedError):
                self.batch.start()
        info = background(self.home)
        self.assertFalse(info["active"])
        self.assertIn("暂停", info["stage"])
        self.assertEqual(info["verified"], [1])
        self.assertEqual(self.renders, [1])
        first = exports(self.folder)[1]
        timestamp = first.stat().st_mtime_ns
        fresh = Batch(self.home, self.folder, self.delivery)
        self.assertNotEqual(fresh.stop_file, self.batch.stop_file)
        fresh.start()
        self.assertEqual(self.renders, [1, 2, 3])
        self.assertEqual(first.stat().st_mtime_ns, timestamp)

    def test_pause_during_worker_requests_process_tree_shutdown(self):
        proc = Mock(pid=99999)
        proc.poll.side_effect = self.batch.stop_file.touch
        with (
            patch("folio.batch.subprocess.Popen", return_value=proc),
            patch(
                "folio.batch.subprocess.run", return_value=Mock(returncode=0)
            ) as taskkill,
            patch("folio.batch.os.killpg", create=True) as kill_group,
            self.assertRaises(InterruptedError),
        ):
            self.batch.start()
        if os.name == "nt":
            args = taskkill.call_args.args[0]
            self.assertIn(str(proc.pid), args)
            self.assertIn("/T", args)
        else:
            self.assertEqual(kill_group.call_args.args[0], proc.pid)
        proc.wait.assert_called()
        self.assertFalse(background(self.home)["active"])
        self.assertFalse(exports(self.folder))

    def test_without_delivery_still_decodes_and_verifies(self):
        batch = Batch(self.home, self.folder)
        batch.start()
        self.assertEqual(self.decoded, list(exports(self.folder).values()))
        self.assertEqual(background(self.home)["verified"], [1, 2, 3])
        self.assertFalse(self.delivery.exists())

    def test_existing_receipts_require_unchanged_files(self):
        self.build()
        good = self.render(1)
        stale = self.render(2)
        certify(self.folder, [1, 2])
        stale.write_bytes(b"edited")
        self.assertEqual(exports(self.folder), {1: good})
        self.batch.start()
        self.assertEqual(self.renders, [2, 3])
        self.assertIn(good, self.decoded)
        self.assertEqual((self.delivery / good.name).read_bytes(), good.read_bytes())

    def test_changed_project_cannot_reuse_old_configuration(self):
        self.project["tempo"] = 1.12
        self.lib.store(self.project)
        with self.assertRaises(ValueError):
            Batch(self.home, self.folder, self.delivery)
        self.assertFalse(self.calls)

    def test_only_changed_pronunciations_can_reuse_a_prior_run(self):
        save(self.folder / "output" / "qa.jsonl", "{}\n")
        for key, value in (
            ("tempo", 1.14),
            ("author", "另一人"),
            ("voice", "another"),
            ("chapters", self.chapters[:1]),
        ):
            p = dict(self.project, overrides={"一": "yi1"}, **{key: value})
            self.assertIsNone(
                self.lib.previous_pronunciation(p, self.lib.run_folder(p))
            )
        p = dict(self.project, overrides={"一": "yi1"}, pause_before=["一"])
        self.lib.store(p)
        run = self.lib.prepare(p)
        self.assertEqual(self.lib.previous_pronunciation(p, run), self.folder.name)
        batch = Batch(self.home, run)

        def copy(*args):
            self.assertEqual(args, ("reuse", "--from-run", self.folder.name))
            save(run / "output" / "reuse.json", {"reused": 2})
            return 0

        with patch.object(batch, "execute", side_effect=copy) as execute:
            batch.reuse_pronunciation()
            batch.reuse_pronunciation()
            self.assertEqual(batch.job["reused"], 2)
            execute.assert_called_once()
        save(run / "output" / "qa.jsonl", "{}\n")
        self.assertEqual(
            self.lib.previous_pronunciation(self.project, self.folder), run.name
        )

    def test_preserve_work_in_progress_when_an_old_version_exists(self):
        save(self.folder / "output" / "qa.jsonl", "{}\n")
        p = dict(self.project, overrides={"一": "yi1"})
        self.lib.store(p)
        run = self.lib.prepare(p)
        batch = Batch(self.home, run)
        save(run / "output" / "parts" / "01_000_00000.wav", "already here")
        with patch.object(batch, "execute") as execute:
            batch.reuse_pronunciation()
            execute.assert_not_called()

    def test_damaged_prior_rules_are_ignored(self):
        save(self.folder / "output" / "qa.jsonl", "{}\n")
        p = dict(self.project, overrides={"一": "yi1"})
        run = self.lib.prepare(p)
        for data in (
            "{",
            {"rules": [None]},
            {"rules": [{"from": "一", "pinyin": "yi1"}]},
        ):
            save(self.folder / "overrides.json", data)
            self.assertIsNone(self.lib.previous_pronunciation(p, run))

    def test_preflight_failure_and_release_of_lock(self):
        with patch.object(self.batch, "execute", return_value=1):
            with self.assertRaises(ValueError):
                self.batch.start()
        self.assertFalse(background(self.home)["active"])
        self.assertFalse(self.renders)
        with acquire(self.home):
            pass

    def test_refuse_to_overwrite_a_different_delivery(self):
        src = self.render(1)
        self.delivery.mkdir(parents=True)
        prior = self.delivery / src.name
        prior.write_bytes(b"existing edition")
        with self.assertRaises(FileExistsError):
            verify_copy(src, self.delivery, "ffmpeg")
        self.assertEqual(prior.read_bytes(), b"existing edition")

    def test_failed_decoding_never_copies_audio(self):
        src = self.render(1)
        failure = subprocess.CalledProcessError(1, ["ffmpeg"])
        with patch("folio.batch.subprocess.run", side_effect=failure):
            with self.assertRaises(subprocess.CalledProcessError):
                verify_copy(src, self.delivery, "ffmpeg")
        self.assertFalse((self.delivery / src.name).exists())

    def test_decoding_failure_cannot_publish_new_or_existing_receipts(self):
        self.build()
        self.render(1)
        certify(self.folder, [1])
        failure = subprocess.CalledProcessError(1, ["ffmpeg"])
        with patch("folio.batch.subprocess.run", side_effect=failure):
            with self.assertRaises(ValueError):
                self.batch.start()
        status = background(self.home)
        self.assertEqual(status["failed"], [1, 2, 3])
        self.assertEqual(status["verified"], [])
        self.assertEqual(exports(self.folder), {})
        self.assertIn("0 / 3", self.summary.read_text("utf8"))
        self.assertFalse(list(self.delivery.glob("*.mp3")))
        Batch(self.home, self.folder, self.delivery).start()
        self.assertEqual(background(self.home)["verified"], [1, 2, 3])

    def test_no_receipt_before_decode_and_copy(self):
        def decoding(cmd, **kwargs):
            result = self.decode(cmd, **kwargs)
            i = int(self.decoded[-1].name[:2])
            self.assertNotIn(i, exports(self.folder))
            self.assertNotIn(i, background(self.home)["verified"])
            return result

        with patch("folio.batch.subprocess.run", side_effect=decoding):
            self.batch.start()

    def test_delivery_conflict_is_excluded_from_all_totals(self):
        self.delivery.mkdir(parents=True)
        prior = self.delivery / "02_正文.mp3"
        prior.write_bytes(b"other edition")
        with self.assertRaises(ValueError):
            self.batch.start()
        self.assertEqual(prior.read_bytes(), b"other edition")
        status = background(self.home)
        self.assertEqual(status["failed"], [2])
        self.assertEqual(status["verified"], [1, 3])
        self.assertEqual(set(exports(self.folder)), {1, 3})
        self.assertIn("2 / 3", self.summary.read_text("utf8"))

    def test_final_pass_detects_disappeared_source_or_delivery(self):
        def remove_files(cmd, **kwargs):
            result = self.decode(cmd, **kwargs)
            if self.decoded[-1].name.startswith("03_"):
                (self.delivery / "01_开篇.mp3").unlink()
                (self.folder / "audio" / "02_正文.mp3").unlink()
            return result

        with patch("folio.batch.subprocess.run", side_effect=remove_files):
            with self.assertRaises(ValueError):
                self.batch.start()
        status = background(self.home)
        self.assertEqual(status["verified"], [3])
        self.assertEqual(status["failed"], [1, 2])
        self.assertEqual(set(exports(self.folder)), {3})
        self.assertIn("1 / 3", self.summary.read_text("utf8"))

    def test_missing_or_shifted_chapters_stop_before_synthesis(self):
        path = self.folder / "build" / "chapters.json"
        self.build()
        original = read(path)
        cases = [
            original[:2],
            [original[0], original[2], original[1]],
            [original[0], original[0], original[2]],
            [original[0], {**original[1], "sections": []}, original[2]],
        ]
        for data in cases:
            with self.subTest(data=data):
                with patch.object(self, "build", side_effect=lambda: save(path, data)):
                    with self.assertRaises(ValueError):
                        Batch(self.home, self.folder, self.delivery).start()
                self.assertFalse(self.renders)
                self.assertFalse(background(self.home)["active"])
                self.assertIn("0 / 3", self.summary.read_text("utf8"))

    def test_real_splitter_preserves_long_reading_copy_and_detects_text_loss(self):
        with patch.object(sys, "path", [str(ENGINE), *sys.path]):
            from pipeline.build import build_book
            from pipeline.config import Book

        self.project["reading_profile"] = "history-v1"
        self.chapters[0]["text"] = (
            "公元前221年。\n\n" + "林中雾气消散，山路通向远处。" * 30
        )
        self.lib.store(self.project)
        folder = self.lib.prepare(self.project)
        book = Book.load(folder / "book.json")
        report = build_book(book, log=lambda _: None)
        self.assertGreater(report["chunks"], 3)
        batch = Batch(self.home, folder)
        batch.check_build()
        data = book.chapters()
        data[0]["sections"][0]["items"].pop()
        save(book.build / "chapters.json", data)
        with self.assertRaisesRegex(ValueError, "第 1 章"):
            batch.check_build()

    def test_interruption_does_not_log_success(self):
        with patch.object(self.batch, "work", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.batch.start()
        status = background(self.home)
        self.assertFalse(status["active"])
        self.assertIn("中断", status["stage"])
        self.assertNotIn("已完成", self.summary.read_text("utf8"))

    def test_late_delivery_conflict_removes_only_own_partial(self):
        source = self.render(1)
        self.delivery.mkdir(parents=True)
        dest = self.delivery / source.name

        def reappearing_copy(src, tmp):
            dest.write_bytes(b"other edition")
            tmp.write_bytes(src.read_bytes())

        with patch("folio.batch.shutil.copyfile", side_effect=reappearing_copy):
            with self.assertRaises(FileExistsError):
                verify_copy(source, self.delivery, "ffmpeg")
        self.assertEqual(dest.read_bytes(), b"other edition")
        self.assertFalse(list(self.delivery.glob("*.partial")))
