"""age.py — when a record was written, on any machine.

`git clone` stamps every file with the time of the clone. In a cloud session, where each run starts
from a fresh one, mtime called an eleven-day-old handoff `age=0h`, and ordered an advisor's sessions
by nothing at all. A record carries its own date, so that date is read first.
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timedelta
from pathlib import Path

_DAY_IN_NAME = re.compile(r"^(\d{4}-\d{2}-\d{2})(?!\d)")


def written_at(path: Path, *, stamp: str | None = None) -> float:
    """The epoch at which *path* was written. Raises OSError when the file is gone.

    `stamp` is an ISO time the record states about itself, and it wins. Then the day in the
    filename. mtime decides only when it falls on that same day, where it adds the hour, or when
    neither of the other two exists. An edit on a later day therefore does not make a record
    younger: it cannot be told apart from a clone.
    """
    mtime = path.stat().st_mtime
    if stamp:
        try:
            return datetime.fromisoformat(stamp.strip("\"' ")).timestamp()
        except ValueError:
            pass
    named = _DAY_IN_NAME.match(path.name)
    if not named:
        return mtime
    try:
        day = datetime.strptime(named.group(1), "%Y-%m-%d")
    except ValueError:
        return mtime
    if datetime.fromtimestamp(mtime).date() == day.date():
        return mtime
    # The end of the named day is the youngest the file can be; never in the future.
    return min((day + timedelta(days=1)).timestamp() - 1, time.time())
