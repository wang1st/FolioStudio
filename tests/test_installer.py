"""Exercise the setup workflow entirely offline with simulated child processes."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from folio import installer


def executable(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"test executable")
    path.chmod(0o755)
    return path


class InstallerTests(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root = Path(area.name).resolve()
        self.home = root / "工作 区"
        self.home.mkdir()
        self.runtime = self.home / "runtime"
        self.venv = self.runtime / "venv"
        self.python = self.venv / installer._BIN / ("python" + installer._EXE)
        self.ffmpeg = self.runtime / "bin" / ("ffmpeg" + installer._EXE)
        self.base = executable(root / "system" / self.python.name)
        self.uv = executable(root / "app" / "tools" / ("uv" + installer._EXE))
        self.messages = []
        self.commands = []
        self.status = lambda cmd: 0
        self.process = self.enterContext(
            patch.object(subprocess, "Popen", side_effect=self.launch)
        )
        self.bundled_uv = installer._uv
        self.find_uv = self.enterContext(
            patch.object(installer, "_uv", return_value=self.uv)
        )
        self.gpu = self.enterContext(
            patch.object(installer, "_nvidia", return_value=None)
        )
        self.bases = self.enterContext(
            patch.object(installer, "base_pythons", return_value=[self.base])
        )

    def launch(self, cmd, **kwargs):
        self.commands.append(cmd)
        self.assertNotIn("shell", kwargs)
        if "venv" in cmd:
            executable(self.python)
        if "imageio-ffmpeg==0.6.0" in cmd:
            lib = "Lib" if os.name == "nt" else "lib/python3.12"
            executable(
                self.venv / lib / "site-packages/imageio_ffmpeg/binaries/ffmpeg-test"
            )
        status = self.status(cmd)
        return Mock(returncode=status, **{"poll.return_value": status})

    def install(self, *keys, cancelled=lambda: False):
        return installer.install_runtime(
            self.home, set(keys), self.messages.append, cancelled
        )

    def verify(self, **prefs):
        return installer.verify_runtime(
            self.home, prefs, self.messages.append, lambda: False
        )

    def test_only_selected_components_use_an_isolated_interpreter(self):
        before = self.base.read_bytes()
        with patch.dict(
            os.environ,
            {
                "UV_SYSTEM_PYTHON": "1",
                "PYTHONPATH": "private",
                "HF_TOKEN": "private",
                "PIP_TARGET": "unsafe",
            },
        ):
            result = self.install("python", "qa_python", "model", "ffmpeg")
        self.assertEqual(
            result,
            {
                "python": str(self.python),
                "qa_python": str(self.python),
                "ffmpeg": str(self.ffmpeg),
            },
        )
        create = next(cmd for cmd in self.commands if "venv" in cmd)
        self.assertIn(str(self.base), create)
        self.assertIn("--no-python-downloads", create)
        deps = next(cmd for cmd in self.commands if "install" in cmd)
        self.assertEqual(deps[deps.index("--python") + 1], str(self.python))
        self.assertTrue(
            {
                "numpy>=1.26,<3",
                "voxcpm==2.0.3",
                "torch==2.6.0",
                "torchaudio==2.6.0",
                "faster-whisper>=1.2,<2",
                "Pillow>=10.3,<14",
                "imageio-ffmpeg==0.6.0",
            }.issubset(deps)
        )
        self.assertIn("libmp3lame", self.commands[-1])
        self.assertIn("48000", self.commands[-1])
        self.assertIn("320k", self.commands[-1])
        self.assertEqual(self.commands[-1][-1], os.devnull)
        self.assertEqual(before, self.base.read_bytes())
        self.assertIn("就绪", self.messages[-1])
        self.assertIn("验证语音合成", (self.runtime / "install.log").read_text("utf8"))
        for call in self.process.call_args_list:
            env = call.kwargs["env"]
            self.assertFalse(
                {"UV_SYSTEM_PYTHON", "PYTHONPATH", "HF_TOKEN", "PIP_TARGET"}
                & env.keys()
            )
            self.assertEqual(env["UV_PYTHON_INSTALL_DIR"], str(self.runtime / "python"))
            self.assertEqual(call.kwargs["cwd"], self.runtime)

    def test_torch_pair_follows_capability_and_driver(self):
        if os.name == "nt":
            self.enterContext(
                patch.object(
                    installer.sysconfig, "get_platform", return_value="win-amd64"
                )
            )
        else:
            self.enterContext(
                patch.object(os, "uname", return_value=Mock(machine="x86_64"))
            )
        with patch.object(sys, "platform", "linux"):
            for gpu, backend, version in (
                (None, "cpu", "2.6.0"),
                ((8.6, (510, 0)), "cpu", "2.6.0"),
                ((7.5, (610, 88)), "cu124", "2.6.0"),
                ((12.0, (560, 0)), "cpu", "2.6.0"),
                ((12.0, (610, 88)), "cu128", "2.7.1"),
            ):
                self.gpu.return_value = gpu
                self.assertEqual(
                    installer._torch_args(self.runtime),
                    [
                        "--torch-backend",
                        backend,
                        "torch==" + version,
                        "torchaudio==" + version,
                    ],
                )
        with patch.object(sys, "platform", "darwin"):
            self.assertEqual(
                installer._torch_args(self.runtime),
                ["torch==2.6.0", "torchaudio==2.6.0"],
            )

    def test_managed_python_and_qa_only(self):
        self.status = lambda cmd: int(cmd[0] == str(self.base))
        self.assertEqual(self.install("qa_python"), {"qa_python": str(self.python)})
        self.assertIn("--managed-python", self.commands[1])
        self.assertIn("3.12", self.commands[1])
        deps = next(cmd for cmd in self.commands if "install" in cmd)
        self.assertIn("faster-whisper>=1.2,<2", deps)
        self.assertFalse(
            any(p.startswith(("torch", "voxcpm", "librosa", "imageio-")) for p in deps)
        )

    def test_missing_tools_give_an_action_without_terminal_commands(self):
        self.find_uv.return_value = None
        self.bases.return_value = []
        with self.assertRaisesRegex(RuntimeError, "完整桌面包"):
            self.install("python")
        self.process.assert_not_called()

    def test_source_bootstrap_installs_uv_only_in_new_environment(self):
        self.find_uv.return_value = None
        self.install("ffmpeg")
        pip = next(cmd for cmd in self.commands if "-m" in cmd and "pip" in cmd)
        self.assertEqual(pip[0], str(self.python))
        self.assertIn("--isolated", pip)
        self.assertFalse(any("voxcpm" in str(cmd) for cmd in self.commands))

    def test_offline_noop_and_early_cancel(self):
        self.assertEqual(self.install("model"), {})
        with self.assertRaises(InterruptedError):
            self.install("ffmpeg", cancelled=lambda: True)
        self.process.assert_not_called()
        self.assertFalse(self.runtime.exists())

    def test_cancel_stops_worker(self):
        self.status = lambda cmd: None
        with (
            patch.object(installer, "_stop") as stop,
            self.assertRaises(InterruptedError),
        ):
            self.install("python", cancelled=lambda: bool(self.commands))
        stop.assert_called_once()
        self.assertEqual(len(self.commands), 1)

    def test_bad_encoder_does_not_replace_previous_binary_and_can_retry(self):
        executable(self.ffmpeg).write_bytes(b"previous")
        (self.ffmpeg.parent / ".folio-ffmpeg").write_text(installer.digest(self.ffmpeg))
        self.status = lambda cmd: int("libmp3lame" in cmd)
        with self.assertRaisesRegex(RuntimeError, "MP3"):
            self.install("ffmpeg")
        self.assertEqual(self.ffmpeg.read_bytes(), b"previous")
        self.status = lambda cmd: 0
        self.assertEqual(self.install("ffmpeg"), {"ffmpeg": str(self.ffmpeg)})
        self.assertEqual(self.ffmpeg.read_bytes(), b"test executable")
        self.assertEqual(sum("venv" in cmd for cmd in self.commands), 1)

    def test_existing_unowned_and_hard_linked_files_are_preserved(self):
        executable(self.ffmpeg)
        with self.assertRaisesRegex(RuntimeError, "保护已有文件"):
            self.install("ffmpeg")
        (self.ffmpeg.parent / ".folio-ffmpeg").write_text(installer.digest(self.ffmpeg))
        stat = Path.stat

        def linked(path, **kwargs):
            info = stat(path, **kwargs)
            return (
                Mock(wraps=info, st_nlink=2, st_mode=info.st_mode)
                if path == self.ffmpeg
                else info
            )

        with (
            patch.object(Path, "stat", linked),
            self.assertRaisesRegex(RuntimeError, "保护已有文件"),
        ):
            self.install("ffmpeg")
        self.process.assert_not_called()

    def test_unmanaged_existing_environment_is_never_modified(self):
        executable(self.python)
        with self.assertRaisesRegex(RuntimeError, "保护已有环境"):
            self.install("qa_python")
        self.process.assert_not_called()
        self.assertFalse((self.venv / ".folio-managed").exists())

    def test_verify_uses_main_python_for_blank_qa_and_never_logs(self):
        ffmpeg = executable(self.home / self.ffmpeg.name)
        self.status = lambda cmd: int("faster_whisper" in cmd[-1])
        issues = self.verify(python=str(self.base), qa_python="", ffmpeg=str(ffmpeg))
        self.assertEqual(set(issues), {"qa_python"})
        self.assertEqual(
            [cmd[0] for cmd in self.commands], [str(self.base)] * 2 + [str(ffmpeg)]
        )
        self.assertFalse(self.runtime.exists())
        self.assertEqual(list(self.home.iterdir()), [ffmpeg])
        self.status = lambda cmd: 0
        self.assertEqual(self.verify(python=str(self.base), ffmpeg=str(ffmpeg)), {})

    def test_verify_rejects_bad_paths_before_launch(self):
        bad = executable(self.home / "wrong-name")
        issues = self.verify(
            python=str(bad), qa_python="//server/python", ffmpeg="ffmpeg"
        )
        self.assertEqual(set(issues), {"python", "qa_python", "ffmpeg"})
        self.assertEqual(self.verify(), issues)
        self.process.assert_not_called()

    def test_bundle_layout_and_manifest_restrictions(self):
        app = self.uv.parent.parent
        manifest = app / "engine"
        manifest.mkdir()
        (manifest / "requirements-base.txt").write_text("numpy>=1.26,<3")
        full = manifest / "requirements.txt"
        full.write_text("-r requirements-base.txt\nvoxcpm==2.0.3")
        with patch.object(installer, "ENGINE", self.home):
            for name in ("FolioStudio", "FolioStudio.app/Contents/MacOS/FolioStudio"):
                with patch.object(sys, "executable", str(app / name)):
                    self.assertEqual(installer._app_dir(), app)
                    self.assertEqual(self.bundled_uv(), self.uv)
                    self.assertEqual(
                        installer._requirements({"python"})[-2:],
                        ["numpy>=1.26,<3", "voxcpm==2.0.3"],
                    )
            full.write_text("--index-url https://invalid.example")
            with patch.object(sys, "executable", str(app / "FolioStudio")):
                with self.assertRaisesRegex(RuntimeError, "清单"):
                    installer._requirements({"python"})
