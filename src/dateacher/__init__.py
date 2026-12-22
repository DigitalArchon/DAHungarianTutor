# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""DAHungarianTutor: short Hungarian lessons from the system tray."""

# First, before anything outside the standard library is imported by any entry point (the
# tray app, its workers and helpers, the command line): nothing can switch telemetry on, and
# telemetry code loaded before this ran stops the start (no_telemetry.py).
from . import no_telemetry

no_telemetry.seal()

APP_NAME = "DAHungarianTutor"
__version__ = "1.0.0b10"
