# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller recipe for the single-file LexResearch AI desktop application.

The web client is bundled read-only under ``web/`` inside the executable; writable data
is placed under ``%LOCALAPPDATA%\\LexResearch AI`` at runtime by ``desktop_app.py``.
"""
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

ROOT = Path(SPECPATH).resolve().parent
WEB = ROOT / "frontend" / "dist"
ICON = ROOT / "desktop" / "lexresearch.ico"
VERSION = ROOT / "packaging" / "version_info.txt"

hiddenimports = (
    collect_submodules("legalresearch")
    + collect_submodules("uvicorn")
    + collect_submodules("webview")
)

analysis = Analysis(
    [str(ROOT / "desktop" / "desktop_app.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=[(str(WEB), "web")],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "streamlit",
        "pyarrow",
        "altair",
        "matplotlib",
        "tkinter",
        "pytest",
        "PyQt5",
        "PyQt6",
        "PySide2",
        "PySide6",
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(analysis.pure)

exe = EXE(
    pyz,
    analysis.scripts,
    analysis.binaries,
    analysis.datas,
    [],
    name="LexResearchAI",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ICON),
    version=str(VERSION),
)
