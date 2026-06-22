# -*- mode: python ; coding: utf-8 -*-
import os
import shutil
from pathlib import Path

block_cipher = None

BASE_DIR = Path.cwd().resolve()
SPLASH_SRC = BASE_DIR / "assets" / "splash.png"


def _resolve_tool(name, asset_name):
    asset_path = BASE_DIR / "assets" / asset_name
    if asset_path.exists():
        return asset_path

    found = shutil.which(name)
    return Path(found) if found else asset_path


FFMPEG_SRC = _resolve_tool("ffmpeg", "ffmpeg.exe")
FFPROBE_SRC = _resolve_tool("ffprobe", "ffprobe.exe")

_splash = str(SPLASH_SRC) if SPLASH_SRC.exists() else None
_splash_data = (str(SPLASH_SRC), "assets") if SPLASH_SRC.exists() else None

_datas = []
if FFMPEG_SRC.exists():
    _datas.append((str(FFMPEG_SRC), "assets"))
if FFPROBE_SRC.exists():
    _datas.append((str(FFPROBE_SRC), "assets"))
if _splash_data:
    _datas.append(_splash_data)

a = Analysis(
    ['app.py'],
    pathex=[str(BASE_DIR)],
    binaries=[],
    datas=_datas,
    hiddenimports=[
        "yt_dlp",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['setuptools'],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='YHY-Download',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version=None,
    icon=None,
    splash=_splash,
)
