import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import Request

from folio import model_install as models


class Response(io.BytesIO):
    def __init__(self, data, content_range=None):
        super().__init__(data)
        self.status = 206 if content_range else 200
        self.headers = {"Content-Range": content_range}


def files(**data):
    return {
        key: (len(value), hashlib.sha256(value).hexdigest())
        for key, value in data.items()
    }


class ModelInstallTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve() / "工作区"
        self.directory = self.home / "runtime" / "models"
        self.target = self.directory / "VoxCPM2"
        self.progress = []
        self.manifest = {
            "model": (
                "openbmb/VoxCPM2",
                "a" * 40,
                files(config=b"abc", weights=b"123456"),
            ),
            "asr_model": (
                "Systran/faster-whisper-large-v3",
                "b" * 40,
                files(asr=b"voice"),
            ),
        }
        self.open = self.enterContext(patch("urllib.request.OpenerDirector.open"))
        self.enterContext(patch.object(models.time, "sleep"))

    def install(self, *keys, cancelled=lambda: False):
        with patch.object(models, "_MODELS", self.manifest):
            return models.install_models(
                self.home, set(keys), self.progress.append, cancelled
            )

    def test_pins_match_advertised_sizes_and_exclude_code(self):
        self.assertEqual(
            models.MODEL_SIZES, {"model": 4960719513, "asr_model": 3090835702}
        )
        for _, revision, data in models._MODELS.values():
            self.assertRegex(revision, r"^[a-f0-9]{40}$")
            for name, (size, digest) in data.items():
                self.assertIn(
                    Path(name).suffix, {".json", ".safetensors", ".pth", ".bin"}
                )
                self.assertGreater(size, 0)
                self.assertRegex(digest, r"^[a-f0-9]{64}$")

    def test_no_download_without_selection_or_after_cancel(self):
        self.assertEqual(self.install("ffmpeg"), {})
        with self.assertRaises(InterruptedError):
            self.install("model", cancelled=lambda: True)
        self.assertFalse(self.home.exists())
        self.open.assert_not_called()

    def test_pinned_url_verified_models_and_offline_reuse(self):
        self.open.side_effect = [
            Response(b"abc"),
            Response(b"123456"),
            Response(b"voice"),
        ]
        self.assertEqual(
            self.install("model", "asr_model"),
            {
                "model": str(self.target),
                "asr_model": str(self.directory / "faster-whisper-large-v3"),
            },
        )
        self.assertEqual(
            self.open.call_args_list[0].args[0].full_url,
            "https://huggingface.co/openbmb/VoxCPM2/resolve/" + "a" * 40 + "/config",
        )
        self.assertEqual((self.target / "weights").read_bytes(), b"123456")
        self.assertEqual(self.install("model"), {"model": str(self.target)})
        self.assertEqual(self.open.call_count, 3)

    def test_cancellation_keeps_completed_files_and_resumes_partial(self):
        self.open.side_effect = [
            Response(b"abc"),
            Response(b"123456"),
            Response(b"456", "bytes 3-5/6"),
        ]
        with patch.object(models, "_CHUNK", 3), self.assertRaises(InterruptedError):
            self.install(
                "model", cancelled=lambda: "下载 weights · 50%" in self.progress
            )
        self.assertFalse(self.target.exists())
        self.assertEqual(
            next(self.directory.iterdir()).joinpath("weights").read_bytes(), b"123"
        )
        self.install("model")
        self.assertEqual(self.open.call_count, 3)
        self.assertEqual(self.open.call_args.args[0].get_header("Range"), "bytes=3-")
        self.assertEqual((self.target / "weights").read_bytes(), b"123456")

    def test_short_response_and_ignored_range_restart(self):
        self.open.side_effect = [Response(b"abc"), Response(b"12"), Response(b"123456")]
        self.install("model")
        self.assertEqual(self.open.call_args.args[0].get_header("Range"), "bytes=2-")
        self.assertEqual((self.target / "weights").read_bytes(), b"123456")

    def test_rejects_bad_range_and_oversized_download(self):
        self.open.side_effect = [
            Response(b"abc"),
            Response(b"12"),
            Response(b"456", "bytes 3-5/6"),
        ]
        with self.assertRaisesRegex(RuntimeError, "续传范围"):
            self.install("model")
        self.assertFalse(self.target.exists())
        self.open.side_effect = [Response(b"1234567")]
        with self.assertRaisesRegex(RuntimeError, "超出"):
            self.install("model")
        self.assertFalse(self.target.exists())

    def test_bad_digest_never_published_even_on_repair(self):
        self.open.side_effect = [Response(b"abc"), Response(b"123456")]
        self.install("model")
        (self.target / "weights").write_bytes(b"654321")
        self.open.side_effect = [Response(b"654321") for _ in range(3)]
        with self.assertRaisesRegex(RuntimeError, "校验失败"):
            self.install("model")
        self.assertFalse(self.target.exists())
        self.open.side_effect = [Response(b"123456")]
        self.install("model")
        self.assertEqual(self.open.call_count, 6)
        self.assertEqual((self.target / "weights").read_bytes(), b"123456")

    def test_http_and_connection_errors_retry_without_exposing_urls(self):
        self.open.side_effect = [
            HTTPError("https://example.invalid", 503, "busy", {}, None),
            URLError("temporary failure"),
            Response(b"abc"),
            HTTPError("https://example.invalid/?secret", 403, "denied", {}, None),
        ]
        with self.assertRaisesRegex(RuntimeError, "HTTP 403") as error:
            self.install("model")
        self.assertNotIn("secret", str(error.exception))
        self.assertEqual(self.open.call_count, 4)
        self.assertFalse(self.target.exists())

    def test_backoff_can_be_cancelled(self):
        self.open.side_effect = TimeoutError()
        with self.assertRaises(InterruptedError):
            self.install(
                "asr_model", cancelled=lambda: any("重试" in p for p in self.progress)
            )
        self.assertEqual(self.open.call_count, 1)

    def test_disk_space_and_unmanaged_files_prevent_download(self):
        with patch.object(models.shutil, "disk_usage") as usage:
            usage.return_value.free = 0
            with self.assertRaisesRegex(RuntimeError, "磁盘空间"):
                self.install("model")
        self.target.mkdir()
        extra = self.target / "user-data"
        extra.write_bytes(b"keep")
        with self.assertRaisesRegex(RuntimeError, "其他文件"):
            self.install("model")
        self.assertEqual(extra.read_bytes(), b"keep")
        self.open.assert_not_called()

    def test_existing_unmanaged_weights_are_never_overwritten(self):
        self.target.mkdir(parents=True)
        custom = self.target / "weights"
        custom.write_bytes(b"custom")
        with self.assertRaisesRegex(RuntimeError, "保留原文件"):
            self.install("model")
        self.assertEqual(custom.read_bytes(), b"custom")
        self.open.assert_not_called()

    def test_cancel_during_verification_does_not_change_published_files(self):
        self.open.side_effect = [Response(b"abc"), Response(b"123456")]
        self.install("model")
        with patch.object(models, "_CHUNK", 3), self.assertRaises(InterruptedError):
            self.install(
                "model", cancelled=lambda: "校验已有文件 weights · 50%" in self.progress
            )
        self.assertEqual((self.target / "weights").read_bytes(), b"123456")
        self.assertEqual(self.open.call_count, 2)

    def test_only_secure_hub_redirects(self):
        redirect = models._HubRedirect()
        request = Request("https://huggingface.co/repo/file")
        for url in ("http://huggingface.co/file", "https://unrelated.invalid/file"):
            with self.assertRaises(RuntimeError):
                redirect.redirect_request(request, None, 302, "", {}, url)
        url = "https://cas-bridge.xethub.hf.co/file"
        self.assertEqual(
            redirect.redirect_request(request, None, 302, "", {}, url).full_url, url
        )
