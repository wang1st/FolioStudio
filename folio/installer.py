"""Install and verify only the requested local production tools, off the UI thread."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import contextmanager, suppress
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import sysconfig
import tempfile
import threading
import time

from .batch import acquire, digest
from .core import ENGINE, ROOT, save
from .discover import _dirs, _program, base_pythons

_EXE = ".exe" if os.name == "nt" else ""
_BIN = "Scripts" if os.name == "nt" else "bin"
_CHECK = (
    "import sys; sys.exit(0 if sys.maxsize > 2**32 and "
    "sys.implementation.name == 'cpython' and sys.version_info[:2] in ((3,11),(3,12)) else 1)"
)
_IMPORTS = {
    "python": "import torch,torchaudio,librosa,PIL,voxcpm.model.voxcpm2; from voxcpm import VoxCPM",
    "qa_python": "import soxr,pypinyin,ctranslate2; from faster_whisper import WhisperModel",
}
_NAMES = {
    "python": "语音合成",
    "qa_python": "离线质检",
    "ffmpeg": "音频处理和 MP3 编码",
}
_DLL_LOCK = threading.Lock()


def _app_dir():
    app = Path(sys.executable).parent
    if app.name == "MacOS" and app.parent.name == "Contents":
        return app.parents[2]
    return app


def _requirements(keys):
    """Use the same version ranges as the CLI, including in an extracted desktop build."""
    for folder in (ENGINE, _app_dir() / "engine"):
        files = [folder / f for f in ("requirements-base.txt", "requirements.txt")]
        if all(f.is_file() for f in files):
            break
    else:
        raise RuntimeError("缺少引擎依赖清单，请重新解压完整桌面包。")
    packages = []
    for file in files:
        for line in file.read_text("utf-8-sig").splitlines():
            spec = line.partition("#")[0].strip()
            if not spec or spec == "-r requirements-base.txt":
                continue
            # Never pass installer options, other files or arbitrary URLs from a manifest.
            match = re.fullmatch(r"([\w.-]+)(?:[<>=!,~.0-9]+)?", spec)
            if not match or spec.startswith("-"):
                raise RuntimeError("引擎依赖清单格式不受支持，请重新解压完整桌面包。")
            if "python" in keys or match[1] not in {"voxcpm", "librosa"}:
                packages.append(spec)
    return packages


def _uv():
    name = "uv" + _EXE
    dirs = [
        _app_dir() / "tools",
        ROOT / "tools",
        Path.home() / ".local/bin",
        *os.get_exec_path(),
    ]
    for folder in _dirs(dirs):
        path = folder / name
        if path.is_file() and not path.is_symlink() and os.access(path, os.X_OK):
            return path


def _environment(runtime):
    # Avoid changing global caches, following user pip/uv overrides, or inheriting app secrets.
    keep = {
        "PATH",
        "SYSTEMROOT",
        "WINDIR",
        "COMSPEC",
        "SYSTEMDRIVE",
        "PATHEXT",
        "LANG",
        "LC_ALL",
        "HTTPS_PROXY",
        "HTTP_PROXY",
        "NO_PROXY",
        "SSL_CERT_FILE",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    if getattr(sys, "frozen", False):
        env["PATH"] = os.pathsep.join(
            p for p in os.get_exec_path() if p and not Path(p).is_relative_to(ROOT)
        )
    if "LD_LIBRARY_PATH_ORIG" in os.environ:
        env["LD_LIBRARY_PATH"] = os.environ["LD_LIBRARY_PATH_ORIG"]
    env.update(
        HOME=str(runtime),
        USERPROFILE=str(runtime),
        APPDATA=str(runtime),
        LOCALAPPDATA=str(runtime),
        XDG_CACHE_HOME=str(runtime / "cache"),
        UV_CACHE_DIR=str(runtime / "cache/uv"),
        UV_PYTHON_INSTALL_DIR=str(runtime / "python"),
        UV_PYTHON_BIN_DIR=str(runtime / "bin"),
        UV_PYTHON_INSTALL_REGISTRY="false",
        PIP_CONFIG_FILE=os.devnull,
        HF_HUB_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        TRANSFORMERS_OFFLINE="1",
        HF_DATASETS_OFFLINE="1",
        GRADIO_ANALYTICS_ENABLED="False",
        TEMP=str(runtime),
        TMP=str(runtime),
        TMPDIR=str(runtime),
    )
    return env


@contextmanager
def _native_libraries():
    """Frozen Windows apps propagate their DLL search path across CreateProcess."""
    if os.name != "nt" or not getattr(sys, "frozen", False):
        yield
        return
    import ctypes

    with _DLL_LOCK:
        kernel = ctypes.windll.kernel32
        previous = ctypes.create_unicode_buffer(32768)
        kernel.GetDllDirectoryW(len(previous), previous)
        kernel.SetDllDirectoryW(None)
        try:
            yield
        finally:
            kernel.SetDllDirectoryW(previous.value or None)


def _nvidia(runtime):
    """Read only capability and driver version from the first GPU, without loading CUDA."""
    if os.getenv("CUDA_VISIBLE_DEVICES", "0") in ("", "-1"):
        return None
    if os.name == "nt":
        paths = [
            Path(os.environ["SystemRoot"]) / "System32/nvidia-smi.exe",
            Path(os.getenv("ProgramFiles", ""))
            / "NVIDIA Corporation/NVSMI/nvidia-smi.exe",
        ]
    else:
        paths = [Path("/usr/bin/nvidia-smi"), Path("/usr/lib/wsl/lib/nvidia-smi")]
    for path in paths:
        if not path.is_absolute() or not path.is_file():
            continue
        with (
            suppress(OSError, subprocess.SubprocessError, ValueError, IndexError),
            _native_libraries(),
        ):
            info = subprocess.check_output(
                [
                    str(path),
                    "--query-gpu=compute_cap,driver_version",
                    "--format=csv,noheader,nounits",
                ],
                cwd=runtime,
                stdin=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=4,
                encoding="ascii",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            cap, driver = info.splitlines()[0].split(",")
            return float(cap), tuple(map(int, driver.split(".")))


def _torch_args(runtime):
    """Match the two native wheels explicitly. Newer driver support alone does not imply Blackwell."""
    machine = sysconfig.get_platform() if os.name == "nt" else os.uname().machine
    flags = []
    version = "2.6.0"
    if sys.platform != "darwin" and machine.lower() in {"win-amd64", "x86_64"}:
        capability, driver = _nvidia(runtime) or (0, ())
        cu124 = (551, 78) if os.name == "nt" else (550, 54, 15)
        cu128 = (572, 61) if os.name == "nt" else (570, 124, 6)
        backend = "cpu"
        if capability >= 10 and driver >= cu128:
            version, backend = "2.7.1", "cu128"
        elif 7 <= capability < 10 and driver >= cu124:
            backend = "cu124"
        flags = ["--torch-backend", backend]
    return [*flags, "torch==" + version, "torchaudio==" + version]


def _stop(proc):
    with suppress(OSError, subprocess.TimeoutExpired):
        if os.name == "nt":
            taskkill = Path(os.environ["SystemRoot"]) / "System32/taskkill.exe"
            subprocess.run(
                [str(taskkill), "/PID", str(proc.pid), "/T", "/F"],
                creationflags=subprocess.CREATE_NO_WINDOW,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
            )
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    proc.kill()
    proc.wait()


def _check_cancel(cancelled):
    if cancelled():
        raise InterruptedError("已取消安装，可随时重试。")


def _run(
    runtime, progress, cancelled, args, label, timeout=7200, probe=False, log=True
):
    _check_cancel(cancelled)
    if not probe:
        progress(label)
    log = runtime / "install.log" if log else Path(os.devnull)
    start = time.monotonic()
    update = 10
    with log.open("ab", buffering=0) as stream:
        stream.write(f"\n{time.strftime('%Y-%m-%d %H:%M:%S')}  {label}\n".encode())
        try:
            with _native_libraries():
                proc = subprocess.Popen(
                    list(map(str, args)),
                    cwd=runtime,
                    env=_environment(runtime),
                    stdin=subprocess.DEVNULL,
                    stdout=stream,
                    stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    start_new_session=os.name != "nt",
                )
        except OSError:
            if probe:
                return False
            raise
        try:
            while proc.poll() is None:
                _check_cancel(cancelled)
                elapsed = int(time.monotonic() - start)
                if elapsed >= timeout:
                    if probe:
                        return False
                    raise RuntimeError(f"{label}超时，请重试。日志位于 {log}")
                if elapsed >= update and not probe:
                    progress(f"{label} · 已用 {elapsed} 秒")
                    update = elapsed + 10
                time.sleep(0.2)
        finally:
            if proc.poll() is None:
                _stop(proc)
    _check_cancel(cancelled)
    if proc.returncode and not probe:
        raise RuntimeError(f"{label}失败，请检查网络和可用空间后重试。日志位于 {log}")
    return proc.returncode == 0


def _prepare(runtime, run):
    venv = runtime / "venv"
    python = venv / _BIN / ("python" + _EXE)
    marker = venv / ".folio-managed"
    if venv.exists() and not marker.is_file() and any(venv.iterdir()):
        raise RuntimeError(f"为保护已有环境，未修改 {venv}。请选择其他工作区。")
    venv.mkdir(exist_ok=True)
    if not marker.exists():
        marker.touch(exist_ok=False)
    uv = _uv()
    if not python.is_file() or not run(
        [python, "-I", "-B", "-c", _CHECK], "检查已有环境", timeout=10, probe=True
    ):
        base = next(
            (
                p
                for p in base_pythons()
                if run(
                    [p, "-I", "-B", "-S", "-c", _CHECK],
                    "识别本机 Python",
                    timeout=6,
                    probe=True,
                )
            ),
            None,
        )
        if uv:
            flags = (
                ["--python", base, "--no-python-downloads"]
                if base
                else ["--managed-python", "--python", "3.12"]
            )
            run(
                [
                    uv,
                    "--no-config",
                    "venv",
                    "--no-project",
                    "--allow-existing",
                    *flags,
                    venv,
                ],
                "创建独立环境" if base else "下载并配置独立 Python 3.12",
            )
        elif base:
            run([base, "-I", "-B", "-m", "venv", venv], "创建独立环境")
        else:
            raise RuntimeError(
                "缺少随包安装工具和兼容的 Python。请重新解压完整桌面包后重试。"
            )
    run(
        [
            python,
            "-I",
            "-B",
            "-c",
            "import sys,pathlib; sys.exit(0 if sys.prefix != sys.base_prefix and "
            "pathlib.Path(sys.prefix).samefile(sys.argv[1]) else 1)",
            venv,
        ],
        "确认运行环境独立",
        timeout=20,
    )
    if not uv:
        uv = python.with_name("uv" + _EXE)
        if not uv.is_file():
            run(
                [
                    python,
                    "-I",
                    "-m",
                    "pip",
                    "--isolated",
                    "--disable-pip-version-check",
                    "install",
                    "--no-input",
                    "--only-binary=:all:",
                    "uv>=0.7.3,<1",
                ],
                "准备工作区安装工具",
            )
    return uv, python


def _ffmpeg_target(runtime):
    target = runtime / "bin" / ("ffmpeg" + _EXE)
    owner = target.parent / ".folio-ffmpeg"
    if target.exists() and not (
        target.is_file()
        and not target.is_symlink()
        and target.stat().st_nlink == 1
        and owner.is_file()
        and owner.read_bytes() == digest(target).encode()
    ):
        raise RuntimeError(f"为保护已有文件，未覆盖 {target}。请选择其他工作区。")
    return target, owner


def _ffmpeg(runtime, run):
    venv = runtime / "venv"
    lib = venv / "Lib" if os.name == "nt" else venv / "lib"
    pattern = (
        "python*/" if os.name != "nt" else ""
    ) + "site-packages/imageio_ffmpeg/binaries/ffmpeg-*"
    sources = [
        p for p in lib.glob(pattern) if p.is_file() and p.resolve().is_relative_to(venv)
    ]
    if len(sources) != 1:
        raise RuntimeError(
            "未找到适用于本机的 FFmpeg，请在高级设置中选择已安装的程序。"
        )
    target, owner = _ffmpeg_target(runtime)
    target.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=runtime) as folder:
        staged = Path(folder) / target.name
        shutil.copyfile(sources[0], staged)
        staged.chmod(0o755)
        _verify("ffmpeg", str(staged), run)
        checksum = digest(staged)
        staged.replace(target)
        save(owner, checksum)
    return str(target)


def _verify(key, path, run):
    if not _program(path, key):
        raise ValueError(f"{_NAMES[key]}程序路径无效，请重新识别。")
    if key == "ffmpeg":
        args = [
            path,
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=1.5",
            "-af",
            "afftdn,atempo=0.82,loudnorm",
            "-ar",
            "48000",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "320k",
            "-f",
            "mp3",
            "-y",
            os.devnull,
        ]
    else:
        args = [path, "-I", "-B", "-c", "import numpy,soundfile; " + _IMPORTS[key]]
    return run(args, "验证" + _NAMES[key], timeout=30 if key == "ffmpeg" else 240)


def verify_runtime(
    home: Path,
    prefs: dict,
    progress: Callable[[str], None],
    cancelled: Callable[[], bool],
) -> dict[str, str]:
    """Check selected programs independently. Keep caches temporary and never install."""
    issues = {}
    with tempfile.TemporaryDirectory(dir=home) as tmp:

        def run(args, label, timeout):
            progress(label)
            return _run(
                Path(tmp),
                progress,
                cancelled,
                args,
                label,
                timeout,
                probe=True,
                log=False,
            )

        for key, name in _NAMES.items():
            _check_cancel(cancelled)
            path = prefs.get(key) or (
                prefs.get("python") if key == "qa_python" else None
            )
            try:
                if not _verify(key, path, run):
                    issues[key] = f"{name}自检失败，请重新安装组件或选择其他环境。"
            except InterruptedError:
                raise
            except (OSError, ValueError):
                issues[key] = f"找不到可用的{name}程序，请重新识别。"
    return issues


def install_runtime(
    home: Path,
    needed: set[str],
    progress: Callable[[str], None],
    cancelled: Callable[[], bool],
) -> dict[str, str]:
    """Return verified settings without changing preferences or the user's Python."""
    keys = needed & {"python", "qa_python", "ffmpeg"}
    if not keys:
        return {}
    _check_cancel(cancelled)
    runtime = Path(home).resolve() / "runtime"
    for sub in (
        "",
        "venv",
        "bin",
        "cache",
        "python",
        "install.log",
        "batch.lock",
        "venv/.folio-managed",
        "bin/.folio-ffmpeg",
    ):
        path = runtime / sub
        if path.resolve() != path or (path.is_file() and path.stat().st_nlink != 1):
            raise RuntimeError("安装目录指向其他位置，请选择独立的本机工作区。")

    def run(*args, **kwargs):
        return _run(runtime, progress, cancelled, *args, **kwargs)

    try:
        runtime.mkdir(parents=True, exist_ok=True)
        with acquire(runtime):
            progress("正在识别本机运行环境")
            python_keys = keys & _IMPORTS.keys()
            packages = _requirements(keys) if python_keys else []
            if "ffmpeg" in keys:
                _ffmpeg_target(runtime)
                packages.append("imageio-ffmpeg==0.6.0")
            uv, python = _prepare(runtime, run)
            flags = _torch_args(runtime) if "python" in keys else []
            run(
                [
                    uv,
                    "--no-config",
                    "pip",
                    "install",
                    "--python",
                    python,
                    "--no-python-downloads",
                    *flags,
                    *packages,
                ],
                "下载并安装所需组件",
            )
            result = {key: str(python) for key in python_keys}
            for key, path in result.items():
                _verify(key, path, run)
            if "ffmpeg" in keys:
                result["ffmpeg"] = _ffmpeg(runtime, run)
            _check_cancel(cancelled)
            progress("本机运行环境已就绪")
            return result
    except InterruptedError:
        raise
    except OSError as exc:
        raise RuntimeError(
            f"无法安装到 {runtime}，请检查权限和可用空间后重试。{exc}"
        ) from exc
