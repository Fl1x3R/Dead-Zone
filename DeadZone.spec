# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_all

datas = []
binaries = []
hiddenimports = []

# keyring - з бекендами (Windows Credential Manager знаходиться через entry points)
# winrt - вартість з'єднання (лімітне / мобільне); імпортується лише всередині функції
for pkg in ('netops', 'pysnmp', 'pyqtgraph', 'zeroconf', 'scapy', 'keyring', 'winrt'):
    tmp_ret = collect_all(pkg)
    datas += tmp_ret[0]
    binaries += tmp_ret[1]
    hiddenimports += tmp_ret[2]

datas += [
    ('netops/gui/Logo.png', 'netops/gui'),
]
# Каталоги перекладів (gettext): без .mo застосунок показує англійські рядки
datas += [
    (str(mo_path), str(mo_path.parent))
    for mo_path in Path('netops/locale').glob('*/LC_MESSAGES/*.mo')
]
datas += [
    (str(icon_path), 'netops/assets/ico')
    for icon_path in list(Path('netops/assets/ico').glob('*.png')) + [Path('netops/assets/ico/icon.ico')]
]
# Офлайн-таблиці моделей пристроїв (напр. apple_models.json): без мережевих запитів під час роботи
datas += [
    (str(data_path), 'netops/assets/data')
    for data_path in Path('netops/assets/data').glob('*.json')
]

a = Analysis(
    ['run.py'],
    pathex=['.'],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='Dead Zone',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon='netops/assets/ico/icon.ico',
)
