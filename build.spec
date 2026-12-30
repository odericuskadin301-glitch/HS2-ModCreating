# -*- mode: python ; coding: utf-8 -*-
# 打包命令：pyinstaller build.spec --noconfirm
# 输出目录：dist/HS2ModTool/

import os
from importlib.util import find_spec

from PyInstaller.utils.hooks import collect_data_files

# 贴图替换依赖 UnityPy 及其原生扩展：
# - UnityPy：resources/lzma.tpk（importlib.resources 读取）、UnityPyBoost*.pyd；
# - fmod_toolkit：UnityPy.export 导入时加载 libfmod/Windows/x64/fmod.dll（按 __file__ 定位）；
# - etcpak / astc_encoder / texture2ddecoder：多版本 CPU 指令集 .pyd（运行时按 CPU 动态导入）。
_DEP_PACKAGES = ('UnityPy', 'fmod_toolkit', 'etcpak', 'astc_encoder', 'texture2ddecoder')


def _package_root(package: str) -> str:
    spec = find_spec(package)
    if spec is None or not spec.submodule_search_locations:
        raise RuntimeError(f'缺少依赖包：{package}')
    return list(spec.submodule_search_locations)[0]


def _package_binaries(package: str) -> list:
    root = _package_root(package)
    parent = os.path.dirname(root)
    result = []
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            if name.endswith(('.pyd', '.dll')):
                dest = os.path.relpath(dirpath, parent)
                result.append((os.path.join(dirpath, name), dest))
    return result


unitypy_datas = collect_data_files('UnityPy', excludes=['**/*.pyd'])
for _pkg in ('fmod_toolkit', 'etcpak', 'astc_encoder', 'texture2ddecoder'):
    unitypy_datas += collect_data_files(_pkg, excludes=['**/*.pyd', '**/*.dll'])
# etcpak / astc_encoder 通过 archspec 检测 CPU，需要其 json/cpu/*.json 数据
unitypy_datas += collect_data_files('archspec')
unitypy_binaries = []
for _pkg in _DEP_PACKAGES:
    unitypy_binaries += _package_binaries(_pkg)

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=unitypy_binaries,
    datas=[('blender_skin_worker.py', 'workers'),
           ('heel_weight_worker.py', 'workers'),
           ('heel_bones.py', 'workers'),
           ('blender_extract_worker.py', 'workers'),
           ('sb3u', 'sb3u'),
           ('resource', 'resource'),
           ('web', 'web'),
           *unitypy_datas],
    hiddenimports=['PySide6.QtCore', 'PySide6.QtGui', 'PySide6.QtWidgets',
                   'PySide6.QtWebChannel', 'PySide6.QtWebEngineWidgets',
                   'PySide6.QtWebEngineCore', 'bridge',
                   'blender_skin', 'style', 'blender_weight',
                   'heel_bones', 'texture_repack', 'clothes_mod',
                   'blend_extract', 'app_settings', 'UnityPy', 'PIL'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'PySide6.QtQml', 'PySide6.QtQuick', 'PySide6.QtMultimedia',
        'tkinter', 'torch', 'numpy', 'pandas', 'cv2',
        # UnityPy/fsspec 的可选依赖，本工具不使用，排除以减小体积
        'matplotlib', 'contourpy', 'pydantic', 'jinja2', 'dateutil',
        'urllib3', 'certifi', 'charset_normalizer', 'tzdata',
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='HS2ModTool',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    name='HS2ModTool',
)
