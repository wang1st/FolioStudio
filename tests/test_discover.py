"""Use synthetic, non-runnable interpreters and sparse local model fixtures."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from folio.discover import base_pythons, discover


WIN = os.name == "nt"
FFMPEG = "ffmpeg.exe" if WIN else "ffmpeg"
PYTHON = "Scripts/python.exe" if WIN else "bin/python"
SITE = "Lib/site-packages" if WIN else "lib/python3.12/site-packages"


def write(path, text="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def executable(path):
    write(path, "never run this file").chmod(0o755)
    return path


def python(prefix, *, synth=True, qa=True):
    packages = ["numpy"]
    site = prefix / SITE
    write(site / "soundfile.py")
    if synth:
        packages.extend(("torch", "torchaudio", "librosa", "PIL"))
        write(site / "voxcpm/model/voxcpm2.py")
    if qa:
        packages.extend(("faster_whisper", "ctranslate2", "pypinyin", "soxr"))
    for package in packages:
        write(site / package / "__init__.py")
    return executable(prefix / PYTHON)


def model(path, *, asr=False):
    write(path / "config.json", "{}" if asr else '{"architecture":"voxcpm2"}')
    write(path / "tokenizer.json")
    if asr:
        write(path / "vocabulary.json")
    for name in ("model.bin",) if asr else ("model.safetensors", "audiovae.pth"):
        with (path / name).open("wb") as stream:
            stream.truncate(1024**2)
    return path


def cache(path, name="large-v3"):
    repo = path / "hub" / f"models--Systran--faster-whisper-{name}"
    ref = write(repo / "refs/main", "a" * 40)
    return ref, model(repo / "snapshots" / ("a" * 40), asr=True)


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "便携工作区"
        self.home.mkdir()

    def scan(self, prefs=None, **env):
        return discover(self.home, prefs or {}, roots=[self.root], environ=env)

    def test_existing_split_installations_are_reused_without_execution(self):
        py = python(self.root / "voxcpm/.venv", qa=False)
        qa = python(self.root / "audio2/.venv", synth=False)
        vox = model(self.root / "voxcpm/models/VoxCPM2")
        ff = executable(self.root / "ffmpeg/bin" / FFMPEG)
        hf = self.root / "huggingface"
        cache(hf)
        prefs = {"asr_model": "large-v3", "default_tempo": 0.82}
        with patch("subprocess.Popen", side_effect=AssertionError):
            report = self.scan(prefs)
        self.assertEqual(prefs, {"asr_model": "large-v3", "default_tempo": 0.82})
        self.assertEqual(report["missing"], {})
        self.assertEqual(
            report["updates"],
            dict(
                python=str(py),
                qa_python=str(qa),
                model=str(vox),
                ffmpeg=str(ff),
                hf_home=str(hf),
            ),
        )
        repeated = self.scan(prefs | report["updates"])
        for field in ("updates", "suggestions", "missing"):
            self.assertEqual(repeated[field], {})

    def test_managed_standalone_models_need_no_cache(self):
        runtime = self.home / "runtime"
        py = python(runtime / "venv")
        vox = model(runtime / "models/VoxCPM2")
        asr = model(runtime / "models/faster-whisper-large-v3", asr=True)
        ff = executable(runtime / "bin" / FFMPEG)
        old = {"hf_home": str(self.root / "missing"), "asr_model": "large-v3"}
        cache(self.root / "huggingface")
        with patch("folio.discover.base_pythons", side_effect=AssertionError):
            report = self.scan(old)
        self.assertEqual(report["missing"], {})
        self.assertEqual(report["suggestions"], {})
        self.assertEqual(
            report["updates"],
            dict(
                python=str(py),
                qa_python=str(py),
                model=str(vox),
                asr_model=str(asr),
                ffmpeg=str(ff),
            ),
        )
        with patch("pathlib.Path.cwd", return_value=asr):
            self.assertEqual(self.scan(old | report["updates"])["missing"], {})

    def test_environment_and_valid_or_stale_manual_settings(self):
        py = python(self.root / "计算环境")
        qa = python(self.root / "质检环境", synth=False)
        ff = executable(self.root / "tools" / FFMPEG)
        vox = model(self.root / "合成模型")
        asr = model(self.root / "质检模型", asr=True)
        env = dict(
            VIRTUAL_ENV=str(py.parents[1]),
            FOLIO_QA_PYTHON=str(qa),
            FFMPEG_BINARY=str(ff),
            VOXCPM_MODEL=str(vox),
            FOLIO_ASR_MODEL=str(asr),
        )
        report = self.scan({"qa_python": str(py)}, **env)
        self.assertNotIn("qa_python", report["updates"])
        self.assertEqual(report["missing"], {})
        stale = {
            k: str(self.root / "无效")
            for k in ("python", "qa_python", "model", "asr_model", "ffmpeg")
        }
        report = self.scan(stale, **env)
        self.assertEqual(report["updates"], {})
        self.assertEqual(set(report["missing"]), set(stale))
        self.assertEqual(
            report["suggestions"],
            dict(
                python=str(py),
                qa_python=str(qa),
                ffmpeg=str(ff),
                model=str(vox),
                asr_model=str(asr),
            ),
        )

    def test_loader_requires_active_revision_files_and_correct_model(self):
        hf = self.root / "custom"
        ref, path = cache(hf, "small")
        self.assertIn("asr_model", self.scan(HF_HOME=str(hf))["missing"])
        prefs = {"asr_model": "small"}
        self.assertEqual(
            self.scan(prefs, HF_HOME=str(hf))["updates"], {"hf_home": str(hf)}
        )
        for invalid in ("b" * 40, "../outside", ""):
            write(ref, invalid)
            self.assertIn("asr_model", self.scan(prefs, HF_HOME=str(hf))["missing"])
        write(ref, "a" * 40)
        write(path / "model.bin", "git-lfs pointer")
        self.assertIn("asr_model", self.scan(prefs, HF_HOME=str(hf))["missing"])

    def test_stale_cache_suggests_correct_root_and_keeps_model_id(self):
        cache(self.root / "huggingface")
        report = self.scan({"hf_home": str(self.root / "old"), "asr_model": "large-v3"})
        self.assertEqual(report["updates"], {})
        self.assertIn("hf_home", report["missing"])
        self.assertEqual(
            report["suggestions"], {"hf_home": str(self.root / "huggingface")}
        )

    def test_explicit_nondefault_id_never_switches_to_a_different_model(self):
        model(self.home / "runtime/models/faster-whisper-large-v3", asr=True)
        prefs = {"asr_model": "small"}
        self.assertIn("asr_model", self.scan(prefs)["missing"])
        small = model(self.root / "models/faster-whisper-small", asr=True)
        report = self.scan(prefs)
        self.assertNotIn("asr_model", report["updates"])
        self.assertEqual(report["suggestions"], {"asr_model": str(small)})

    def test_nonstandard_hub_location_and_override(self):
        root = self.root / "models-cache"
        _, path = cache(root)
        hub = root / "hub"
        report = self.scan(HF_HUB_CACHE=str(hub))
        self.assertEqual(
            report["updates"], {"asr_model": "large-v3", "hf_home": str(root)}
        )
        # A higher-priority hub variable points elsewhere. The id would fail offline.
        report = self.scan(HF_HOME=str(root), HF_HUB_CACHE=str(self.home))
        self.assertEqual(report["updates"], {"asr_model": str(path)})

    def test_reject_incomplete_environment_and_wrong_model(self):
        partial = self.home / "venv"
        python(partial, synth=False)
        (partial / SITE / "pypinyin/__init__.py").unlink()
        vox = model(self.home / "models/VoxCPM2")
        write(vox / "config.json", '{"architecture":"voxcpm"}')
        report = self.scan()
        self.assertEqual(report["updates"], {})
        self.assertEqual(
            set(report["missing"]),
            {"python", "qa_python", "ffmpeg", "model", "asr_model"},
        )

    def test_no_cwd_relative_parent_device_or_network_search(self):
        folder = python(self.root / "untrusted").parent
        executable(folder / FFMPEG)
        with patch("pathlib.Path.cwd", return_value=folder):
            env = {
                "PATH": os.pathsep.join(
                    (
                        "",
                        ".",
                        str(folder),
                        str(folder / ".." / folder.name),
                        "//host/share",
                        "//?/device",
                        "relative",
                    )
                )
            }
            self.assertEqual(base_pythons(env), [])
            report = self.scan(VOXCPM_MODEL=".", FOLIO_ASR_MODEL="//host/share", **env)
        self.assertEqual(report["updates"], {})

    @unittest.skipIf(WIN, "POSIX virtual environments use symlinked interpreters")
    def test_symlink_preserves_virtual_environment(self):
        py = python(self.home / ".venv")
        target = executable(self.root / "system/python3.12")
        py.unlink()
        py.symlink_to(target)
        self.assertEqual(self.scan()["updates"]["python"], str(py))
