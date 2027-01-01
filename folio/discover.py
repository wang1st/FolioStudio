"""Offline discovery by file layout only. Never import or launch a candidate."""

from __future__ import annotations

import ctypes
from itertools import chain, tee
import json
import os
from pathlib import Path
import re
import sys

from .core import local_path, validate_setting


_WIN = os.name == "nt"
_FFMPEG = "ffmpeg.exe" if _WIN else "ffmpeg"
_PYTHON = ("python.exe",) if _WIN else ("python", "python3", "python3.12", "python3.11")
_COMMON = ("numpy", "soundfile")
_SYNTH = ("voxcpm/model/voxcpm2", "torch", "torchaudio", "librosa", "PIL", *_COMMON)
_QA = ("faster_whisper", "ctranslate2", "pypinyin", "soxr", *_COMMON)


def _local(value):
    """Reject implicit working directories, remote drives and device paths."""
    if not isinstance(value, (str, Path)) or not value:
        return None
    raw = str(value)
    path = Path(raw)
    if (
        not path.is_absolute()
        or not raw.isprintable()
        or raw.strip() != raw
        or raw.replace("\\", "/").startswith("//")
        or ".." in path.parts
    ):
        return None
    if _WIN:
        if (
            path.is_reserved()
            or ":" in raw[2:]
            or ctypes.windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3, 6)
        ):
            return None
    elif len(path.parts) > 1 and path.parts[1] in ("dev", "sys", "proc"):
        return None
    try:
        if path.exists():
            return local_path(raw)
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def _dirs(paths):
    seen = {Path.cwd()}
    for raw in paths:
        path = _local(raw)
        if path and path not in seen and path.is_dir():
            seen.add(path)
            yield path


def _program(value, key="python"):
    path = _local(value)
    if (
        path
        and path.parent != Path.cwd()
        and "windowsapps" not in path.as_posix().lower().split("/")
    ):
        try:
            validate_setting(key, str(path))
            if path.stat().st_size:
                return path
        except (OSError, ValueError, RuntimeError):
            pass
    return None


def _python_dirs(prefix):
    if _WIN:
        yield prefix / "Scripts"
        yield prefix
    else:
        yield prefix / "bin"


def _path_dirs(env):
    # Do not use which() on Windows. It can select a file next to a manuscript.
    return _dirs(env.get("PATH", "").split(os.pathsep))


def base_pythons(environ=None) -> list[Path]:
    """Existing interpreter paths for the installer, without probing versions."""
    env = os.environ if environ is None else environ
    prefixes = list(_dirs(env.get(k) for k in ("VIRTUAL_ENV", "CONDA_PREFIX")))
    for root in _dirs(env.get(k) for k in ("USERPROFILE", "HOME")):
        prefixes.extend(
            root / name for name in ("miniconda3", "miniforge3", "anaconda3")
        )
    if _WIN:
        for root in _dirs(env.get(k) for k in ("LOCALAPPDATA", "ProgramFiles")):
            for name in ("Python312", "Python311"):
                prefixes.extend((root / "Programs/Python" / name, root / name))
    folders = [d for p in prefixes for d in _python_dirs(p)]
    folders.extend(_path_dirs(env))
    if not _WIN and environ is None:
        folders.extend(map(Path, ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"]))
    return [p for d in _dirs(folders) for name in _PYTHON if (p := _program(d / name))]


def _has_modules(python, modules):
    prefix = python.parent
    if prefix.name.lower() in ("bin", "scripts"):
        prefix = prefix.parent
    sites = [prefix / "Lib/site-packages"]
    if not _WIN and (lib := _local(prefix / "lib")):
        version = re.fullmatch(r"python3\.\d+", python.resolve().name)
        sites.extend(
            lib.glob(f"{version[0] if version else 'python3.*'}/site-packages")
        )
        sites.append(prefix / "lib/python3/dist-packages")
    return any(
        all(
            (site / f"{m}.py").is_file() or (site / m / "__init__.py").is_file()
            for m in modules
        )
        for site in _dirs(sites)
    )


def _roots(env, native):
    if native:
        yield Path.home()
        if getattr(sys, "frozen", False):
            app = Path(sys.executable).parent
            yield app
            if app.name == "MacOS" and app.parent.name == "Contents":
                yield app.parents[2]
        if _WIN:
            drives = ctypes.windll.kernel32.GetLogicalDrives()
            for i in range(26):
                if drives & (1 << i):
                    drive = Path(f"{chr(65 + i)}:/")
                    if ctypes.windll.kernel32.GetDriveTypeW(str(drive)) == 3:
                        yield drive
        else:
            yield from map(Path, ("/opt", "/usr/local", "/opt/homebrew", "/usr"))
    for key in ("HOME", "USERPROFILE", "LOCALAPPDATA", "ProgramFiles", "ProgramData"):
        yield env.get(key)


def _interpreters(roots, environ):
    for root in roots:
        for sub in (
            "venv",
            ".venv",
            "voxcpm/.venv",
            "audio/.venv",
            "qa/.venv",
            "venv-qa",
            "",
        ):
            for folder in _dirs(_python_dirs(root / sub)):
                yield from (folder / name for name in _PYTHON)
        # Also recognize numbered audio environments without naming a workstation.
        try:
            for path in sorted(root.glob("audio[0-9]")):
                for folder in _dirs(_python_dirs(path / ".venv")):
                    yield from (folder / name for name in _PYTHON)
        except OSError:
            continue
    yield from base_pythons(environ)


def _interpreter(value, modules):
    p = _program(value)
    return p if p and _has_modules(p, modules) else None


def _ffmpeg(roots, env):
    yield env.get("FFMPEG_BINARY")
    for root in roots:
        for sub in ("bin", "ffmpeg/bin", "chocolatey/lib/ffmpeg/tools/ffmpeg/bin", ""):
            yield root / sub / _FFMPEG
    for folder in _path_dirs(env):
        yield folder / _FFMPEG


def _file(path, minimum=1):
    return _local(path) and path.is_file() and path.stat().st_size >= minimum


def _model(value, *, asr=False):
    """Check the files the offline loaders actually need, including LFS pointers."""
    path = _local(value)
    try:
        if not path or not _file(path / "tokenizer.json"):
            return None
        config = path / "config.json"
        if not _file(config) or config.stat().st_size > 1024**2:
            return None
        info = json.loads(config.read_text("utf-8-sig"))
        if not isinstance(info, dict):
            return None
        if asr:
            if _file(path / "model.bin", 1024**2) and (
                _file(path / "vocabulary.json") or _file(path / "vocabulary.txt")
            ):
                return path
        elif (
            info.get("architecture") == "voxcpm2"
            and any(
                _file(path / n, 1024**2)
                for n in ("model.safetensors", "pytorch_model.bin")
            )
            and any(
                _file(path / n, 1024**2)
                for n in ("audiovae.safetensors", "audiovae.pth")
            )
        ):
            return path
    except (OSError, ValueError, RecursionError):
        pass
    return None


def _snapshot(hub, repo, *, asr=False):
    """An arbitrary snapshot does not make the model id resolvable offline."""
    folder = hub / ("models--" + repo.replace("/", "--"))
    ref = folder / "refs/main"
    try:
        if _file(ref) and ref.stat().st_size == 40:
            revision = ref.read_text("ascii")
            if re.fullmatch("[0-9a-f]{40}", revision):
                return _model(folder / "snapshots" / revision, asr=asr)
    except (OSError, ValueError):
        pass
    return None


def _asr_repo(name):
    if name in ("turbo", "large-v3-turbo"):
        return "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
    if name == "distil-large-v3.5":
        return "distil-whisper/distil-large-v3.5-ct2"
    if name.startswith("distil-"):
        return "Systran/faster-distil-whisper-" + name[7:]
    return "Systran/faster-whisper-" + ("large-v3" if name == "large" else name)


def _caches(folders, env, manual):
    overrides = env.get("HF_HUB_CACHE") or env.get("HUGGINGFACE_HUB_CACHE")
    homes = [manual, env.get("HF_HOME")]
    if xdg := _local(env.get("XDG_CACHE_HOME")):
        homes.append(xdg / "huggingface")
    homes.extend(
        d / name for d in folders for name in (".cache/huggingface", "huggingface")
    )
    hubs = list(_dirs([overrides, *(d / "hub" for d in _dirs(homes))]))
    return hubs, overrides


def discover(home: Path, prefs: dict, *, roots=None, environ=None) -> dict:
    """Propose only absent settings. A stale manual path always requires consent."""
    env = os.environ if environ is None else environ
    sources = []
    if base := _local(home):
        sources.extend((base / "runtime", base))
        if base.name == "FolioData":
            sources.append(base.parent)
    sources.extend(roots if roots is not None else _roots(env, environ is None))
    folders = list(_dirs(sources))
    updates, missing, suggestions, details = {}, {}, {}, {}

    def select(key, candidates, check, reason, detail):
        original = prefs.get(key)
        if original and check(original):
            details[key] = "已设定 · " + detail
            return
        found = next((p for value in candidates if (p := check(value))), None)
        if found:
            (suggestions if original else updates)[key] = str(found)
            details[key] = detail
        if original or not found:
            missing[key] = reason

    # Share the search, stopping early when the managed environment suffices.
    synth, qa = tee(_interpreters(folders, environ))
    for key, other, paths, modules, label in (
        ("python", "qa_python", synth, _SYNTH, "VoxCPM2 合成依赖"),
        ("qa_python", "python", qa, _QA, "Whisper 与拼音质检依赖"),
    ):
        primary = (
            env.get("FOLIO_" + key.upper()),
            updates.get(other) or prefs.get(other),
        )
        select(
            key,
            chain(primary, paths),
            lambda v: _interpreter(v, modules),
            "未能确认 " + label,
            "检测到 " + label,
        )

    select(
        "ffmpeg",
        _ffmpeg(folders, env),
        lambda p: _program(p, "ffmpeg"),
        "未找到本机 FFmpeg 程序",
        "检测到 FFmpeg 程序",
    )

    manual = prefs.get("hf_home")
    hubs, override = _caches(folders, env, manual)

    def vox_models():
        yield env.get("VOXCPM_MODEL")
        for d in folders:
            for name in ("models/VoxCPM2", "voxcpm/models/VoxCPM2", "VoxCPM2"):
                yield d / name
        for hub in hubs:
            yield _snapshot(hub, "openbmb/VoxCPM2")

    select(
        "model",
        vox_models(),
        _model,
        "未找到完整的 VoxCPM2 模型",
        "已检查配置、分词器与权重",
    )

    result = dict(
        updates=updates, missing=missing, suggestions=suggestions, details=details
    )
    original = prefs.get("asr_model")
    if original and _model(original, asr=True):
        details["asr_model"] = "已设定本地质检模型"
        return result

    # Keep model ids when the HF loader can resolve refs/main offline.
    is_id = isinstance(original, str) and re.fullmatch(
        r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,80}", original
    )
    name = original if is_id else "large-v3"
    repo = _asr_repo(name)
    snapshot = None
    for hub in hubs:
        if not (match := _snapshot(hub, repo, asr=True)):
            continue
        snapshot = snapshot or match
        if original and not is_id:
            break
        if override and _local(override) != hub:
            continue
        if not override and manual and _local(manual) != hub.parent:
            suggestions["hf_home"] = str(hub.parent)
            break
        if hub.name == "hub":
            if not manual:
                updates["hf_home"] = str(hub.parent)
            details["hf_home"] = f"缓存已包含 {name}"
        if not original:
            updates["asr_model"] = name
        details["asr_model"] = f"缓存已包含 {name}"
        return result

    def models():
        if name == "large-v3":
            yield env.get("FOLIO_ASR_MODEL")
        for d in folders:
            yield d / "models" / repo.split("/")[1]
            yield d / "models" / name

    # A standalone model does not depend on HF_HOME. Never switch model tiers.
    model = next((p for v in models() if (p := _model(v, asr=True))), None)
    if not model and "hf_home" in suggestions:
        missing["hf_home"] = f"指定缓存中没有 {name}"
        return result
    suggestions.pop("hf_home", None)
    model = model or snapshot
    if model:
        if not original or original == "large-v3":
            updates["asr_model"] = str(model)
            details["asr_model"] = "已检查本地质检模型文件"
            return result
        suggestions["asr_model"] = str(model)
        if is_id:
            missing["asr_model"] = f"缓存未命中 {name}，可改用本地目录"
            return result
    missing["asr_model"] = (
        f"未找到完整的 {name} 本地质检模型"
        if is_id or not original
        else "指定的质检模型目录不可用"
    )
    return result
