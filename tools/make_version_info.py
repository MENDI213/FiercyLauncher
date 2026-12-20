"""Генерирует version_info.txt для PyInstaller: в «Свойства → Подробно» будут издатель и версия."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
version = re.search(r'LAUNCHER_VERSION\s*=\s*"([^"]+)"', (ROOT / "config" / "version.py").read_text(encoding="utf-8")).group(1)
parts = ([int(p) for p in re.findall(r"\d+", version)] + [0, 0, 0, 0])[:4]
tuple_text = ", ".join(map(str, parts))
text = f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers=({tuple_text}), prodvers=({tuple_text}), mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'Fiercy'),
      StringStruct('FileDescription', 'FiercyLauncher - Minecraft launcher'),
      StringStruct('FileVersion', '{version}'),
      StringStruct('InternalName', 'FiercyLauncher'),
      StringStruct('LegalCopyright', 'Copyright (c) Fiercy'),
      StringStruct('OriginalFilename', 'FiercyLauncher.exe'),
      StringStruct('ProductName', 'FiercyLauncher'),
      StringStruct('ProductVersion', '{version}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
out = ROOT / "build"
out.mkdir(exist_ok=True)
(out / "version_info.txt").write_text(text, encoding="utf-8")
print(f"Generated build/version_info.txt for version {version}")
