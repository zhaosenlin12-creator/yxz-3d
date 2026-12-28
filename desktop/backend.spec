# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the 宜小智 backend (onedir).

Why onedir and not onefile: onefile unpacks ~400 MB into %TEMP% on every start,
which adds ten seconds to the first click and leaves a copy behind if the app is
killed.  onedir starts in well under a second.

Why the long exclude list: the build environment inherits a Python that also has
the local-inference stack (torch / diffusers / gradio / playwright) and a pile of
unrelated GUI packages (PyQt5, panda3d, arcade).  None of it belongs in a desktop
build that talks to cloud APIs, and every one of them costs tens to hundreds of
megabytes.  The backend imports all of them inside try/except guards, so the
feature simply reports "unavailable" -- which is what happens on a machine
without CUDA anyway.
"""
import os

BACKEND = os.path.join(SPECPATH, "..", "cartoon-print-studio", "backend")
CATALOG = os.path.join(BACKEND, "provider_catalog.json")
BACKEND_ASSETS = os.path.join(BACKEND, "assets")

# Data the backend reads at runtime, relative to its own `__file__`:
#   assets/laser/*.png  -- the laser card back templates (laser_card.py)
# Missing these is silent until someone asks for a card: the packaged build
# answered 404 for /api/laser_card while the source checkout worked.
DATAS = [(CATALOG, ".")]
if os.path.isdir(BACKEND_ASSETS):
    DATAS.append((BACKEND_ASSETS, "assets"))

EXCLUDES = [
    # local inference stack (not shipped: cloud paths only)
    "torch", "torchvision", "torchaudio", "torchmcubes", "diffusers", "transformers",
    "accelerate", "peft", "hy3dgen", "briarmbg", "tsr", "rembg", "pymeshlab",
    "pytorch_lightning", "lightning", "safetensors",
    # NOT excluded on purpose: `tokenizers` and `onnxruntime` belong to
    # faster-whisper, and `av` decodes its audio. Excluding tokenizers once made
    # local speech recognition fail with "No module named 'tokenizers'" in the
    # packaged build while the source checkout worked.
    # unrelated GUI / browser automation found in this Python
    "PyQt5", "PySide2", "PySide6", "panda3d", "arcade", "playwright", "patchright",
    "pywebview", "matplotlib", "pandas", "gradio", "sklearn", "tensorboard",
    # 打包时顺带捡进来的编辑器/下载辅助，运行期用不到（2026-12-15 实测可去）
    "jedi", "parso", "IPython", "jupyter", "notebook", "nbformat", "nbconvert",
    "skimage", "hf_xet", "Cython",
    # test-only
    "pytest", "_pytest", "unittest2",
]

HIDDEN = [
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "encodings.idna",
    "win32com.client",
    "win32crypt",
    "winreg",
]

a = Analysis(
    [os.path.join(BACKEND, "server.py")],
    pathex=[BACKEND],
    binaries=[],
    datas=DATAS,
    hiddenimports=HIDDEN,
    hookspath=[],
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="yxz-backend",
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
    name="yxz-backend",
)
