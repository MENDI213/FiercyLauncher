import os
# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_submodules, collect_data_files

# Explicitly bundle the public certifi CA list. requests needs this at runtime;
# package_release.py preserves this exact public file while still excluding private PEMs.
certifi_data = collect_data_files("certifi")
certifi_hidden = collect_submodules("certifi")

hidden = [
    "PyQt5.QtCore", "PyQt5.QtGui", "PyQt5.QtWidgets",
    "minecraft_launcher_lib", "minecraft_launcher_lib.install",
    "minecraft_launcher_lib.command", "minecraft_launcher_lib.runtime",
    "minecraft_launcher_lib.mod_loader", "minecraft_launcher_lib.microsoft_account",
    "keyring", "requests", "packaging.version", "psutil",
    "keyring.backends.Windows", "keyring.backends.SecretService",
    "PyQt5.QtSvg", "pypresence", "psutil",
    "certifi", "certifi.core",
]
for _pkg in ("core", "services", "utils", "config", "ui", "widgets", "animations", "styles"):
    hidden += collect_submodules(_pkg)
hidden += collect_submodules("minecraft_launcher_lib")
hidden += collect_submodules("keyring")
hidden += certifi_hidden
data_files = [
    ("assets", "assets"),
    ("content", "content"),
    ("config/discord.json", "config"), ("config/server.json", "config"),
    ("config/release_public_key.txt", "config"),
    *collect_data_files("minecraft_launcher_lib"),
    *certifi_data,
]

# Ключ CurseForge попадает в сборку только если CI записал config/secrets.local.json из секрета.
if os.path.exists("config/secrets.local.json"):
    data_files.append(("config/secrets.local.json", "config"))

a = Analysis(
    ["main.py"], pathex=["."], binaries=[], datas=data_files,
    hiddenimports=hidden, hookspath=[], hooksconfig={}, runtime_hooks=["rthook_tls.py"],
    excludes=["tkinter", "matplotlib", "numpy", "pandas", "scipy", "cv2"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name="FiercyLauncher",
    debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
    console=False, disable_windowed_traceback=False, argv_emulation=False,
    target_arch=None, codesign_identity=None, entitlements_file=None,
    icon="assets/icon.ico",
    version="build/version_info.txt" if os.path.exists("build/version_info.txt") else None,
)
coll = COLLECT(
    exe, a.binaries, a.datas, strip=False, upx=False,
    upx_exclude=[], name="FiercyLauncher",
)
