# -*- mode: python ; coding: utf-8 -*-
# PyInstaller injects the build objects and SPECPATH into the spec namespace.
# ruff: noqa: F821, E402
"""PyInstaller desktop front end. The model runtime is a separate installation."""
from pathlib import Path
import sys

ROOT = Path(SPECPATH)
sys.path.insert(0, str(ROOT / "tools"))
from package import app_data, VERSION, excluded_component

app = "FolioStudio"
a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=app_data(ROOT),
    hiddenimports=[
        "PySide6.QtWidgets", "PySide6.QtSvg", "PySide6.QtMultimedia",
        "defusedxml.ElementTree", "pypdf",
    ],
    hookspath=[],
    excludes=[
        "tkinter", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
        "PySide6.QtVirtualKeyboard", "PySide6.QtCharts", "PySide6.QtQuick3D",
        "PyQt5", "PyQt6", "torch", "voxcpm", "faster_whisper", "numpy",
        "librosa", "matplotlib", "scipy", "IPython", "pytest",
    ],
    noarchive=False,
)
# Qt's automatic plugin discovery includes unused readers and input methods.
def allowed(entry):
    name, source, kind = entry
    # macOS also adds bare-name aliases pointing into each collected framework.
    return not excluded_component(name) and not (
        kind == "SYMLINK" and excluded_component(source)
    )


a.binaries = list(filter(allowed, a.binaries))
a.datas = list(filter(allowed, a.datas))
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name=app,
    debug=False, strip=False, upx=False, console=False,
    icon=str(ROOT / "assets" / "folio.ico") if sys.platform == "win32" else None,
)
dist = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name=app)
if sys.platform == "darwin":
    bundle = BUNDLE(
        dist, name=app + ".app", bundle_identifier="studio.folio.desktop",
        icon=str(ROOT / "assets" / "folio.png"), version=VERSION,
        info_plist={
            "CFBundleDisplayName": app,
            "CFBundleShortVersionString": VERSION,
            "NSHighResolutionCapable": True,
        },
    )
