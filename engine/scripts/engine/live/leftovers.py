"""engine.live.leftovers — end what a run left behind on macOS (Spec 126, 5.3).

Linux gives a run process numbers of its own, and all of it ends with the sandbox. macOS has
nothing of the kind: a child that starts a session of its own leaves the run's process group. But
a sandboxed process keeps its profile for life and hands it to its children, and the kernel says
what that profile allows a process (`sandbox_check`). So each run may read one folder of its own
and not the folder beside it, and a process that may do the first and not the second is of this
run. An ordinary process may read both; another sandbox may read both or neither.

The pair is read, not written: `srt`'s profile gives a run no folder of its own to write to, and
one added for this would let every script write.

`sandbox_check` is private to the system, in use for years (Chromium and WebKit call it). Every
doubt about it ends nothing and is said.
"""
from __future__ import annotations

import ctypes
import os
import secrets
import signal
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

_LIBRARY = "/usr/lib/libSystem.B.dylib"
_PATH_FILTER = 1  # SANDBOX_FILTER_PATH, as in WebKit's SandboxSPI.h
_OPERATION = b"file-read-data"  # what the profile's `(allow file-read* ...)` covers
_LIMIT_S = 3.0
_PAUSE_S = 0.05
_CANNOT = "cannot tell which processes are the run's"

#: (process, path) -> 0 allowed, 1 denied, anything else unknown
_Ask = Callable[[int, Path], int]


def applies() -> bool:
    return sys.platform == "darwin"


@dataclass(frozen=True)
class Mark:
    """The two folders that tell one run's processes from all others."""

    inside: Path  # the run may read it
    beside: Path  # and not this one


def mark(folder: Path) -> Mark:
    """Make the two folders in `folder`, which the run may not read otherwise."""
    folder = folder.resolve()  # the rules hold for resolved paths: /tmp is /private/tmp
    made = Mark(folder / "mark", folder / f"beside-{secrets.token_hex(8)}")
    made.inside.mkdir()
    made.beside.mkdir()
    return made


#: what was answered for (the run's folder, the folder beside it); None: not asked
_Answer = tuple[int | None, int]


def _pair(answer: _Answer) -> str:
    return f"{'not asked' if answer[0] is None else answer[0]},{answer[1]}"


def _answers(ask: _Ask, pid: int, own: Mark, *, both: bool = False) -> _Answer:
    """Ask `beside` first, and `inside` only after a refusal there (or with `both`).

    A process of someone else may enter a sandbox between two questions. Asked the other way
    round it could answer "allowed" while it had none and "denied" once it had one, and be taken
    for ours. A sandbox is never removed, so after a refusal the profile is final, and what is
    answered next comes from it."""
    beside = ask(pid, own.beside)
    return (ask(pid, own.inside) if both or beside == 1 else None), beside


@dataclass
class Report:
    """What one sweep did and saw. `why` is empty when nothing of the run is left."""

    why: str = ""
    scans: int = 0
    listed: int = 0
    own: _Answer | None = None  # what the engine itself was answered
    answers: dict[int, _Answer] = field(default_factory=dict)  # each process, last time
    ended: set[int] = field(default_factory=set)

    def answer(self, pid: int) -> str:
        return _pair(self.answers[pid]) if pid in self.answers else "not asked"

    @property
    def seen(self) -> str:
        """Counts and answers in one line: no path, name or number of a process."""
        counts = Counter(self.answers.values()).most_common()
        said = "; ".join(f"{_pair(answer)} x {count}" for answer, count in counts)
        own = _pair(self.own) if self.own else "not asked"
        return (f"{self.scans} scans of {self.listed} processes, {len(self.ended)} ended; "
                f"answers (run's folder, folder beside): {said or 'none'}; engine itself {own}")


def _load() -> _Ask:
    """`sandbox_check`, ready to be asked whether a process may read a path."""
    library = ctypes.CDLL(_LIBRARY, use_errno=True)
    check = library.sandbox_check
    # int sandbox_check(pid_t, const char *operation, enum sandbox_filter_type, ...). Only the
    # fixed three are declared: on Apple silicon a variadic argument is passed another way.
    check.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
    check.restype = ctypes.c_int
    # The system's own constant, so that asking leaves no line in the system's log.
    quiet = ctypes.c_int.in_dll(library, "SANDBOX_CHECK_NO_REPORT").value

    def ask(pid: int, path: Path) -> int:
        said = check(pid, _OPERATION, _PATH_FILTER | quiet, ctypes.c_char_p(os.fsencode(path)))
        return int(said)

    return ask


def _processes() -> list[tuple[int, int, int, str]]:
    """Every process: number, parent, user, state."""
    said = subprocess.run(
        ["/bin/ps", "-axo", "pid=,ppid=,uid=,stat="], capture_output=True, text=True,
        check=True, timeout=2, stdin=subprocess.DEVNULL,
    )
    rows = [line.split() for line in said.stdout.splitlines()]
    return [(int(row[0]), int(row[1]), int(row[2]), row[3]) for row in rows if len(row) == 4]


def _ourselves_and_above(rows: list[tuple[int, int, int, str]]) -> set[int]:
    parents = {pid: parent for pid, parent, _, _ in rows}
    line = {os.getpid(), os.getppid()}
    for pid in tuple(line):  # up the list's own parents, from us and from what the system says
        while (pid := parents.get(pid, 0)) > 1 and pid not in line:
            line.add(pid)
    return line


def _sweep(ask: _Ask, own: Mark, report: Report) -> None:
    """End every process of the run, until two looks in a row find none."""
    deadline = time.monotonic() + _LIMIT_S
    user, empty = os.getuid(), 0
    while empty < 2:
        rows = _processes()
        spared = _ourselves_and_above(rows)
        report.scans, report.listed, found = report.scans + 1, len(rows), 0
        for pid, _, uid, state in rows:
            if pid <= 1 or uid != user or pid in spared or state.startswith("Z"):
                continue
            answer = report.answers[pid] = _answers(ask, pid, own)
            if answer != (0, 1):
                continue
            found += 1
            try:  # at once after its answer, before its number can pass to another
                os.kill(pid, signal.SIGKILL)
                report.ended.add(pid)
            except OSError:
                pass  # gone already, or it stays and the time bound says so
        empty = 0 if found else empty + 1
        if found and time.monotonic() >= deadline:
            report.why = f"a process of the run was still there after {_LIMIT_S:g} s of ending it"
            return
        if empty < 2:
            time.sleep(_PAUSE_S)


def end(own: Mark) -> Report:
    """End what is left of the run with this mark. Never raises."""
    report = Report()
    try:
        ask = _load()
        report.own = _answers(ask, os.getpid(), own, both=True)  # both must say "allowed"
        if report.own != (0, 0):
            report.why = f"{_CANNOT}: for the engine itself it answered {_pair(report.own)}, not 0,0"
        else:
            _sweep(ask, own, report)
    except Exception as exc:
        report.why = f"{_CANNOT}: {type(exc).__name__}"
    return report
