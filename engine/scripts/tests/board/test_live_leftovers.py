"""Ending what a run left behind on macOS (Spec 126, 5.3).

Linux has no `sandbox_check`, so the system's answers, the list of processes and `kill` are stood
in for: no process of this machine is asked about or signalled here.
"""
from __future__ import annotations

import ctypes
import json
import os
import signal
import subprocess
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest

from engine.live import leftovers, sandbox, sandbox_probe
from engine.live.sandbox import Access, run_sandboxed
from tests.board.test_live_sandbox import fake_srt, passed_probe, write

ME = os.getpid()
PARENT, GRANDPARENT = 700_001, 700_002
UID = os.getuid()
OURS = (0, 1)  # may read the run's folder, may not read the one beside it


class Machine:
    """Processes, what `sandbox_check` answers about each, and the signals sent."""

    def __init__(self, mark: leftovers.Mark) -> None:
        self.mark = mark
        self.rows = {ME: (PARENT, UID, "R"), PARENT: (GRANDPARENT, UID, "S"),
                     GRANDPARENT: (1, UID, "S"), 1: (0, 0, "S")}
        self.answers: dict[int, tuple[int, int]] = dict.fromkeys(self.rows, (0, 0))
        self.killed: list[int] = []
        self.asked: list[int] = []
        self.scans = 0
        self.born: dict[int, list[tuple[int, tuple[int, int]]]] = {}  # scan -> new processes
        self.immortal: set[int] = set()
        self.now = 0.0

    def add(self, pid: int, answer: tuple[int, int], *, uid: int = UID, state: str = "S") -> None:
        self.rows[pid] = (1, uid, state)
        self.answers[pid] = answer

    def processes(self) -> list[tuple[int, int, int, str]]:
        self.scans += 1
        for pid, answer in self.born.get(self.scans, []):
            self.add(pid, answer)
        return [(pid, *row) for pid, row in self.rows.items()]

    def ask(self, pid: int, path: Path) -> int:
        self.asked.append(pid)
        return self.answers[pid][(self.mark.inside, self.mark.beside).index(path)]

    def kill(self, pid: int, sig: int) -> None:
        assert sig == signal.SIGKILL
        self.killed.append(pid)
        if pid not in self.immortal:
            del self.rows[pid]

    def sleep(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def mark(tmp_path: Path) -> leftovers.Mark:
    return leftovers.mark(tmp_path)


@pytest.fixture
def machine(mark: leftovers.Mark, monkeypatch: pytest.MonkeyPatch) -> Machine:
    fake = Machine(mark)
    monkeypatch.setattr(leftovers, "_load", lambda: fake.ask)
    monkeypatch.setattr(leftovers, "_processes", fake.processes)
    monkeypatch.setattr(leftovers.os, "kill", fake.kill)
    monkeypatch.setattr(leftovers.time, "monotonic", lambda: fake.now)
    monkeypatch.setattr(leftovers.time, "sleep", fake.sleep)
    return fake


def test_the_mark_is_two_folders_side_by_side(mark: leftovers.Mark, tmp_path: Path) -> None:
    assert mark.inside.is_dir() and mark.beside.is_dir()
    assert mark.inside.parent == mark.beside.parent == tmp_path.resolve()
    (tmp_path / "other").mkdir()
    assert mark.beside.name != leftovers.mark(tmp_path / "other").beside.name


@pytest.mark.parametrize(("answer", "ended"), [
    ((0, 1), True),  # this run
    ((0, 0), False),  # an ordinary process, or a sandbox that reads everything
    ((1, 1), False),  # another sandbox that hides both, another run among them
    ((1, 0), False),
    ((-1, 1), False),  # an error says nothing
    ((0, -1), False),
    ((-1, -1), False),
    ((0, 2), False),  # only exactly 1 is a refusal
    ((2, 1), False),
])
def test_only_allowed_inside_and_denied_beside_is_ended(
    machine: Machine, mark: leftovers.Mark, answer: tuple[int, int], ended: bool
) -> None:
    machine.add(5000, answer)
    report = leftovers.end(mark)
    assert report.why == ""
    assert machine.killed == ([5000] if ended else [])


def test_a_process_that_enters_a_sandbox_between_the_questions_stays(
    machine: Machine, mark: leftovers.Mark, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another room's `sandbox-exec`: no sandbox at its first answer, shut out at the next."""
    machine.add(5000, (0, 0))
    machine.add(5001, OURS)

    def ask(pid: int, path: Path) -> int:
        said = machine.ask(pid, path)
        if pid == 5000:
            machine.answers[pid] = (1, 1)
        return said

    monkeypatch.setattr(leftovers, "_load", lambda: ask)
    assert leftovers.end(mark).why == ""
    assert machine.killed == [5001]


@pytest.mark.parametrize("beside", [0, -1, 2])
def test_the_runs_folder_is_asked_about_only_after_a_refusal_beside_it(
    machine: Machine, mark: leftovers.Mark, monkeypatch: pytest.MonkeyPatch, beside: int
) -> None:
    machine.add(5000, (0, beside))
    asked: list[Path] = []

    def ask(pid: int, path: Path) -> int:
        if pid == 5000:
            asked.append(path)
        return machine.ask(pid, path)

    monkeypatch.setattr(leftovers, "_load", lambda: ask)
    report = leftovers.end(mark)
    assert set(asked) == {mark.beside}
    assert report.answer(5000) == f"not asked,{beside}"
    assert f"not asked,{beside} x 1" in report.seen


def test_ourselves_our_line_others_users_and_low_numbers_are_never_touched(
    machine: Machine, mark: leftovers.Mark
) -> None:
    for pid in (ME, PARENT, GRANDPARENT, 1):
        machine.answers[pid] = OURS
    machine.answers[ME] = (0, 0)  # the self-check
    machine.add(0, OURS)
    machine.add(-5, OURS)
    machine.add(5000, OURS, uid=UID + 1)
    machine.add(5001, OURS, state="Z")  # already over
    machine.add(5002, OURS)
    assert leftovers.end(mark).why == ""
    assert machine.killed == [5002]
    assert not {PARENT, GRANDPARENT, 1, 0, -5, 5000, 5001} & set(machine.asked)


def test_two_empty_scans_in_a_row_end_it(machine: Machine, mark: leftovers.Mark) -> None:
    machine.born = {2: [(5000, OURS)]}  # appears after a scan that found nothing
    report = leftovers.end(mark)
    assert report.why == "" and machine.killed == [5000]
    assert machine.scans == report.scans == 4


def test_a_process_that_stays_ends_the_try_after_the_time_bound(
    machine: Machine, mark: leftovers.Mark
) -> None:
    machine.add(5000, OURS)
    machine.immortal = {5000}
    report = leftovers.end(mark)
    assert "still there" in report.why
    assert 3 <= machine.now < 3.5


def test_a_kill_that_finds_nothing_or_is_refused_does_not_raise(
    machine: Machine, mark: leftovers.Mark, monkeypatch: pytest.MonkeyPatch
) -> None:
    machine.add(5000, OURS)
    machine.add(5001, OURS)
    said = {5000: ProcessLookupError, 5001: PermissionError}

    def kill(pid: int, sig: int) -> None:
        if pid == 5000:
            del machine.rows[pid]
        raise said[pid]

    monkeypatch.setattr(leftovers.os, "kill", kill)
    assert "still there" in leftovers.end(mark).why


@pytest.mark.parametrize("own", [(1, 1), (0, 1), (-1, -1), (1, 0)])
def test_a_failed_self_check_ends_nothing(
    machine: Machine, mark: leftovers.Mark, own: tuple[int, int]
) -> None:
    machine.answers[ME] = own
    machine.add(5000, OURS)
    report = leftovers.end(mark)
    assert report.why.startswith("cannot tell which processes are the run's")
    assert machine.killed == [] and machine.scans == 0


@pytest.mark.parametrize("broken", ["_load", "_processes"])
def test_a_call_or_a_list_that_fails_ends_nothing(
    machine: Machine, mark: leftovers.Mark, monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    def fail() -> None:
        raise AttributeError("invented")

    machine.add(5000, OURS)
    monkeypatch.setattr(leftovers, broken, fail)
    assert "AttributeError" in leftovers.end(mark).why
    assert machine.killed == []


def test_what_was_seen_is_counts_and_answers_without_paths(
    machine: Machine, mark: leftovers.Mark
) -> None:
    machine.add(5000, OURS)
    machine.add(5001, (1, 1))
    seen = leftovers.end(mark).seen
    assert "1 ended" in seen and "0,1 x 1" in seen and "1,1 x 1" in seen
    assert "engine itself 0,0" in seen
    assert "/" not in seen and "\n" not in seen


def test_the_call_is_made_with_its_path_as_the_variadic_argument(
    mark: leftovers.Mark, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[tuple[object, ...]] = []

    class Function:
        def __call__(self, *args: object) -> int:
            asked.append(args)
            return 1

    class Library:
        sandbox_check = Function()

    class Flag(ctypes.c_int):
        @classmethod
        def in_dll(cls, library: object, name: str) -> Flag:
            assert name == "SANDBOX_CHECK_NO_REPORT"
            return cls(0x40000000)

    monkeypatch.setattr(ctypes, "c_int", Flag)
    monkeypatch.setattr(ctypes, "CDLL", lambda name, **k: Library())
    assert leftovers._load()(42, mark.inside) == 1
    pid, operation, kind, path = asked[0]
    assert (pid, operation, kind) == (42, b"file-read-data", 0x40000001)
    assert isinstance(path, ctypes.c_char_p) and path.value == os.fsencode(mark.inside)
    assert len(Library.sandbox_check.argtypes) == 3  # type: ignore[attr-defined]


def test_the_list_of_processes_holds_us() -> None:
    mine = [row for row in leftovers._processes() if row[0] == ME]
    assert mine and mine[0][1:3] == (os.getppid(), UID)


# ── a run ─────────────────────────────────────────────────────────────────


@pytest.fixture(autouse=True)
def _forget_the_probe() -> Iterator[None]:
    sandbox.forget()
    yield
    sandbox.forget()


def mac_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str, why: str = ""
) -> tuple[list[dict[str, object]], str]:
    """A run of `body` as on a Mac, with a stand-in for `srt` and for the sweep."""
    fake_srt(tmp_path, monkeypatch)
    passed_probe(monkeypatch)
    monkeypatch.setattr(sandbox.sys, "platform", "darwin")
    swept: list[dict[str, object]] = []
    settings: list[dict[str, object]] = []
    built = sandbox.build_settings

    def build(*args: object, **kwargs: object) -> dict[str, object]:
        settings.append(built(*args, **kwargs))  # type: ignore[arg-type]
        return settings[-1]

    def end(mark: leftovers.Mark) -> leftovers.Report:
        swept.append({"mark": mark, "there": mark.inside.is_dir() and mark.beside.is_dir(),
                      "settings": settings[-1]})
        return leftovers.Report(why=why)

    monkeypatch.setattr(sandbox, "build_settings", build)
    monkeypatch.setattr(leftovers, "end", end)
    script = write(tmp_path / "scripts" / "s.sh", body)
    out = run_sandboxed(script, Access(read=()), cwd=tmp_path, avoid=(), timeout_s=2)
    return swept, out


@pytest.mark.parametrize("body", ["echo done\n", "exit 3\n", "sleep 30\n"])
def test_every_run_on_macos_is_swept_before_its_folder_goes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str
) -> None:
    swept: list[leftovers.Mark] = []
    monkeypatch.setattr(
        leftovers, "end",
        lambda mark: (swept.append(mark), leftovers.Report())[1] if mark.inside.is_dir() else None,
    )
    fake_srt(tmp_path, monkeypatch)
    passed_probe(monkeypatch)
    monkeypatch.setattr(sandbox.sys, "platform", "darwin")
    script = write(tmp_path / "scripts" / "s.sh", body)
    try:
        run_sandboxed(script, Access(read=()), cwd=tmp_path, avoid=(), timeout_s=1)
    except ValueError:
        pass
    assert len(swept) == 1 and not swept[0].inside.exists()


def test_a_run_may_read_its_own_folder_and_not_the_one_beside_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    swept, out = mac_run(tmp_path, monkeypatch, "echo done\n")
    assert out == "done\n" and swept[0]["there"]
    mark = swept[0]["mark"]
    assert isinstance(mark, leftovers.Mark)
    files = swept[0]["settings"]["filesystem"]  # type: ignore[index]
    opened = [Path(entry["path"]) for entry in files["allowRead"]]
    assert mark.inside in opened
    assert not any(mark.beside.is_relative_to(path) for path in opened)
    assert any(mark.beside.is_relative_to(e["path"]) for e in files["denyRead"]
               if isinstance(e, dict))
    assert files["allowWrite"] == []  # the mark gives a script nothing to write to


def test_a_run_that_leaves_something_behind_fails_with_the_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(ValueError, match="an invented leftover"):
        mac_run(tmp_path, monkeypatch, "echo done\n", why="an invented leftover")


def test_off_macos_nothing_is_swept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def no(mark: object) -> None:
        raise AssertionError("swept")

    monkeypatch.setattr(leftovers, "end", no)
    monkeypatch.setattr(sandbox.sys, "platform", "linux")
    fake_srt(tmp_path, monkeypatch)
    passed_probe(monkeypatch)
    script = write(tmp_path / "scripts" / "s.sh", "echo done\n")
    assert run_sandboxed(script, Access(read=()), cwd=tmp_path, avoid=()) == "done\n"


def test_an_engine_that_exits_sweeps_the_runs_it_has(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    swept: list[leftovers.Mark] = []
    monkeypatch.setattr(leftovers, "end", swept.append)
    mark = leftovers.mark(tmp_path)
    monkeypatch.setattr(sandbox, "_marks", {mark})
    monkeypatch.setattr(sandbox, "_ending", False)
    sandbox._end_live_runs()
    assert swept == [mark]


# ── the line of the check ─────────────────────────────────────────────────

LINE = "nothing outlives the time limit"
_SEEN = {"read": {}, "write": [], "local": [], "internet": [], "socket": "", "environment": [],
         "processes": "False", "keychain": "1100 1100"}


def line_of_a_trial(
    tmp_path: Path, *, report: leftovers.Report | None = None, ends_the_bystander: bool = False
) -> sandbox_probe.Check:
    """The line after a trial whose script runs are stood in for."""
    reports: list[leftovers.Report] = []
    holder = 0

    def run(
        script: Path, read: tuple[Path, ...], network: tuple[str, ...], env: Mapping[str, str],
        cwd: Path,
    ) -> str:
        nonlocal holder
        if "PROBE_PLAN" in env:
            holder = json.loads(env["PROBE_PLAN"])["holder"]
            return json.dumps(_SEEN)
        if "PROBE_URLS" in env:
            return "[]"
        if report:
            reports.append(report)
        if ends_the_bystander:
            os.kill(holder, signal.SIGKILL)  # the process this trial itself started
            os.waitid(os.P_PID, holder, os.WEXITED | os.WNOWAIT)
        return "started\n"

    checks = sandbox_probe.trial(run, tmp_path / "none", reports)
    return next(check for check in checks if check.name == LINE)


def test_the_line_is_green_when_the_bystander_lives(tmp_path: Path) -> None:
    line = line_of_a_trial(tmp_path, report=leftovers.Report())
    assert (line.ok, line.seen) == (True, "")


def test_a_bystander_that_was_ended_makes_the_line_red(tmp_path: Path) -> None:
    line = line_of_a_trial(tmp_path, report=leftovers.Report(), ends_the_bystander=True)
    assert not line.ok and line.checked
    assert "an ordinary process of yours" in line.why
    assert line.seen


def test_a_sweep_that_could_not_be_made_makes_the_line_red(tmp_path: Path) -> None:
    line = line_of_a_trial(tmp_path, report=leftovers.Report(why="an invented reason"))
    assert not line.ok and line.why == "an invented reason" and line.seen


def test_the_command_prints_what_was_seen_under_the_red_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from engine.cmd import room

    red = sandbox_probe.Check(LINE, False, "why", seen="counts")
    monkeypatch.setattr(sandbox, "sandbox_check", lambda: [red])
    monkeypatch.setattr(room, "_end_on_sigterm", lambda: None)
    assert room._sandbox_check(type("Args", (), {})()) == 1
    assert "FAILED  nothing outlives the time limit: why\n        seen: counts\n" in (
        capsys.readouterr().out
    )


def can_spawn_in_a_new_session() -> bool:
    try:
        pid = os.posix_spawn(sys.executable, [sys.executable, "-c", ""], {}, setsid=True)
    except (AttributeError, NotImplementedError):
        return False
    os.waitpid(pid, 0)
    return True


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_the_probe_leaves_each_kind_of_child(platform: str) -> None:
    """Run outside any sandbox: the children are this test's own, and it ends them."""
    mark = f"conclave-orphan-test-{os.urandom(8).hex()}"
    code = f"import sys; sys.platform = {platform!r}\n{sandbox_probe._PROBE_ORPHAN}"
    done = subprocess.run(
        [sys.executable, "-c", code], env={"PROBE_ORPHAN": mark[::-1]},
        capture_output=True, text=True, timeout=30,
    )
    found = sandbox_probe._marked(mark)
    for pid in found:
        os.kill(pid, signal.SIGKILL)
    assert done.stdout == "started\n", done.stderr
    # Popen everywhere; on macOS also one forked twice, and one of posix_spawn where offered.
    assert len(found) == (1 if platform == "linux" else 2 + can_spawn_in_a_new_session())
