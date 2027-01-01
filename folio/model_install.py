"""Install explicitly selected, pinned model data without loading any model code."""

from __future__ import annotations

import hashlib
import shutil
import time
from collections.abc import Callable
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


# Each file is pinned by byte length and SHA-256. Only data used by the local
# loaders is included. In particular, do not fetch or import Hub Python files.
_MODELS = {
    "model": (
        "openbmb/VoxCPM2",
        "7936080b41163874f38610f46f438e2c0757f9fd",
        {
            "config.json": (
                4336,
                "405f0dcd92f7feba6011ed4eac5c8d4f74cba9712f07fd5cfa3063bbdd95402c",
            ),
            "special_tokens_map.json": (
                1632,
                "068594063e37662c02b21acf42ebb334ef6a74fb810e68a2368f88f08351de76",
            ),
            "tokenizer.json": (
                3676772,
                "f8984687e4a92a3503d521396d454b7d68e9fdaab2a0288eb3536c7c1aa4bc20",
            ),
            "tokenizer_config.json": (
                5059,
                "e78a3ebb48a0b9437efd1823b6b726c823da89e49dd8bcc90c02419d9baa772b",
            ),
            "audiovae.pth": (
                376951122,
                "94b5d51e107e0507d4acc976cfdadb64edd6fd06d1f751dadbf2fd1594274bf1",
            ),
            "model.safetensors": (
                4580080592,
                "f7f964cfa9da23653baec6e6f7750719977ad944ed9f95fe52fe3a620506891d",
            ),
        },
    ),
    "asr_model": (
        "Systran/faster-whisper-large-v3",
        "edaa852ec7e145841d8ffdb056a99866b5f0a478",
        {
            "config.json": (
                2394,
                "a9306624f5ec14270a014b647e5c316b6e03a662c369758d1b90697a7b0655b9",
            ),
            "preprocessor_config.json": (
                340,
                "7ccc62c6f2765af1f3b46c00c9b5894426835a05021c8b9c01eecb6dfb542711",
            ),
            "tokenizer.json": (
                2480617,
                "6d8cbd7cd0d8d5815e478dac67b85a26bbe77c1f5e0c6d76d1ce2abc0e5f21ca",
            ),
            "vocabulary.json": (
                1068114,
                "c69260f2ab26d659b7c398f9a2b2b48ed0df16c3b47d7326782fd9cba71690c1",
            ),
            "model.bin": (
                3087284237,
                "69f74147e3334731bc3a76048724833325d2ec74642fb52620eda87352e3d4f1",
            ),
        },
    ),
}
MODEL_SIZES = {
    key: sum(size for size, _ in files.values())
    for key, (_, _, files) in _MODELS.items()
}
_CHUNK = 1024 * 1024


class _HubRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        host = url.hostname or ""
        if url.scheme != "https" or not (
            host == "huggingface.co" or host.endswith((".huggingface.co", ".hf.co"))
        ):
            raise RuntimeError("模型下载地址异常，已停止下载。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _check(cancelled):
    if cancelled():
        raise InterruptedError("已取消模型下载，重试时将继续。")


def _prefix(path, size, progress, cancelled):
    digest = hashlib.sha256()
    length = path.stat().st_size if path.exists() else 0
    if not length or length > size:
        return 0, digest
    percent = -1
    with path.open("rb") as stream:
        while chunk := stream.read(_CHUNK):
            _check(cancelled)
            digest.update(chunk)
            if length > _CHUNK and stream.tell() * 100 // length != percent:
                percent = stream.tell() * 100 // length
                progress(f"校验已有文件 {path.name} · {percent}%")
        return stream.tell(), digest


def _fetch(path, url, size, expected, progress, cancelled):
    opener = build_opener(_HubRedirect)
    for attempt in range(3):
        _check(cancelled)
        offset, digest = _prefix(path, size, progress, cancelled)
        if offset == size:
            if digest.hexdigest() == expected:
                return
            offset, digest = 0, hashlib.sha256()
        # A corrupt file is truncated on replacement, freeing its previous space.
        used = path.stat().st_size if path.exists() else 0
        shortage = size - used - shutil.disk_usage(path.parent).free
        if shortage > 0:
            raise RuntimeError(
                f"磁盘空间不足，请再腾出 {(shortage + 999999) // 1000000} MB 后重试。"
            )
        request = Request(url, headers={"Range": f"bytes={offset}-"} if offset else {})
        try:
            _check(cancelled)
            with opener.open(request, timeout=15) as response:
                _check(cancelled)
                if response.status == 200:
                    # A server ignoring Range sent the entire file.
                    offset, digest = 0, hashlib.sha256()
                elif response.status != 206 or response.headers.get(
                    "Content-Range"
                ) != (f"bytes {offset}-{size - 1}/{size}"):
                    raise RuntimeError(f"{path.name} 的续传范围不符，请稍后重试。")
                percent = -1
                with path.open("ab" if offset else "wb") as stream:
                    while chunk := response.read1(_CHUNK):
                        _check(cancelled)
                        offset += len(chunk)
                        if offset > size:
                            raise RuntimeError(
                                f"{path.name} 超出预期大小，已停止下载。"
                            )
                        stream.write(chunk)
                        digest.update(chunk)
                        if offset * 100 // size != percent:
                            percent = offset * 100 // size
                            progress(f"下载 {path.name} · {percent}%")
                            _check(cancelled)
            if offset == size and digest.hexdigest() == expected:
                return
            error = "文件校验失败" if offset == size else "下载中断"
        except HTTPError as exc:
            exc.close()
            error = f"HTTP {exc.code}"
            if exc.code < 500 and exc.code not in (408, 429):
                break
        except (URLError, HTTPException, ConnectionError, TimeoutError):
            error = "网络连接中断"
        _check(cancelled)
        if attempt < 2:
            progress(f"{path.name} {error}，准备重试（{attempt + 1}/2）")
            for _ in range(10 * (attempt + 1)):
                _check(cancelled)
                time.sleep(0.1)
    raise RuntimeError(f"{path.name} {error}，请检查网络后重试。已保留下载进度。")


def _directory(path):
    if path.is_symlink() or path.is_junction():
        raise RuntimeError(f"模型安装目录不能是链接，请检查 {path}")
    path.mkdir(parents=True, exist_ok=True)
    return path


def install_models(
    home: Path,
    needed: set[str],
    progress: Callable[[str], None],
    cancelled: Callable[[], bool],
) -> dict[str, str]:
    """Return absolute paths only after each model has been verified and published."""
    installed = {}
    for key, (repo, revision, files) in _MODELS.items():
        if key not in needed:
            continue
        _check(cancelled)
        root = _directory(_directory(Path(home).resolve() / "runtime") / "models")
        name = repo.split("/")[1]
        target = root / name
        staging = root / f".{name}-{revision}.partial"
        marker = f".folio-{revision}"
        current = _directory(target if target.exists() else staging)
        existing = list(current.iterdir())
        for item in existing:
            if (
                (item.name not in files and item.name != marker)
                or item.is_symlink()
                or not item.is_file()
                or item.stat().st_nlink != 1
            ):
                raise RuntimeError(
                    f"安装目录中有其他文件或链接，已保留原样。请检查 {item}"
                )
        progress(f"正在准备 {name}")
        for filename, (size, expected) in files.items():
            _check(cancelled)
            if current == target:
                progress(f"正在校验 {name} · {filename}")
                offset, digest = _prefix(target / filename, size, progress, cancelled)
                if offset == size and digest.hexdigest() == expected:
                    continue
                if existing and target / marker not in existing:
                    raise RuntimeError(
                        f"已有模型与固定版本不符。为保留原文件，请先移出 {target}。"
                    )
                # A damaged managed installation must not be discovered during repair.
                current = target.rename(staging)
            url = f"https://huggingface.co/{repo}/resolve/{revision}/{filename}"
            _fetch(current / filename, url, size, expected, progress, cancelled)
        _check(cancelled)
        if current == staging:
            (staging / marker).touch()
            staging.rename(target)
        installed[key] = str(target)
        progress(f"{name} 已校验")
    return installed
