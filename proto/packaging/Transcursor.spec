# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Transcursor (onedir windowed build).

Usage:
    cd proto
    pyinstaller --clean --noconfirm Transcursor.spec

Optional: set TRANSCURSOR_BUNDLE_CUDA=1 to include cublas64_12.dll / cublasLt64_12.dll from site-packages.
Place `models/nllb-1.3b` (or `models/quickmt-en-ru`) and `settings.ini` next to `dist/Transcursor/Transcursor.exe`.
"""
import glob
import os
import site
from PyInstaller.utils.hooks import collect_all

datas = []
binaries = []
hiddenimports = [
    'pynput.keyboard._win32',
    'pynput.mouse._win32',
    'pystray._win32',
    'PIL._tkinter_finder',
    'tkinter',
    'tkinter.ttk',
    'tkinter.font',
    'tkinter.messagebox',
    'tkinter.colorchooser',
    'tkinter.filedialog',
]

for pkg in ('rapidocr', 'ctranslate2', 'onnxruntime', 'tokenizers', 'sentencepiece'):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

if os.environ.get('TRANSCURSOR_BUNDLE_CUDA') == '1':
    for root in list(site.getsitepackages()) + [site.getusersitepackages()]:
        for dll in glob.glob(os.path.join(root, 'nvidia', 'cublas', 'bin', '*.dll')):
            binaries.append((dll, 'cuda'))

a = Analysis(
    ['../lookup_tray.pyw'],
    pathex=['../src'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'torch',
        'torchvision',
        'transformers',
        'scipy',
        'matplotlib',
        'IPython',
        'jupyter',
        'pytest',
        'sympy',
        'kornia',
        'networkx',
        'huggingface_hub',
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Transcursor',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon='transcursor.ico',
    version='version_info.py',
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='Transcursor',
)
