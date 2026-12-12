# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""Real worker launch, including paths the Windows console can't encode."""
import os
import subprocess
import sys
from contextlib import closing

from dateacher import db, paths
from dateacher.gui import workers


def test_worker_command(tmp_path):
    with closing(db.connect()) as conn:
        db.set_state(conn, "lesson", "saved")
    target = tmp_path / "My őű backup.dahungariantutor"
    args = ["-I", "-m", "dateacher", "export-profile", "--", str(target)]
    command = workers.command(sys.executable, args)
    if os.name == "nt":
        assert command[0].lower().endswith("python.exe")
        assert "-X" in command
    result = subprocess.run(command, cwd=tmp_path, timeout=30, capture_output=True, check=True)
    assert target.is_file()
    assert target.name.encode() in result.stdout
    assert paths.database_file().exists()
