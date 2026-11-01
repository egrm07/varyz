from __future__ import annotations

from pathlib import Path

from varyz import windows_python
from varyz.windows_python import CONSOLE, GUI, console_launcher, repair, subsystem


def program(path: Path, kind: int, padding: bytes = b"") -> Path:
    """The smallest file subsystem() reads as a Windows program of `kind`."""
    head = bytearray(0x40 + 4 + 20 + 68 + 2)
    head[:2] = b"MZ"
    head[0x3C:0x40] = (0x40).to_bytes(4, "little")
    head[0x40:0x44] = b"PE\0\0"
    head[-2:] = kind.to_bytes(2, "little")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(head) + padding)
    return path


def environment(tmp_path: Path, launcher: int, *, base_launcher: int | None = GUI) -> Path:
    home = tmp_path / "base"
    home.mkdir()
    if base_launcher is not None:
        program(home / "Lib/venv/scripts/nt/pythonw.exe", base_launcher, b"base")
    venv = tmp_path / "venv"
    (venv / "Scripts").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text(f"home = {home}\nversion_info = 3.12.13\n",
                                     encoding="utf-8")
    program(venv / "Scripts/python.exe", CONSOLE)
    program(venv / "Scripts/pythonw.exe", launcher)
    return venv / "Scripts/python.exe"


def test_subsystem_reads_gui_console_and_rejects_other_files(tmp_path):
    assert subsystem(program(tmp_path / "a.exe", GUI)) == GUI
    assert subsystem(program(tmp_path / "b.exe", CONSOLE)) == CONSOLE
    (tmp_path / "empty.exe").touch()
    assert subsystem(tmp_path / "empty.exe") is None
    assert subsystem(tmp_path / "missing.exe") is None


def test_console_pythonw_is_reported_and_replaced_by_the_base_launcher(tmp_path):
    python = environment(tmp_path, CONSOLE)
    assert console_launcher(python) == python.with_name("pythonw.exe")
    assert repair(python)
    assert console_launcher(python) is None
    assert python.with_name("pythonw.exe").read_bytes().endswith(b"base")
    assert subsystem(python) == CONSOLE  # python.exe itself is left alone


def test_windowless_pythonw_is_left_untouched(tmp_path):
    python = environment(tmp_path, GUI)
    before = python.with_name("pythonw.exe").read_bytes()
    assert repair(python)
    assert python.with_name("pythonw.exe").read_bytes() == before


def test_no_windowless_source_keeps_the_console_copy(tmp_path):
    python = environment(tmp_path, CONSOLE, base_launcher=CONSOLE)
    assert not repair(python)
    assert windows_python.windowless_python(python) is None
    assert subsystem(python.with_name("pythonw.exe")) == CONSOLE
    assert list(python.parent.glob("pythonw.exe.*")) == []


def test_running_launcher_is_renamed_aside_then_replaced(tmp_path, monkeypatch):
    python = environment(tmp_path, CONSOLE)
    target = python.with_name("pythonw.exe")
    real_replace = windows_python.os.replace
    refused = []

    def replace(src, dst):
        # Windows refuses to overwrite a program that is running, once.
        if Path(dst) == target and Path(src).suffix == ".new" and not refused:
            refused.append(src)
            raise PermissionError("in use")
        return real_replace(src, dst)

    monkeypatch.setattr(windows_python.os, "replace", replace)
    assert repair(python)
    assert refused
    assert subsystem(target) == GUI
