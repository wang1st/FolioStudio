"""Temporary desktop runs, PCM and recognition records. Never load a model."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import wave

from pipeline import cli, reuse
from pipeline.config import Book
from pipeline.records import iter_items, latest_records
from pron_layer import apply
import qa_book
from qa_book import qa_key, score
import synth
from synth import sha1_file, sha1_text


def save(path, data):
    path.write_text(json.dumps(data), "utf-8")


class TestReuse(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        runs = base / "runs"
        self.old = runs / ("a" * 16)
        self.new = runs / ("b" * 16)
        model = base / "model"
        model.mkdir()
        (base / "ref.wav").write_bytes(b"fixture")
        (base / "prompt.txt").write_text("样本\n", "utf-8")
        save(base / "pron.json", {"rules": []})
        items = [dict(kind="text", voice="测试", text=t)
                 for t in ("梨园", "行家", "行“家”", "旧语", "茶叶")]
        chapters = [dict(index=1, title="样本", sections=[dict(items=items)])]
        for root, word in ((self.old, "旧语"), (self.new, "行家")):
            (root / "build").mkdir(parents=True)
            (root / "output" / "parts").mkdir(parents=True)
            save(root / "book.json", dict(
                slug="demo", narrator="测试", out="output", engine=dict(model=str(model)),
                voice=dict(overrides="overrides.json", ref=str(base / "ref.wav"),
                           prompt_text=str(base / "prompt.txt"), pron=str(base / "pron.json"),
                           pron_extra="")))
            save(root / "build" / "chapters.json", chapters)
            save(root / "overrides.json", {"rules": [
                dict({"from": word}, pinyin="jiu4 yu3" if root == self.old else "hang2 jia1"),
                dict({"from": "茶叶"}, pinyin="cha2 ye4", pause_before=root == self.old)]})
        self.book = Book.load(self.new / "book.json")
        self.src, self.dst = self.old / "output", self.book.out
        save(self.dst / "pron_audit.json", {"ready": True})
        save(self.old / "verified.json", {"1": ["old.mp3", 3, 0]})
        save(self.src / "qa_summary.json", {"flagged": 0})
        voice = self.book
        self.opts = SimpleNamespace(model="large-v3", beam=5, coverage=.82,
                                    ratio=.45, short_ratio=.7)
        env = Book.load(self.old / "book.json").pron_env()
        self.man, self.qa = [], []
        for jid, ch, it in iter_items(chapters):
            wav = self.src / "parts" / f"{jid}.wav"
            with wave.open(str(wav), "wb") as f:
                f.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
                f.writeframes(bytes(96000))
            rec = dict(it, chapter=ch, section=0, id=jid, sr=48000, dur=1, model=str(model),
                       backend="voxcpm", text_sha1=sha1_text(it["text"]),
                       spoken_sha1=sha1_text(apply(it["text"], env=env)),
                       model_mtime=time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(model.stat().st_mtime)),
                       ref_sha1=sha1_file(voice.ref), prompt_sha1=sha1_text("样本"),
                       pron_sha1=sha1_file(voice.pron_json), pron_mode="voxcpm",
                       params=dict(steps=10, cfg=2., vox_dtype="float16", vox_seed="chunk",
                                   fixed_seed=1234, device="auto", short_ratio=.7, runaway_ratio=2.5))
            self.man.append(rec)
            self.qa.append(score(dict(rec, qa_key=qa_key(rec, wav, self.opts)), it["text"], 1, self.opts))
        self.jid = self.man[0]["id"]
        self.wav = self.src / "parts" / f"{self.jid}.wav"
        for name, rows in (("qa", self.qa), ("manifest", self.man)):
            (self.src / (name + ".jsonl")).write_text(
                "".join(json.dumps(r) + "\n" for r in rows), "utf-8")

    def append(self, name, row):
        with (self.src / f"{name}.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")

    def test_cli_only_unchanged_takes_not_completion_records(self):
        before = self.wav.read_bytes()
        with patch.object(sys, "argv", ["cli", "--book", str(self.book.path),
                                        "reuse", "--from-run", self.old.name]):
            cli.main()
        summary = json.loads((self.dst / "reuse.json").read_text("utf8"))
        self.assertEqual(summary, dict(from_run=self.old.name, reused=1, total=5, chapters={"1": 1}))
        self.assertEqual(latest_records(self.dst / "manifest.jsonl"), {self.jid: self.man[0]})
        self.assertEqual(latest_records(self.dst / "qa.jsonl"), {self.jid: self.qa[0]})
        files = list((self.dst / "parts").iterdir())
        self.assertEqual([p.read_bytes() for p in files], [before])
        self.assertFalse(files[0].samefile(self.wav))
        self.assertFalse((self.new / "verified.json").exists())
        self.assertFalse((self.dst / "qa_summary.json").exists())
        self.assertTrue((self.dst / "pron_audit.json").exists())
        with self.assertRaises(FileExistsError):
            reuse.reuse(self.book, self.old.name)
        self.assertEqual(self.wav.read_bytes(), before)

    def test_existing_destination_rejected_before_publication(self):
        for name in ("parts/test.wav", "qa.jsonl", "listened.jsonl", "manifest.jsonl"):
            path = self.dst / name
            path.write_bytes(b"fixture")
            with self.assertRaises(FileExistsError):
                reuse.reuse(self.book, self.old.name)
            self.assertEqual(path.read_bytes(), b"fixture")
            path.unlink()

    def test_normal_workers_accept_verified_take_without_loading_models(self):
        reuse.reuse(self.book, self.old.name)
        book = self.book
        args = ["--build", str(book.build), "--out", str(book.out), "--ids", self.jid]
        with patch.dict(os.environ, book.pron_env()), patch.object(synth, "load_engine") as load:
            with patch.object(sys, "argv", ["synth", *args, "--voice", book.narrator,
                                            "--ref", str(book.ref), "--model", str(book.model),
                                            "--voice-map", str(book.ensure_voice_map())]):
                synth.main()
            load.assert_not_called()
            with patch.object(sys, "argv", ["qa", *args]), patch.dict(sys.modules, faster_whisper=None):
                qa_book.main()
        self.assertEqual(json.loads((self.dst / "qa_summary.json").read_text("utf8"))["checked"], 1)

    def test_bad_evidence_is_never_promoted(self):
        for field in ("prompt_sha1", "model_mtime", "ref_sha1", "spoken_sha1", "text_sha1", "params"):
            self.append("manifest", dict(self.man[0], **{field: "changed"}))
            self.assertEqual(reuse.reuse(self.book, self.old.name)["reused"], 0, field)
            (self.dst / "reuse.json").unlink()
        self.append("manifest", self.man[0])
        for changes in (dict(qa_key="wrong"), dict(flags=["short"]), dict(asr="换词")):
            self.append("qa", dict(self.qa[0], **changes))
            self.assertEqual(reuse.reuse(self.book, self.old.name)["reused"], 0)
            (self.dst / "reuse.json").unlink()
        self.append("qa", self.qa[0])
        self.wav.write_bytes(self.wav.read_bytes()[:-2] + b"ab")
        self.assertEqual(reuse.reuse(self.book, self.old.name)["reused"], 0)
        (self.dst / "reuse.json").unlink()
        self.wav.write_bytes(self.wav.read_bytes()[:-2])
        self.append("qa", dict(self.qa[0], qa_key=qa_key(self.man[0], self.wav, self.opts)))
        self.assertEqual(reuse.reuse(self.book, self.old.name)["reused"], 0)
        (self.dst / "reuse.json").unlink()
        self.wav.unlink()
        self.assertEqual(reuse.reuse(self.book, self.old.name)["reused"], 0)

    def test_only_exact_listened_row_transfers_for_rechecking(self):
        job = dict(self.man[0], qa_key=self.qa[0]["qa_key"])
        result = score(job, "离原", 1, self.opts)
        heard = dict(listened=True, reason="已复听")
        self.append("qa", dict(result, flags=[], raw_flags=result["flags"], reviewed=heard))
        review = dict(heard, id=self.jid, qa_key=job["qa_key"], asr="离原", text=job["text"],
                      sha256=hashlib.sha256(self.wav.read_bytes()).hexdigest())
        for bad in ({}, dict(review, sha256="stale"), dict(review, asr="离元")):
            if bad:
                self.append("listened", bad)
            self.assertEqual(reuse.reuse(self.book, self.old.name)["reused"], 0)
            (self.dst / "reuse.json").unlink()
        self.append("listened", review)
        self.assertEqual(reuse.reuse(self.book, self.old.name)["reused"], 1)
        self.assertEqual(latest_records(self.dst / "listened.jsonl"), {self.jid: review})
        self.assertTrue(latest_records(self.dst / "qa.jsonl")[self.jid]["reviewed"])

    def test_reject_other_layout_or_edited_text(self):
        for bad in ("..", "../" + self.old.name, self.new.name, self.old.name.upper(), ""):
            with self.assertRaises(ValueError):
                reuse.reuse(self.book, bad)
        path = self.old / "book.json"
        data = json.loads(path.read_text("utf-8"))
        save(path, dict(data, out=str(self.dst)))
        with self.assertRaises(ValueError):
            reuse.reuse(self.book, self.old.name)
        save(path, data)
        save(self.old / "build" / "chapters.json", [])
        with self.assertRaises(ValueError):
            reuse.reuse(self.book, self.old.name)

    def test_reading_copy_change_invalidates_whole_chapter(self):
        chapters = self.book.chapters()
        chapters[0]["sections"][0]["items"][-1]["text"] = "断句改动。"
        save(self.old / "build" / "chapters.json", chapters)
        self.assertEqual(reuse.reuse(self.book, self.old.name)["reused"], 0)
        self.assertFalse((self.dst / "manifest.jsonl").exists())

    def test_linked_source_is_rejected(self):
        try:
            os.link(self.wav, self.old / "alias.wav")
        except PermissionError:
            # Restricted Windows accounts may not be able to create a hard link.
            linked = SimpleNamespace(st_mode=self.wav.stat().st_mode, st_nlink=2)
            with patch.object(Path, "lstat", return_value=linked), self.assertRaises(ValueError):
                reuse._local(self.wav.parent, self.wav.name)
            return
        with self.assertRaises(ValueError):
            reuse.reuse(self.book, self.old.name)

    def test_interruption_never_exposes_unverified_manifest(self):
        publish = reuse._publish
        def interrupt(src, dst):
            if src.name == "manifest.jsonl":
                raise InterruptedError
            publish(src, dst)
        with patch.object(reuse, "_publish", interrupt), self.assertRaises(InterruptedError):
            reuse.reuse(self.book, self.old.name)
        self.assertFalse((self.dst / "manifest.jsonl").exists())
        self.assertFalse((self.dst / "reuse.json").exists())
