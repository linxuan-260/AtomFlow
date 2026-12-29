# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：AtomFlow.exe（onedir，EXE + _internal 依赖目录）。"""
import os
from PyInstaller.utils.hooks import collect_all, collect_submodules

HERE = SPECPATH
ROOT = os.path.abspath(os.path.join(HERE, '..'))          # 科研助手
WEBUI = os.path.join(ROOT, 'webui')

NEXT = os.path.join(ROOT, 'next')
datas = [(os.path.join(NEXT, 'recipes'), 'recipes'),
         (os.path.join(ROOT, '_hfssh.cs'), 'observer')]
for file in ('query.ps1','worker.py','scan.py','results.py','monitor.sh'):
    datas.append((os.path.join(NEXT,'observer',file),'observer'))
binaries = []
hiddenimports = []

# pywebview（含 WebView2 SDK DLL、js/dom 资源、winforms/edgechromium 平台模块）
d, b, h = collect_all('webview')
datas += d
binaries += b
hiddenimports += h

hiddenimports += collect_submodules('pystray')
hiddenimports += collect_submodules('uvicorn')
hiddenimports += ['app', 'fastapi', 'starlette', 'pydantic', 'pydantic_core', 'anyio', 'h11',
                  'ps_bridge', 'service', 'parsers', 'mock', 'auth', 'profiles', 'workspace', 'workspace_fs', 'uploads', 'task_spec']

# 前端静态资源 + PowerShell 桥脚本（运行时从 _MEIPASS 读取）+ 应用图标
datas += [
    (os.path.join(WEBUI, 'frontend'), 'frontend'),
    (os.path.join(WEBUI, 'backend', 'ps'), 'backend/ps'),
    (os.path.join(WEBUI, 'backend', 'workspace_fs.py'), 'backend'),
    (os.path.join(HERE, 'assets'), 'assets'),
]

a = Analysis(
    [os.path.join(HERE, 'launcher.py')],
    pathex=[os.path.join(WEBUI, 'backend'), HERE, NEXT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'matplotlib', 'numpy', 'scipy', 'pandas', 'PyQt5', 'PyQt6', 'PySide6', 'IPython', 'pytest'],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='AtomFlow-M7',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=os.path.join(HERE, 'assets', 'app.ico'),
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='AtomFlow-M7',
)
