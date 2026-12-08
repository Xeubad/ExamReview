# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 单目录打包配置：后端 + frontend/dist 打成一个文件夹。"""

from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

spec_dir = Path(SPECPATH)
backend = spec_dir.parent
repo = backend.parent

hiddenimports = (
    collect_submodules("uvicorn")
    + collect_submodules("fastapi")
    + collect_submodules("openpyxl")
    + collect_submodules("python_multipart")
)

a = Analysis(
    [str(spec_dir / "entry.py")],
    pathex=[str(backend)],
    binaries=[],
    datas=[(str(repo / "frontend" / "dist"), "frontend/dist")],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "httpx"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ExamReview",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="ExamReview",
)
