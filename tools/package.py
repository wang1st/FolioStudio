"""Build, unpack and verify one native desktop distribution on the current OS."""
from __future__ import annotations

import argparse
import base64
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
VERSION = "1.2.0"
APP = "FolioStudio"
AUDIO = {
    "yuanshan": "79ea08f79d5280219fbb7c3d451b6c5215b6bd89848e6a6518b925dce12d07bd",
    "linxi": "429afa86d1ab6f386e2b5d4eeb083762e3d4395c50949735eeb5bf402f99a4d3",
    "qinghe": "216a6655a7df4f56a48b905a24b6c40b99ba9c1002eb0e22b5027693263743df",
    "mowan": "fe1a74a11da486bf51ecbe1e0869feabe5a3e198abf90bf1df0d574dc4a7e25c",
}
PLATFORM = {"darwin": "macos", "win32": "windows", "linux": "linux"}
VOICE_FILES = ("ref.wav", "prompt.txt", "profile.json")


def digest(path: Path) -> str:
    with path.open("rb") as fp:
        return hashlib.file_digest(fp, "sha256").hexdigest()


def app_data(root: Path):
    """Explicit data list for the spec, also checked after extraction."""
    root = root.resolve()
    items = [Path("assets/folio.png"), Path("assets/folio.ico")]
    for folder in ("engine", "engine/pipeline"):
        for f in sorted((root / folder).iterdir()):
            if f.suffix == ".py" and not f.name.startswith(("test_", ".")):
                items.append(f.relative_to(root))
    items.extend(Path("engine") / f for f in ("pron_xy.json", "pron_voxcpm_extra.json"))
    for slug in AUDIO:
        items.extend(Path("folio/voices") / slug / file for file in VOICE_FILES)
    for rel in items:
        src = root / rel
        if src.resolve(strict=True) != src or not src.is_file():
            raise RuntimeError(f"Not a regular package input: {rel}")
    for slug, expected in AUDIO.items():
        folder = root / "folio/voices" / slug
        profile = json.loads((folder / "profile.json").read_text("utf8"))
        if (profile.get("id") != slug or profile.get("source") != "synthetic"
                or profile.get("sha256") != expected or digest(folder / "ref.wav") != expected):
            raise RuntimeError(f"Unapproved audio: {slug}")
    return [(str(root / p), p.parent.as_posix()) for p in items]


def bootstrap_files():
    """Only redistribute these three wheel entries, verified against RECORD."""
    dist = metadata.distribution("uv")
    if dist.version != "0.9.18":
        raise RuntimeError("Install uv==0.9.18 in the desktop build environment")
    binary = "uv.exe" if os.name == "nt" else "uv"
    for name in (binary, "LICENSE-APACHE", "LICENSE-MIT"):
        entry, = [f for f in dist.files or [] if f.name == name]
        path = Path(dist.locate_file(entry))
        checksum = base64.urlsafe_b64encode(bytes.fromhex(digest(path))).decode().rstrip("=")
        if not entry.hash or entry.hash.mode != "sha256" or entry.hash.value != checksum:
            raise RuntimeError(f"Unverified uv wheel entry: {name}")
        yield path, Path("tools", name) if name == binary else Path("licenses", "uv-" + name)


def notices(folder: Path):
    shutil.copy2(ROOT / "THIRD_PARTY.md", folder)
    shutil.copy2(ROOT / "README.md", folder)
    (folder / "engine").mkdir()
    for name in ("README.md", "requirements.txt", "requirements-base.txt"):
        shutil.copy2(ROOT / "engine" / name, folder / "engine")
    (folder / "docs").mkdir()
    (folder / "docs/listen").mkdir()
    # Link to public MP3s online. Only the small waveform graphics ship here.
    for name in (
        "guide.md", "packaging.md", "voices.md", "folio-studio.jpg",
        "workspace.png", "readings.png", "voices.png", "pronunciation.png",
        *(f"listen/{slug}.png" for slug in AUDIO),
    ):
        shutil.copy2(ROOT / "docs" / name, folder / "docs" / name)
    if (ROOT / "LICENSE").is_file():
        shutil.copy2(ROOT / "LICENSE", folder)
    dest = folder / "licenses"
    dest.mkdir()
    (folder / "tools").mkdir()
    for source, target in bootstrap_files():
        shutil.copy2(source, folder / target)
    versions = [f"Python {platform.python_version()}", f"uv {metadata.version('uv')}"]
    for name in ("pypdf", "defusedxml", "pyinstaller", "PySide6-Essentials", "PySide6-Addons", "shiboken6"):
        dist = metadata.distribution(name)
        versions.append(f"{name} {dist.version}")
        # Qt wheels may only contain a commercial-license pointer. The open
        # license texts are included in THIRD_PARTY.md instead.
        if name in ("pypdf", "defusedxml", "pyinstaller"):
            files = [f for f in dist.files or [] if f.name.upper() in ("LICENSE", "LICENSE.TXT", "COPYING.TXT")
                     and ".dist-info" in f.as_posix()]
            if not files:
                raise RuntimeError(f"Missing license for {name}")
            shutil.copy2(dist.locate_file(files[0]), dest / f"{name}.txt")
    base = Path(sys.base_prefix)
    python_license = next((p for p in (
        base / "LICENSE.txt", base / "LICENSE_PYTHON.txt", Path(os.__file__).parent / "LICENSE.txt",
        base / "LICENSE", base / "Resources" / "English.lproj" / "Documentation" / "License.txt"
    ) if p.is_file()), None)
    if not python_license:
        raise RuntimeError("Build Python must include its PSF license")
    shutil.copy2(python_license, dest / "Python.txt")
    (dest / "versions.txt").write_text("\n".join(versions) + "\n", encoding="utf8")


def excluded_component(path):
    return any(part in str(path).lower() for part in (
        "virtualkeyboard", "qt6pdf", "qtpdf", "qpdf.", "libqpdf."))


def verify(folder: Path):
    if sys.platform == "darwin":
        contents = folder / f"{APP}.app/Contents"
        exe = contents / "MacOS" / APP
        data = contents / "Resources"
    else:
        exe = folder / (APP + (".exe" if os.name == "nt" else ""))
        data = folder / "_internal"
    for source, target in bootstrap_files():
        if digest(folder / target) != digest(source):
            raise RuntimeError(f"Damaged runtime bootstrap: {target}")
        if target.parent.name == "tools":
            result = subprocess.check_output([str(folder / target), "--version"], timeout=15)
            # Some builds omit the optional commit and build date.
            if result.split()[:2] != [b"uv", metadata.version("uv").encode("ascii")]:
                raise RuntimeError(f"Unexpected uv version: {result[:100]!r}")
    for name in ("requirements.txt", "requirements-base.txt"):
        if digest(folder / "engine" / name) != digest(ROOT / "engine" / name):
            raise RuntimeError("Damaged engine requirements")
    for src, target in app_data(ROOT):
        item = Path(src)
        if digest(item) != digest(data / target / item.name):
            raise RuntimeError(f"Bundled data mismatch: {item.name}")
    actual = {p.relative_to(data / "folio/voices").as_posix()
              for p in (data / "folio/voices").rglob("*") if p.is_file()}
    if actual != {f"{voice}/{name}" for voice in AUDIO for name in VOICE_FILES}:
        raise RuntimeError("Unexpected narrator data")
    for p in folder.rglob("*"):
        if excluded_component(p.relative_to(folder)):
            raise RuntimeError(f"Unexpected UI plugin: {p.name}")
        if p.is_symlink() and not p.resolve(strict=True).is_relative_to(folder.resolve()):
            raise RuntimeError(f"External link in package: {p.name}")
        relative = p.relative_to(folder)
        if set(part.lower() for part in relative.parts) & {
            "foliodata", "projects", "runs", "preferences.json", "production.json", "workspace.txt",
        } or p.suffix.lower() in {
            ".mp3", ".flac", ".m4a", ".m4b", ".aac", ".opus", ".ogg", ".m3u8", ".safetensors",
            ".pth", ".pt", ".epub", ".pdf", ".docx", ".jsonl", ".log",
        }:
            raise RuntimeError(f"Unexpected user data or media: {relative}")
        if p.suffix.lower() == ".wav" and p.resolve() not in {
            (data / "folio/voices" / slug / "ref.wav").resolve() for slug in AUDIO
        }:
            raise RuntimeError(f"Unexpected recording: {relative}")
    with tempfile.TemporaryDirectory(prefix="folio-selftest-") as tmp:
        env = dict(os.environ, FOLIO_HOME=tmp, QT_QPA_PLATFORM="offscreen", HF_HUB_OFFLINE="1")
        for k in ("PYTHONPATH", "QT_PLUGIN_PATH", "QML2_IMPORT_PATH"):
            env.pop(k, None)
        subprocess.run([str(exe), "--self-test"], check=True, env=env, cwd=tmp, timeout=120)


def pack(folder: Path, destination: Path):
    if destination.suffix == ".zip":
        with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as z:
            for p in sorted(folder.rglob("*")):
                if p.is_file():
                    z.write(p, p.relative_to(folder.parent).as_posix())
    else:
        # Framework symlinks and executable permissions must survive extraction.
        with tarfile.open(destination, "w:gz", compresslevel=6) as t:
            t.add(folder, arcname=APP, recursive=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=ROOT / "build")
    parser.add_argument("--dist", type=Path, default=ROOT / "dist")
    args = parser.parse_args()
    if sys.platform not in PLATFORM or sys.version_info[:2] != (3, 12):
        parser.error("Build with Python 3.12 on Windows, Linux or macOS")
    if metadata.version("pyinstaller") != "6.16.0":
        parser.error("Install PyInstaller 6.16.0 in the desktop environment")
    app_data(ROOT)
    build, dist = args.build.resolve(), args.dist.resolve()
    for d in (build, dist):
        d.mkdir(parents=True, exist_ok=True)
    machine = (platform.machine().strip() or os.environ.get("PROCESSOR_ARCHITECTURE")
               or sysconfig.get_platform().rsplit("-", 1)[-1] or "unknown")
    arch = machine.lower().replace("amd64", "x86_64").replace("aarch64", "arm64")
    ext = ".zip" if os.name == "nt" else ".tar.gz"
    name = f"{APP}-{VERSION}-{PLATFORM[sys.platform]}-{arch}{ext}"
    with tempfile.TemporaryDirectory(dir=build, prefix="bundle-") as tmp:
        job = Path(tmp)
        bundle = job / "output"
        subprocess.run([
            sys.executable, "-B", "-m", "PyInstaller", "--noconfirm",
            "--workpath", str(job / "work"), "--distpath", str(bundle),
            str(ROOT / f"{APP}.spec"),
        ], check=True, cwd=ROOT, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
        package = job / APP
        if sys.platform == "darwin":
            package.mkdir()
            (bundle / f"{APP}.app").rename(package / f"{APP}.app")
        else:
            (bundle / APP).rename(package)
        notices(package)
        archive = job / name
        pack(package, archive)
        test = job / "extracted"
        if ext == ".zip":
            with zipfile.ZipFile(archive) as z:
                z.extractall(test)
        else:
            with tarfile.open(archive, "r:gz") as t:
                t.extractall(test, filter="data")
        verify(test / APP)
        checksum = digest(archive)
        shutil.move(archive, dist / name)
        (dist / (name + ".sha256")).write_text(f"{checksum}  {name}\n", encoding="ascii", newline="\n")
    print(f"Verified {dist / name}\nSHA-256 {checksum}")


if __name__ == "__main__":
    main()
