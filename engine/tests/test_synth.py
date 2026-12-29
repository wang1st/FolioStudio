"""Check synthesis, retries and caching without loading a model or touching a real book."""
from contextlib import ExitStack, redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import zlib

import numpy as np
import soundfile as sf

import f0fix_worker
import synth


class SynthesisTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.manifest = self.root / "manifest.jsonl"
        self.jid = "02_000_00001"
        self.wav = self.root / "parts" / (self.jid + ".wav")
        self.args = ["synth.py", "--build", tmp.name, "--out", tmp.name,
                     "--ref", str(self.root / "ref.wav"), "--voice", "张",
                     "--chapters", "2"]
        chapters = [{"index": i, "title": "标题", "sections": [{"items": [
            {"text": text, "kind": "text"} for text in ["甲乙", "丙丁", "戊己"]
        ]}]} for i in (1, 2)]
        (self.root / "chapters.json").write_text(json.dumps(chapters), encoding="utf-8")
        self.tts = Mock()
        self.audio = np.full(8000, .1, np.float32)
        self.tts.generate_with_prompt_cache.return_value = self.audio, None, None
        self.torch = Mock()
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(sys.modules, torch=self.torch))
        stack.enter_context(patch.dict(os.environ, PRON_MODE="voxcpm", PRON_JSON=""))
        stack.enter_context(redirect_stdout(io.StringIO()))

    def run_jobs(self, *options):
        with patch.object(sys, "argv", self.args + list(options)), \
             patch.object(synth, "load_engine", return_value=(self.tts, 8000)) as load:
            synth.main()
            return load.call_count

    def rows(self):
        return list(map(json.loads, self.manifest.read_text("utf-8").splitlines()))

    def test_targeted_resume_seed_and_spoken_cache(self):
        args = ["--ids", self.jid, "--vox-seed", "chunk", "--retry-index", "2"]
        with patch.object(synth, "apply_pronunciation", return_value="丙{ding1}") as annotate:
            self.assertEqual(self.run_jobs(*args), 1)
            annotate.assert_called_once_with("丙丁")
            self.assertEqual(self.run_jobs(*args), 0)
            annotate.return_value = "丙{zheng1}"
            self.assertEqual(self.run_jobs(*args), 1)
        before, after = self.rows()
        self.assertEqual(before["text"], "丙丁")
        self.assertEqual(after["qa_retry"], 2)
        self.assertEqual(after["spoken_sha1"], synth.sha1_text("丙{zheng1}"))
        self.assertEqual(sf.info(self.wav).frames, 8000)
        self.assertEqual(self.tts.generate_with_prompt_cache.call_count, 2)
        base = zlib.crc32(self.jid.encode()) & 0x7fffffff
        self.torch.manual_seed.assert_called_with((base + 2*104729 + 7919) & 0x7fffffff)

    def test_retry_preserves_phrase_across_cut(self):
        # The midpoint separates the two characters of 银行.
        parts = ["甲" * 54 + "银", "行" + "乙" * 54]
        target = "甲" * 54 + "{yin2}{hang2}" + "乙" * 54
        self.assertEqual(synth.split_text_balanced("".join(parts)), parts)
        with patch.object(sys, "argv", self.args), \
             patch.object(synth, "apply_pronunciation", return_value=target) as annotate:
            args = synth._parse_args()
            tts_call = self.tts.generate_with_prompt_cache
            tts_call.side_effect = [(np.ones(n), None, None) for n in (1000, 1000, 16000, 16000)]
            result = synth.generate_checked(self.tts, "".join(parts), None, None, args, 1000)
            self.assertEqual(result[2], "split")
            annotate.assert_called_once()
            self.assertEqual([c.kwargs["target_text"] for c in tts_call.call_args_list],
                             [target, target, "甲" * 54 + "{yin2}", "{hang2}" + "乙" * 54])

    def test_voice_and_params_invalidate_cache(self):
        with patch.object(synth, "apply_pronunciation", return_value="丙丁"):
            self.assertEqual(self.run_jobs("--ids", self.jid), 1)
            self.assertEqual(self.run_jobs("--ids", self.jid, "--voice", "李"), 1)
            args = ["--ids", self.jid, "--voice", "李", "--steps", "12"]
            self.assertEqual(self.run_jobs(*args), 1)
            self.assertEqual(self.run_jobs(*args), 0)
        self.assertEqual([r["voice"] for r in self.rows()], ["张", "李", "李"])

    def test_resume_after_partial_manifest_line(self):
        self.manifest.write_bytes(b'{"id":')
        with patch.object(synth, "apply_pronunciation", return_value="丙丁"):
            self.assertEqual(self.run_jobs("--ids", self.jid), 1)
            self.assertEqual(self.run_jobs("--ids", self.jid), 0)

    def test_exception_cancels_watchdog_without_commit(self):
        with patch.object(synth, "apply_pronunciation", return_value="甲乙"), \
             patch("synth.threading.Timer") as timer, \
             patch.object(synth, "generate_checked", side_effect=RuntimeError("stop")), \
             self.assertRaisesRegex(RuntimeError, "stop"):
            self.run_jobs("--ids", self.jid)
        timer.return_value.cancel.assert_called()
        self.assertEqual(self.rows(), [])
        self.assertFalse(self.wav.exists())

    def test_retry_keeps_pronunciation_together(self):
        for token in ("重{chong2}", "{zhong4}", "女{nü3}"):
            text = "甲" * 56 + token + "乙" * 56
            parts = synth.split_text_balanced(text)
            self.assertEqual(len(parts), 2)
            self.assertEqual("".join(parts), text)
            self.assertTrue(any(token in p for p in parts))
        with patch.dict(os.environ, PRON_INPUT="encoded"):
            self.assertAlmostEqual(synth.expected_dur("{zhong4}"*20), 20/3.4)

    def test_f0_rejects_stale_pronunciation_before_model_load(self):
        with patch.object(synth, "apply_pronunciation", return_value="丙丁"):
            self.run_jobs("--ids", self.jid)
        argv = self.args[:-2] + ["--ids", self.jid, "--target", "80"]
        with patch.object(sys, "argv", argv), patch.object(synth, "load_voxcpm") as load, \
             patch.object(synth, "apply_pronunciation", return_value="丙{zheng1}"), \
             self.assertRaisesRegex(ValueError, "pronunciation changed"):
            f0fix_worker.main()
        load.assert_not_called()

