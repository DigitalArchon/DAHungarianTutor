# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Launch helpers directly, so Stop always targets the working process."""
from __future__ import annotations

import os
import sys
import sysconfig
from pathlib import Path


def command(executable: str, args: list[str]) -> list[str]:
    """The isolated Python command for a worker, with UTF-8 pipes on Windows."""
    if os.name != "nt":
        return [executable, *args]
    # The Windows venv executable forwards to another process. Killing the
    # forwarder would leave an import writing to the database after Cancel.
    python = Path(sys._base_executable).with_name("python.exe")
    if sys.prefix == sys.base_prefix:
        return [str(python), "-X", "utf8", *args]
    assert args[:2] == ["-I", "-m"]
    # Add only our installed package and the venv's dependencies, even for an
    # editable source install. Ignore user site, current directory and PYTHONPATH.
    roots = [str(Path(__file__).absolute().parents[2]), sysconfig.get_path("purelib")]
    bootstrap = ("import runpy,sys; sys.path[:0]=sys.argv[1:3]; del sys.argv[:3]; "
                 "runpy.run_module(sys.argv[0],run_name='__main__',alter_sys=True)")
    return [str(python), "-I", "-X", "utf8", "-c", bootstrap, *roots, *args[2:]]


def configure(process, executable: str, args: list[str]) -> None:
    program, *arguments = command(executable, args)
    process.setProgram(program)
    process.setArguments(arguments)
