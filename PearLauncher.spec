# PyInstaller one-file build used for both release channels.
import os
from PyInstaller.utils.hooks import collect_all, collect_submodules

channel = os.environ.get("PEAR_BUILD_CHANNEL", "Teste").strip()
version = os.environ.get("PEAR_VERSION", "1.2.6").strip().lstrip("v")
if channel not in {"Teste", "Admin"}:
    raise RuntimeError("PEAR_BUILD_CHANNEL precisa ser Teste ou Admin")

datas = [
    ("pear_launcher/profile.json", "pear_launcher"),
    ("pear_launcher/profile-paper.json", "pear_launcher"),
    ("pear_launcher/client_config.json", "pear_launcher"),
    ("pear_launcher/client_mods.lock.json", "pear_launcher"),
    ("pear_launcher/client_mods.paper.lock.json", "pear_launcher"),
    ("pear_launcher/server_mods.lock.json", "pear_launcher"),
    ("pear_launcher/server_datapacks.lock.json", "pear_launcher"),
    ("pear_launcher/client_resource_packs.lock.json", "pear_launcher"),
    ("Pacote-Drive/manifest.json", "Pacote-Drive"),
    ("Pacote-Drive/Mods/Fabric/manifest-26.3.json", "Pacote-Drive/Mods/Fabric"),
    ("mods/pear-lobby-rules/build/libs/pear-lobby-rules-1.0.0+26.3.jar", "Pacote-Drive/Mods/Fabric"),
    ("Pacote-Drive/Server/config", "Pacote-Drive/Server/config"),
    ("Pacote-Drive/Server/datapacks", "Pacote-Drive/Server/datapacks"),
    ("Pacote-Drive/Versões/Fabric-0.20.1/fabric-installer-1.1.2.jar", "pear_launcher"),
]

binaries = []
hiddenimports = collect_submodules("keyring.backends")
psutil_data, psutil_binaries, psutil_hiddenimports = collect_all("psutil")
keyring_data, keyring_binaries, keyring_hiddenimports = collect_all("keyring")
datas += psutil_data
binaries += psutil_binaries
hiddenimports += psutil_hiddenimports
datas += keyring_data
binaries += keyring_binaries
hiddenimports += keyring_hiddenimports

a = Analysis(
    ["launcher_desktop.py"],
    pathex=[],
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
    name=f"PearLauncher-{channel}-v{version}",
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
)
