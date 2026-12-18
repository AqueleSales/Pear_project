from __future__ import annotations

import re
import sys
from pathlib import Path


version = sys.argv[1].removeprefix("v") if len(sys.argv) > 1 else ""
if not re.fullmatch(r"\d+\.\d+\.\d+", version):
    raise SystemExit("Informe uma versão SemVer, como 1.2.0")

source = Path("launcher_desktop.py")
text = source.read_text(encoding="utf-8")
updated, count = re.subn(
    r'(?m)^CURRENT_VERSION = "[^\"]+"$',
    f'CURRENT_VERSION = "{version}"',
    text,
    count=1,
)
if count != 1:
    raise SystemExit("Não encontrei CURRENT_VERSION no launcher.")
source.write_text(updated, encoding="utf-8")
