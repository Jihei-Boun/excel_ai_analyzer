"""Recalculate every formula of a workbook with LibreOffice, to read the values an edit produced.

openpyxl keeps no cached values when it saves formulas, so an edited copy has formulas without
values. LibreOffice (headless) opens the copy, recalculates every formula (it is told to always
recalculate on load, never to trust stored values) and saves it again. Only the values are read
from that file; the copy given to the user stays the one openpyxl wrote.

Without LibreOffice, recalculate() returns None and the caller says so.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

TIMEOUT_SECONDS = 120
_ALWAYS_RECALCULATE = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<oor:items xmlns:oor="http://openoffice.org/2001/registry" '
    'xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">\n'
    '<item oor:path="/org.openoffice.Office.Calc/Formula/Load">'
    '<prop oor:name="OOXMLRecalcMode" oor:op="fuse"><value>0</value></prop></item>\n'
    "</oor:items>\n"
)


def available() -> bool:
    return _soffice() is not None


def _soffice() -> str | None:
    return shutil.which("soffice") or shutil.which("libreoffice")


def recalculate(data: bytes, *, timeout: int = TIMEOUT_SECONDS) -> bytes | None:
    """다시 계산한 통합문서의 바이트. LibreOffice가 없거나 실패하면 None."""
    soffice = _soffice()
    if soffice is None:
        return None
    with tempfile.TemporaryDirectory(prefix="recalc_") as tmp:
        root = Path(tmp)
        profile = root / "profile" / "user"
        profile.mkdir(parents=True)
        (profile / "registrymodifications.xcu").write_text(_ALWAYS_RECALCULATE, encoding="utf-8")
        source = root / "book.xlsx"
        source.write_bytes(data)
        out = root / "out"
        out.mkdir()
        try:
            subprocess.run(
                [
                    soffice,
                    f"-env:UserInstallation={(root / 'profile').as_uri()}",
                    "--headless",
                    "--calc",
                    "--convert-to",
                    "xlsx",
                    "--outdir",
                    str(out),
                    str(source),
                ],
                check=True,
                capture_output=True,
                timeout=timeout,
            )
        except (subprocess.SubprocessError, OSError):
            return None
        result = out / "book.xlsx"
        return result.read_bytes() if result.is_file() else None
