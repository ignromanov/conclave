"""A record's age comes from the record: in a fresh clone every mtime is the time of the clone."""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta

import pytest

from enginelib.age import written_at


def _file(tmp_path, name, mtime=None):
    path = tmp_path / name
    path.write_text("x")
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def test_a_fresh_clone_does_not_make_an_old_record_young(tmp_path):
    path = _file(tmp_path, "2026-01-05-a-to-b.md")
    assert datetime.fromtimestamp(written_at(path)).strftime("%Y-%m-%d") == "2026-01-05"


def test_mtime_adds_the_hour_on_the_named_day(tmp_path):
    at = datetime(2026, 1, 5, 9, 30).timestamp()
    assert written_at(_file(tmp_path, "2026-01-05-a.md", at)) == at


def test_a_stated_time_wins(tmp_path):
    path = _file(tmp_path, "2026-01-05-a.md")
    stamp = "2026-01-04T10:00:00-03:00"
    assert written_at(path, stamp=stamp) == datetime.fromisoformat(stamp).timestamp()


def test_an_unreadable_stamp_falls_through_to_the_name(tmp_path):
    path = _file(tmp_path, "2026-01-05-a.md")
    assert written_at(path, stamp="yesterday") == written_at(path)


@pytest.mark.parametrize("name", ["notes.md", "2026-13-45-a.md", "2026-01-051.md"])
def test_without_a_day_mtime_is_all_there_is(tmp_path, name):
    assert written_at(_file(tmp_path, name, 1_700_000_000)) == 1_700_000_000


def test_a_record_is_never_from_the_future(tmp_path):
    day = (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%d")
    assert written_at(_file(tmp_path, f"{day}-a.md")) <= time.time()
