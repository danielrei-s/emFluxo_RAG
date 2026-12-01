# -*- mode: python ; coding: utf-8 -*-
# PyInstaller (onedir) do motor local (F11-T12). Sem torch, Docling nem transformers.
#   uv run --with pyinstaller pyinstaller apps/local-engine/packaging/rag-local.spec
from PyInstaller.utils.hooks import collect_submodules

hidden = (
    collect_submodules("pydantic")
    + collect_submodules("uvicorn")
    + collect_submodules("rag_core")
    + collect_submodules("rag_local")
    + ["sqlcipher3", "onnxruntime", "watchdog.observers", "keyring.backends"]
)
excluded = ["torch", "torchvision", "docling", "transformers", "sentence_transformers", "tensorflow"]

a = Analysis(
    ["entry.py"],
    pathex=["../rag_local", "../../../packages/core"],
    hiddenimports=hidden,
    excludes=excluded,
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="rag-local", console=True)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="rag-local")
