# -*- mode: python ; coding: utf-8 -*-
import re
from pathlib import Path
from PyInstaller.utils.hooks import collect_all
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
)

# Версія у властивостях exe: єдине джерело - netops/__init__.py
version = re.search(r'__version__ = "([^"]+)"', Path('netops/__init__.py').read_text(encoding='utf-8')).group(1)
numbers = tuple(int(n) for n in re.match(r'(\d+)\.(\d+)\.(\d+)', version).groups()) + (0,)
version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=numbers, prodvers=numbers),
    kids=[
        StringFileInfo([StringTable('040904B0', [
            StringStruct('FileDescription', 'Dead Zone'),
            StringStruct('FileVersion', version),
            StringStruct('InternalName', 'Dead Zone'),
            StringStruct('OriginalFilename', 'Dead Zone.exe'),
            StringStruct('ProductName', 'Dead Zone'),
            StringStruct('ProductVersion', version),
        ])]),
        VarFileInfo([VarStruct('Translation', [0x0409, 1200])]),
    ],
)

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

# Каталоги перекладів (gettext): без .mo застосунок показує англійські рядки
datas += [
    (str(mo_path), str(mo_path.parent))
    for mo_path in Path('netops/locale').glob('*/LC_MESSAGES/*.mo')
]
datas += [
    (str(icon_path), 'netops/assets/ico')
    for icon_path in list(Path('netops/assets/ico').glob('*.png')) + [Path('netops/assets/ico/icon.ico')]
]
# Звуки сповіщень
datas += [
    (str(sound_path), 'netops/assets/sounds')
    for sound_path in Path('netops/assets/sounds').glob('*.wav')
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

# Збірка текою (onedir): запускається швидше за один файл, бо не розпаковується щоразу в %TEMP%
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Dead Zone',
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
    icon='netops/assets/ico/icon.ico',
    version=version_info,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name='Dead Zone',
)
