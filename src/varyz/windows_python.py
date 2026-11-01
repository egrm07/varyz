"""Keep a Python environment's pythonw.exe windowless.

uv 0.11 writes its console launcher as a venv's pythonw.exe as well as its
python.exe. Anything started through that pythonw.exe without a console of its
own (a scheduled task, a login script) then opens a terminal window that closes
a moment later. CPython ships the real windowless launcher next to its venv
module, so the fix is to copy that one back over the console copy.
"""

from __future__ import annotations

import contextlib
import os
import shutil
from pathlib import Path

GUI, CONSOLE = 2, 3


def subsystem(path: Path) -> int | None:
    """The PE subsystem of a Windows program: GUI (2), CONSOLE (3) or None."""
    try:
        with path.open("rb") as handle:
            head = handle.read(4096)
    except OSError:
        return None
    if head[:2] != b"MZ" or len(head) < 0x40:
        return None
    offset = int.from_bytes(head[0x3C:0x40], "little")
    # "PE\0\0", the 20-byte file header, then the optional header's subsystem at +68.
    field = offset + 4 + 20 + 68
    if head[offset:offset + 4] != b"PE\0\0" or len(head) < field + 2:
        return None
    return int.from_bytes(head[field:field + 2], "little")


def _home(scripts: Path) -> Path | None:
    try:
        text = (scripts.parent / "pyvenv.cfg").read_text(encoding="utf-8")
    except OSError:
        return None
    for line in text.splitlines():
        key, _, value = line.partition("=")
        if key.strip().lower() == "home" and value.strip():
            return Path(value.strip())
    return None


def console_launcher(python: Path) -> Path | None:
    """The pythonw.exe beside `python` when it would open a window, else None."""
    windowless = python.with_name("pythonw.exe")
    return windowless if subsystem(windowless) == CONSOLE else None


def repair(python: Path) -> bool:
    """Restore the windowless launcher beside `python`. True when it is windowless."""
    target = python.with_name("pythonw.exe")
    if subsystem(target) != CONSOLE:
        return subsystem(target) == GUI
    home = _home(target.parent)
    source = home / "Lib" / "venv" / "scripts" / "nt" / "pythonw.exe" if home else None
    if source is None or subsystem(source) != GUI:
        return False
    staged = target.with_name(f"pythonw.exe.{os.getpid()}.new")
    try:
        shutil.copyfile(source, staged)
        try:
            os.replace(staged, target)
        except PermissionError:
            # A running program cannot be overwritten on Windows, but it can be
            # renamed; the old copy goes once nothing runs from it.
            aside = target.with_name(f"pythonw.exe.{os.getpid()}.console")
            os.replace(target, aside)
            os.replace(staged, target)
    except OSError:
        staged.unlink(missing_ok=True)
        return False
    for old in target.parent.glob("pythonw.exe.*.console"):
        with contextlib.suppress(OSError):
            old.unlink()
    return subsystem(target) == GUI


def windowless_python(python: Path) -> Path | None:
    """pythonw.exe beside `python`, repaired first if needed; None if it opens a window."""
    windowless = python.with_name("pythonw.exe")
    if not windowless.is_file():
        return None
    return windowless if repair(python) else None
