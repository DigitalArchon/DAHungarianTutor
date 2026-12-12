# SPDX-FileCopyrightText: 2026 Digital Archon
# SPDX-License-Identifier: GPL-3.0-or-later
import random
from datetime import datetime, timedelta, timezone

import pytest

from dateacher import trigger

TZ = timezone(timedelta(hours=10))


def at(h, m=0, day=1):
    return datetime(2026, 12, day, h, m, tzinfo=TZ)


@pytest.mark.parametrize("when,expected", [
    (at(9), True), (at(23, 59), True), (at(0, 30), True), (at(1), False), (at(8, 59), False),
])
def test_active_hours_wrapping_midnight(when, expected):
    assert trigger.in_active_hours(when, "09:00-01:00") is expected


def test_active_hours_same_day_and_always():
    assert trigger.in_active_hours(at(12), "09:00-17:00")
    assert not trigger.in_active_hours(at(17), "09:00-17:00")
    assert trigger.in_active_hours(at(3), "00:00-00:00")


def test_system_clock_is_consulted_without_a_zone_file(monkeypatch):
    from unittest.mock import Mock

    clock = Mock()
    clock.now.return_value.astimezone.side_effect = [at(8), at(9)]
    monkeypatch.setattr(trigger, "_ZONE", None)
    monkeypatch.setattr(trigger, "datetime", clock)
    assert trigger.now_local() == at(8)
    assert trigger.now_local() == at(9)


def test_gap_is_within_bounds_inside_active_hours():
    rng = random.Random(3)
    for _ in range(200):
        nxt = trigger.next_lesson_at(at(12), "09:00-01:00", 12, 60, rng)
        assert timedelta(minutes=12) <= nxt - at(12) <= timedelta(minutes=60)


def test_outside_active_hours_moves_to_next_start():
    nxt = trigger.next_lesson_at(at(0, 50), "09:00-01:00", 12, 60, random.Random(1))
    assert at(9) < nxt <= at(9, 10)


def test_a_short_window_still_gets_its_lessons_inside_it():
    rng = random.Random(5)
    for _ in range(200):
        nxt = trigger.next_lesson_at(at(12), "09:00-09:05", 12, 60, rng)
        assert trigger.in_active_hours(nxt, "09:00-09:05")


def test_pause_until_tomorrow():
    assert trigger.tomorrow_morning(at(15), "09:00-01:00", "07:00") == at(9, day=2)
    # Not been to bed yet: later this morning.
    assert trigger.tomorrow_morning(at(0, 30, day=2), "09:00-01:00", "07:00") == at(9, day=2)
    # Up before the hours start: still tomorrow, not in an hour.
    assert trigger.tomorrow_morning(at(8), "09:00-01:00", "07:00") == at(9, day=2)
    assert trigger.tomorrow_morning(at(6, 30), "06:00-22:00", "07:00") == at(6, day=2)
    # Hours that never end: the morning, not midnight tonight.
    assert trigger.tomorrow_morning(at(15), "00:00-00:00", "07:00") == at(7, day=2)
    assert trigger.tomorrow_morning(at(3, day=2), "00:00-00:00", "07:00") == at(7, day=2)


def test_tomorrow_morning_keeps_the_clock_time_across_a_dst_change():
    from zoneinfo import ZoneInfo
    budapest = ZoneInfo("Europe/Budapest")
    # The night summer time starts (2027-03-28, 02:00 -> 03:00).
    late = datetime(2027, 3, 27, 23, 30, tzinfo=budapest)
    morning = trigger.tomorrow_morning(late, "09:00-01:00", "07:00")
    assert (morning.hour, morning.minute, morning.utcoffset()) == (9, 0, timedelta(hours=2))
    start = trigger.next_active_start(datetime(2027, 3, 28, 1, 30, tzinfo=budapest),
                                      "09:00-01:00")
    assert (start.day, start.hour) == (28, 9) and start.utcoffset() == timedelta(hours=2)
