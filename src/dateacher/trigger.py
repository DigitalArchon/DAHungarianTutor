# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
"""When the next lesson pops up (design doc §3.1, M1 part).

A random gap between min_gap and max_gap minutes, moved to the start of the
active hours when it would fall outside them. Times here are timezone-aware
local datetimes: from now_local(), which carries the zone's DST rules, so
"tomorrow at 09:00" is 09:00 on the clock even across a change to summer
time. The GUI checks the wall clock against next_at every few
seconds rather than trusting one long timer, so suspend/resume and clock
changes can't make it fire hours late.
"""

from __future__ import annotations

import os
import random
from datetime import datetime, time, timedelta, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def local_zone() -> tzinfo | None:
    """The system's time zone with its rules (not just today's UTC offset)."""
    try:
        name = os.environ.get("TZ", "").lstrip(":")
        if name:
            return ZoneInfo(name)
        if os.name == "nt":
            return None
        target = os.path.realpath("/etc/localtime")
        if "/zoneinfo/" in target:
            return ZoneInfo(target.split("/zoneinfo/", 1)[1])
        with open("/etc/localtime", "rb") as f:
            return ZoneInfo.from_file(f)
    except (OSError, ValueError, ZoneInfoNotFoundError):
        return None


_ZONE = local_zone()


def now_local() -> datetime:
    # Windows has no /etc/localtime. Ask the OS each time, so a tray app left
    # running over a clock change doesn't stay on the old offset all season.
    return datetime.now(_ZONE) if _ZONE is not None else datetime.now().astimezone()


def parse_hours(spec: str) -> tuple[time, time]:
    start, end = spec.split("-")
    h1, m1 = map(int, start.split(":"))
    h2, m2 = map(int, end.split(":"))
    return time(h1, m1), time(h2, m2)


def in_active_hours(when: datetime, spec: str) -> bool:
    start, end = parse_hours(spec)
    t = when.timetz().replace(tzinfo=None)
    if start == end:
        return True                      # "00:00-00:00": always
    if start < end:
        return start <= t < end
    return t >= start or t < end         # wraps past midnight


def next_active_start(when: datetime, spec: str) -> datetime:
    """The next moment at or after `when` that is inside the active hours."""
    if in_active_hours(when, spec):
        return when
    start, _ = parse_hours(spec)
    candidate = when.replace(hour=start.hour, minute=start.minute, second=0, microsecond=0)
    if candidate <= when:
        candidate += timedelta(days=1)
    return candidate


def next_lesson_at(now: datetime, spec: str, min_gap: int, max_gap: int,
                   rng: random.Random | None = None) -> datetime:
    rng = rng or random.Random()
    at = now + timedelta(minutes=rng.uniform(min_gap, max_gap))
    if not in_active_hours(at, spec):
        # Not straight on the hour, so it doesn't feel like an alarm clock; but within
        # the first half of the active hours, however short they are (09:00-09:05).
        start, end = parse_hours(spec)
        window = (end.hour * 60 + end.minute - start.hour * 60 - start.minute) % (24 * 60)
        late = min(min_gap, 10, window / 2)
        at = next_active_start(at, spec) + timedelta(minutes=rng.uniform(min(1, late), late))
    return at


def tomorrow_morning(now: datetime, spec: str, morning: str) -> datetime:
    """"Pause until tomorrow": the start of the active hours on the learner's next day.

    The day turns at the morning time (or at the start of the active hours, if that is
    earlier). Before it, it is still last night: 00:30 with 09:00-01:00 resumes at 09:00
    that morning, as the user hasn't been to bed yet. After it, today is today: 08:00
    resumes at 09:00 the next day. Hours that never end ("00:00-00:00") resume at the
    morning time.
    """
    start, end = parse_hours(spec)
    turn, _ = parse_hours(f"{morning}-{morning}")
    resume = turn if start == end else start
    day = now.date()
    if now.timetz().replace(tzinfo=None) < min(resume, turn):
        day -= timedelta(days=1)
    return datetime.combine(day + timedelta(days=1), resume, tzinfo=now.tzinfo)
