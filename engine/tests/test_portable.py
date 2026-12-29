"""Run the portable CLI with temporary inputs, real FFmpeg and no model downloads."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import soundfile as sf

import assemble
from pipeline import cli
from pipeline.build import build_book
from pipeline.config import Book, WORK
from pipeline.records import iter_items, latest_records
from pipeline.run import status
import synth


def tone(hz):
    time = np.arange(48000 * 3) / 48000
    return (.15 * np.sin(2 * np.pi * hz * time)).astype("float32")


class PortableEngine(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="听书 test ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.path = self.root / "book.json"
        self.path.write_text(json.dumps({
            "title": "两段测试", "engine": {"device": "cpu"},
            "voice": {"ref": "voice.wav", "prompt_text": "示例。"},
            "assembly": {"profile": "warm"},
            "hf_home": "cache", "ffmpeg": shutil.which(assemble.ffmpeg_exe()),
        }), encoding="utf-8-sig")
        self.book = Book.load(self.path)
        sf.write(self.book.ref, tone(150), 48000)
        self.book.text_dir.mkdir()
        for i, text in enumerate(("银行门口有一排树。", "音乐响了起来。"), 1):
            (self.book.text_dir / f"0{i}_第{i}篇.txt").write_text(text, encoding="utf-8")

    def command(self, *args, rc=0):
        result = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-m", "pipeline.cli", "--book",
             str(self.path), *args], cwd=WORK, capture_output=True, encoding="utf-8",
            env=dict(os.environ, HF_HUB_OFFLINE="1", CUDA_VISIBLE_DEVICES=""), timeout=60)
        self.assertEqual(result.returncode, rc, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def test_local_only_model_loader(self):
        choose = object()
        v2 = SimpleNamespace(pick_runtime_dtype=choose)
        utils = SimpleNamespace(auto_select_device=lambda: "cpu")
        package = SimpleNamespace(voxcpm2=v2, utils=utils)

        def load(path, **kwargs):
            self.assertEqual(path, str(self.root))
            self.assertTrue(kwargs["local_files_only"])
            self.assertFalse(kwargs["load_denoiser"])
            precision = v2.pick_runtime_dtype(kwargs["device"], "float16")
            return SimpleNamespace(tts_model=(kwargs["device"], precision))

        root = SimpleNamespace(VoxCPM=SimpleNamespace(from_pretrained=load), model=package)
        modules = {"voxcpm": root, "voxcpm.model": package, "voxcpm.model.voxcpm2": v2,
                   "voxcpm.model.utils": utils}
        with patch.dict(sys.modules, modules):
            for device, expected in (("auto", ("cpu", "float32")), ("mps", ("mps", "float32")),
                                     ("cuda", ("cuda", "float16"))):
                self.assertEqual(synth.load_voxcpm(self.root, device, "float16"), expected)
                self.assertIs(v2.pick_runtime_dtype, choose)
            with self.assertRaises(FileNotFoundError):
                synth.load_voxcpm(self.root / "absent", "cpu", "float16")

    def test_config_and_voice_are_portable(self):
        self.assertEqual(self.book.env()["HF_HOME"], str(self.root / "cache"))
        self.assertEqual(self.book.pron_json, WORK / "pron_xy.json")
        self.assertEqual(self.book.pron_extra, WORK / "pron_voxcpm_extra.json")
        self.assertEqual(self.book.ref, self.root / "voice.wav")
        self.assertEqual((self.book.bitrate, self.book.out_sr, self.book.tempo), ("320k", 48000, .82))
        mapping = self.book.ensure_voice_map()
        self.assertEqual(mapping.parent, self.root / "out")
        self.assertEqual(json.loads(mapping.read_text("utf-8")),
                         {"旁白": {"ref": str(self.book.ref), "prompt_text": "示例。"}})
        self.assertFalse(Book({"narrator": "旁白"}).warm)

    def synthesize(self, hz, *args):
        # Replace just the expensive backends. Run CLI parsing, worker arguments,
        # pronunciation, manifest, WAV replacement and cache validation unchanged.
        def worker(cmd, *, cwd, env):
            self.assertEqual(env["HF_HOME"], str(self.root / "cache"))
            self.assertEqual(cwd, str(WORK))
            with patch.object(sys, "argv", cmd[4:]), patch.dict(os.environ, env):
                synth.main()
            return subprocess.CompletedProcess(cmd, 0)

        audio = tone(hz) if hz else None
        with (patch.object(sys, "argv", ["cli", "--book", str(self.path), "synth", *args]),
              patch.dict(os.environ, HF_HUB_OFFLINE="1"),
              patch("pipeline.run.subprocess.run", side_effect=worker),
              patch.object(synth, "load_engine", return_value=(object(), 48000)),
              patch.object(synth, "prepare_voices", return_value=({"旁白": None}, {})),
              patch.object(synth, "generate_checked", return_value=(audio, hz, "fixture")) as call,
              redirect_stdout(StringIO()), self.assertRaises(SystemExit) as exit_info):
            cli.main()
        self.assertEqual(exit_info.exception.code, 0 if hz else 2)
        return call.call_count

    def test_ids_redo_and_atomic_failure(self):
        build_book(self.book, log=lambda _: None)
        target = "02_000_00000"
        self.assertEqual(self.synthesize(150, "--ids", target), 1)
        self.assertEqual(self.synthesize(150, "--ids", target), 0)
        self.assertIn("nothing to do", self.command("synth", "--ids", target))
        self.assertIn("Unknown clip", self.command("synth", "--ids", target + ",unknown", rc=1))
        self.assertEqual(self.synthesize(175, "--ids", target, "--redo"), 1)
        rows = latest_records(self.book.out / "manifest.jsonl")
        self.assertEqual(set(rows), {target})
        self.assertEqual(rows[target]["f0"], 175)
        self.assertIn("redo_seed", rows[target])
        wav = self.book.out / "parts" / f"{target}.wav"
        before = wav.read_bytes()
        self.assertEqual(self.synthesize(None, "--ids", target, "--redo"), 1)
        self.assertEqual(before, wav.read_bytes())
        self.assertEqual(rows, latest_records(self.book.out / "manifest.jsonl"))

    def test_build_audit_and_targeted_qa(self):
        self.command("build")
        self.command("pron")
        self.assertIn("unknown chapter", self.command("synth", "--chapters", "1,98", rc=2))
        texts = [item["text"] for _, _, item in iter_items(self.book.chapters())]
        self.assertEqual(texts, ["银行门口有一排树。", "音乐响了起来。"])
        audit = json.loads((self.book.out / "pron_audit.json").read_text("utf-8"))
        self.assertGreater(audit["rule_hits"], 0)
        self.command("qa", "--ids", "02_000_00000", "--redo", rc=2)
        flags = latest_records(self.book.out / "qa_flagged.jsonl")
        self.assertEqual(set(flags), {"02_000_00000"})
        self.assertEqual(flags["02_000_00000"]["flags"], ["missing"])

    @unittest.skipUnless(shutil.which(assemble.ffmpeg_exe()), "FFmpeg not installed")
    def test_real_loudness_encoding_tags_and_decode(self):
        self.command("build")
        self.assertEqual(self.synthesize(160), 2)
        self.command("assemble")
        # Simulate an interruption after assembly. Complete tags by resuming.
        self.command("all", "--no-qa")
        before = [p.stat().st_mtime_ns for p in sorted(self.book.dest.glob("*.mp3"))]
        self.command("build")
        self.command("all", "--no-qa")
        self.assertEqual(before, [p.stat().st_mtime_ns for p in sorted(self.book.dest.glob("*.mp3"))])
        self.assertIn("第2篇", self.command("status"))
        tracks = status(self.book)
        self.assertEqual(len(tracks), 2)
        for row in tracks:
            self.assertTrue(row["mp3"])
            info = sf.info(row["mp3"])
            self.assertEqual((info.samplerate, info.channels), (48000, 1))
            decoded = assemble.run_ffmpeg("-v", "error", "-xerror", "-i", row["mp3"],
                                          "-map", "0:a:0", "-f", "null", "-")
            self.assertEqual(decoded.returncode, 0)
            tags = assemble.run_ffmpeg("-v", "error", "-i", row["mp3"],
                                       "-f", "ffmetadata", "-").stdout
            self.assertIn("album=两段测试", tags)
            self.assertIn("artist=旁白", tags)
