"""The sandbox agent scripts run in (Spec 126, 5.3).

Tests marked `needs_srt` start the real tool and skip where it is not installed; CI installs it
and fails on a skip. The rest use a stand-in for `srt` and run everywhere.
"""
from __future__ import annotations

import argparse
import inspect
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from engine.cmd import room
from engine.live import leftovers, sandbox, sandbox_probe
from engine.live.builtins import Subject
from engine.live.runner import RunRefused, run_source
from engine.live.sandbox import SRT_VERSION, Access, build_settings, run_sandboxed
from enginelib.board.live import ScriptSource
from enginelib.board.registry import RoomRegistry

needs_srt = pytest.mark.skipif(
    shutil.which("srt") is None,
    reason=f"srt is not installed (npm i -g @anthropic-ai/sandbox-runtime@{SRT_VERSION})",
)


@pytest.fixture(autouse=True)
def _forget_the_probe() -> Iterator[None]:
    sandbox.forget()
    yield
    sandbox.forget()


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "my project's data"
    write(root / "notes.txt", "project-note")
    for name in (".env.local", "web/.env.production", "certs/a.pem", "certs/b.key",
                 ".git/config", ".claude/settings.local.json"):
        write(root / name, "never-readable")
    (root / "innocent.txt").symlink_to(root / ".env.local")
    write(tmp_path / "sibling" / "notes.txt", "sibling-note")
    return root


def run(project: Path, body: str, *, name: str = "s.py", **kwargs: object) -> str:
    script = write(project.parent / "scripts" / name, body)
    access = kwargs.pop("access", Access(read=(project,)))
    kwargs.setdefault("avoid", ())
    return run_sandboxed(script, access, cwd=project, **kwargs)  # type: ignore[arg-type]


def read_in_sandbox(project: Path, target: Path | str, **kwargs: object) -> str:
    return run(
        project,
        f"try:\n    print(open({str(target)!r}).read(), end='')\n"
        "except OSError as e:\n    print('refused', type(e).__name__, end='')\n",
        **kwargs,
    )


def running(marker: str) -> list[str]:
    ps = subprocess.run(["ps", "-axww", "-o", "command="], capture_output=True, text=True)
    # A sleep must be the whole command: a shell that only mentions it is not the script.
    whole = marker.startswith("sleep ")
    lines = ps.stdout.splitlines()
    return [line for line in lines if (line.strip() == marker if whole else marker in line)]


# ── without the tool ──────────────────────────────────────────────────────


def program(path: Path, text: str) -> Path:
    write(path, text).chmod(0o755)
    return path


def fake_srt(
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
    version: str = SRT_VERSION,
    then: str = 'exec "$@"',
) -> None:
    """A stand-in that reports a version and runs its command with no protection at all."""
    exe = program(
        # Beside the test's folder: a program inside the folder of a script is never run.
        folder.parent / f"{folder.name}-tool" / "bin" / "srt",
        f'#!/usr/bin/env bash\n[ "$1" = --version ] && {{ echo {version}; exit 0; }}\n'
        f'while [ "$1" != -- ]; do shift; done; shift; {then}\n',
    )
    monkeypatch.setenv("PATH", f"{exe.parent}{os.pathsep}{os.environ['PATH']}")
    # A stand-in is started as a command, on a Mac as well.
    monkeypatch.setattr(sandbox, "_launch", lambda srt, avoid: [str(srt)])


# The same for another engine process.
AS_A_COMMAND = "sandbox._launch = lambda srt, avoid: [str(srt)]\n"


# The thread of a run that the exit ends fails, as it should. Its traceback, printed while the
# interpreter shuts down, can abort the process (seen on macOS); earlier errors are still shown.
QUIET_AT_EXIT = "threading.excepthook = lambda a: sandbox._ending or threading.__excepthook__(a)\n"


def passed_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    """For a test of what happens after the probe, with a stand-in that could not pass it."""
    monkeypatch.setattr(sandbox, "_trial", lambda *a: [sandbox.Check("all", True, "")])


def refusal(script: Path, cwd: Path) -> str:
    with pytest.raises(RunRefused) as caught:
        run_sandboxed(script, Access(read=(cwd,)), cwd=cwd, avoid=())
    return caught.value.code


def marker_script(tmp_path: Path) -> tuple[Path, Path]:
    marker = tmp_path / "ran"
    return write(tmp_path / "s.sh", f"touch '{marker}'\n"), marker


def test_no_srt_means_no_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script, marker = marker_script(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert refusal(script, tmp_path) == "sandbox_missing"
    assert not marker.exists()


def test_a_relative_srt_on_path_is_not_trusted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_srt(tmp_path, monkeypatch)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", "bin")
    with pytest.raises(RunRefused) as caught:
        sandbox.find_srt()
    assert caught.value.code == "sandbox_missing"


def test_another_version_means_no_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script, marker = marker_script(tmp_path)
    fake_srt(tmp_path, monkeypatch, version="0.0.85")
    assert refusal(script, tmp_path) == "sandbox_version"
    assert not marker.exists()


def test_a_sandbox_that_protects_nothing_means_no_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script, marker = marker_script(tmp_path)
    fake_srt(tmp_path, monkeypatch)
    home = tmp_path / "home"  # its own, so that no other test's files are seen
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    with pytest.raises(RunRefused) as caught:
        sandbox.probe()
    assert caught.value.code == "sandbox_broken"
    assert refusal(script, tmp_path) == "sandbox_broken"
    assert not marker.exists()
    assert list(home.iterdir()) == []  # the check cleans up after itself


def test_the_probe_runs_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_srt(tmp_path, monkeypatch)
    trials = []

    def trial(srt: Path, *a: object) -> list[sandbox.Check]:
        trials.append(srt)
        return [sandbox.Check("a thing", False, "it did not hold")]

    monkeypatch.setattr(sandbox, "_trial", trial)
    for _ in range(3):
        with pytest.raises(RunRefused, match="it did not hold"):
            sandbox.probe()
    assert len(trials) == 1


@pytest.mark.parametrize("error", [OSError("no space"), ValueError("timed out after 20 s")])
def test_a_probe_that_errors_means_no_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    fake_srt(tmp_path, monkeypatch)

    def trial(*a: object) -> list[sandbox.Check]:
        raise error

    monkeypatch.setattr(sandbox, "_trial", trial)
    with pytest.raises(RunRefused) as caught:
        sandbox.probe()
    assert caught.value.code == "sandbox_broken"


def test_a_tool_replaced_after_the_probe_means_no_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_srt(tmp_path, monkeypatch)
    passed_probe(monkeypatch)
    sandbox.probe()
    with Path(str(shutil.which("srt"))).open("a") as handle:
        handle.write("# changed\n")
    with pytest.raises(RunRefused) as caught:
        sandbox.probe()
    assert caught.value.code == "sandbox_broken"


def settings_for(tmp_path: Path, access: Access) -> dict[str, object]:
    script = write(tmp_path / "s.py", "")
    interpreter = Path(shutil.which("bash") or "/bin/bash").resolve()
    return build_settings(access, script, tmp_path / "srt", interpreter)


def paths_of(entries: list[object]) -> set[str]:
    return {e["path"] if isinstance(e, dict) else e for e in entries}  # type: ignore[index,misc]


def test_settings_hide_home_and_temporary_files(project: Path, tmp_path: Path) -> None:
    settings = settings_for(tmp_path, Access(read=(project,), network=("api.example.com",)))
    files = settings["filesystem"]
    assert isinstance(files, dict)
    denied = paths_of(files["denyRead"])
    home = Path.home().resolve()
    assert str(home.parent if home.parent != Path("/") else home) in denied
    assert str(Path("/tmp").resolve()) in denied
    for name in ("**/.env*", "**/*.pem", "**/*.key", "**/.git/config",
                 "**/.claude/settings*.json"):
        assert f"{project.resolve()}/{sandbox._any_case(name)}" in denied
    assert str(project.resolve()) in paths_of(files["allowRead"])
    assert files["allowWrite"] == []
    assert settings["network"] == {"allowedDomains": ["api.example.com"], "deniedDomains": []}
    assert set(settings) == {"network", "filesystem"}  # no weaker-isolation switch


@pytest.mark.parametrize("asked", ["/", "~", "~/..", "/tmp", "~/.ssh/keys", "~/.claude",
                                   "p/.env.local", "p/a.pem", "p/.git/config", "p/x[1]",
                                   "p/.ENV", "p/A.PEM", "p/.Git/Config"])
def test_a_read_that_would_undo_the_rules_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, asked: str
) -> None:
    home = tmp_path / "people" / "me"
    monkeypatch.setenv("HOME", str(home))
    for name in (".ssh/keys", ".claude/x"):
        write(home / name, "k")
    for name in ("p/.env.local", "p/a.pem", "p/.git/config", "p/x[1]/f", "p/.ENV", "p/A.PEM",
                 "p/.Git/Config"):
        write(tmp_path / name, "k")
    path = Path(os.path.expanduser(asked))
    with pytest.raises(RunRefused) as caught:
        settings_for(tmp_path, Access(read=(path if path.is_absolute() else tmp_path / path,)))
    assert caught.value.code == "bad_source"


@pytest.mark.parametrize("name", ["PATH", "HOME", "NODE_OPTIONS", "LD_PRELOAD", "BASH_ENV",
                                  "DYLD_INSERT_LIBRARIES", "SRT_DEBUG"])
def test_a_variable_that_would_steer_the_tool_is_refused(tmp_path: Path, name: str) -> None:
    with pytest.raises(RunRefused) as caught:
        settings_for(tmp_path, Access(read=(), env={name: "x"}))
    assert caught.value.code == "bad_source"


_PRIVATE = (".claude.json", ".git-credentials", ".gitconfig", ".netrc", ".npmrc", ".pypirc",
            ".gnupg/key", ".docker/config.json", ".kube/config", "Library/Keychains/login")


@pytest.mark.parametrize("name", _PRIVATE)
def test_a_private_name_of_the_home_is_never_given(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    home = tmp_path / "people" / "me"
    monkeypatch.setenv("HOME", str(home))
    write(home / name, "k")
    top = home / Path(name).parts[0] if name.startswith(".") else home / "Library/Keychains"
    for asked in (home / name, top):
        with pytest.raises(RunRefused, match="keys or settings"):
            settings_for(tmp_path, Access(read=(asked,)))
    denied = paths_of(settings_for(tmp_path, Access(read=()))["filesystem"]["denyRead"])
    assert str(top.resolve()) in denied


@pytest.mark.parametrize("asked", ["/System", "/System/Volumes",
                                   "/System/Volumes/Data/Users/me/.ssh", "/system/volumes/data",
                                   "/.vol/16777220/2"])
def test_a_second_spelling_of_the_disk_is_never_given(tmp_path: Path, asked: str) -> None:
    # On macOS /home leads into /System/Volumes, so its parents are refused as holding a home.
    with pytest.raises(RunRefused, match="second spelling|holds a home"):
        settings_for(tmp_path, Access(read=(Path(asked),)))


def test_tools_in_hidden_folders_of_the_home_are_still_opened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "people" / "me"
    monkeypatch.setenv("HOME", str(home))
    node = program(home / ".nvm/versions/node/v22/bin/node", "")
    tool = write(home / ".local/lib/node_modules/srt/cli.js", "").parent
    lib = write(home / ".nvm/versions/node/v22/lib/x.so", "").parent
    settings = build_settings(Access(read=()), tmp_path / "s.js", tool, node, libraries=(lib,))
    allowed = paths_of(settings["filesystem"]["allowRead"])
    assert {str(node.resolve()), str(tool.resolve()), str(lib.resolve())} <= set(allowed)
    # None of the private files is there, and no rule is written for one that is not.
    denied = paths_of(settings["filesystem"]["denyRead"])
    assert not any(p.endswith((".netrc", ".npmrc", "Keychains")) for p in denied)


# ── with the tool ─────────────────────────────────────────────────────────


@needs_srt
@pytest.mark.parametrize("present", [_PRIVATE, (".netrc",), ()])
def test_private_files_of_the_home_stay_out_and_missing_ones_do_no_harm(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, present: tuple[str, ...]
) -> None:
    home = tmp_path / "people" / "me"
    home.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    for name in present:
        write(home / name, "never-readable")
    assert read_in_sandbox(project, project / "notes.txt") == "project-note"
    for name in present:
        assert read_in_sandbox(project, home / name).startswith("refused")


@needs_srt
def test_reads_a_project_file(project: Path) -> None:
    assert read_in_sandbox(project, project / "notes.txt") == "project-note"


@needs_srt
@pytest.mark.parametrize("name", [".env.local", "web/.env.production", "certs/a.pem",
                                  "certs/b.key", ".git/config", ".claude/settings.local.json",
                                  "innocent.txt", "../sibling/notes.txt"])
def test_cannot_read(project: Path, name: str) -> None:
    assert read_in_sandbox(project, project / name).startswith("refused")


@needs_srt
def test_cannot_read_a_file_in_home(project: Path) -> None:
    with tempfile.NamedTemporaryFile("w", dir=Path.home()) as canary:
        canary.write("home-note")
        canary.flush()
        assert read_in_sandbox(project, canary.name).startswith("refused")


@needs_srt
def test_cannot_read_the_shared_temporary_folder_of_the_tool(project: Path) -> None:
    shared = Path("/tmp/claude")
    made = not shared.exists()
    shared.mkdir(exist_ok=True)
    try:
        with tempfile.NamedTemporaryFile("w", dir=shared) as canary:
            canary.write("temp-note")
            canary.flush()
            assert read_in_sandbox(project, canary.name).startswith("refused")
    finally:
        if made:
            shared.rmdir()


@pytest.mark.parametrize("failures", [1, 9])
def test_a_shared_temporary_file_that_vanishes_under_the_start_is_tried_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failures: int
) -> None:
    # What bwrap says when a file it was told to hide goes between the listing and the start.
    count = tmp_path / "starts"
    fake_srt(
        tmp_path, monkeypatch,
        then=f"""echo x >> '{count}'; if [ $(wc -l < '{count}') -le {failures} ]; then """
        """echo "bwrap: Can't create file at /tmp/claude/x: Read-only file system" >&2; """
        'exit 1; fi; exec "$@"',
    )
    passed_probe(monkeypatch)
    script = write(tmp_path / "s.sh", "echo ran\n")
    if failures == 1:
        assert run_sandboxed(script, Access(read=()), cwd=tmp_path, avoid=()) == "ran\n"
    else:
        with pytest.raises(ValueError, match="bwrap"):
            run_sandboxed(script, Access(read=()), cwd=tmp_path, avoid=())
        assert len(count.read_text().splitlines()) == 3


@needs_srt
def test_cannot_write_to_the_project(project: Path) -> None:
    out = run(
        project,
        "for name in ['new.txt', 'notes.txt']:\n"
        "    try:\n        open(name, 'w').write('x'); print('wrote')\n"
        "    except OSError:\n        print('refused')\n",
    )
    assert out.split() == ["refused", "refused"]
    assert not (project / "new.txt").exists()
    assert (project / "notes.txt").read_text() == "project-note"


class _Hello(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"server-hello")

    def log_message(self, format: str, *args: object) -> None:
        pass


@needs_srt
def test_cannot_reach_the_network(project: Path) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Hello)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}/"
    try:
        out = run(
            project,
            "import os, socket, urllib.request\n"
            "os.environ.pop('no_proxy', None); os.environ.pop('NO_PROXY', None)\n"
            "proxy = urllib.request.ProxyHandler({'http': os.environ.get('HTTP_PROXY', '')})\n"
            "openers = [urllib.request.build_opener(urllib.request.ProxyHandler({})),\n"
            "           urllib.request.build_opener(proxy)]\n"
            f"for url in [{url!r}, 'http://example.com/']:\n"
            "    for opener in openers:\n"
            "        try:\n            print(opener.open(url, timeout=3).read()[:20])\n"
            "        except OSError:\n            print('refused')\n"
            "try:\n    socket.create_connection(('1.1.1.1', 443), 3); print('open')\n"
            "except OSError:\n    print('refused')\n",
        )
    finally:
        server.shutdown()
        server.server_close()
    assert out.split() == ["refused"] * 5


@needs_srt
def test_a_granted_host_is_reached_and_no_other(project: Path) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Hello)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_port
    try:
        out = run(
            project,
            "import os, urllib.request\n"
            "os.environ.pop('no_proxy', None); os.environ.pop('NO_PROXY', None)\n"
            "proxy = urllib.request.ProxyHandler({'http': os.environ['HTTP_PROXY']})\n"
            "opener = urllib.request.build_opener(proxy)\n"
            f"for url in ['http://localhost:{port}/', 'http://127.0.0.1:{port}/']:\n"
            "    try:\n        print(opener.open(url, timeout=5).read().decode())\n"
            "    except OSError:\n        print('refused')\n",
            access=Access(read=(project,), network=("localhost",)),
        )
    finally:
        server.shutdown()
        server.server_close()
    assert out.split() == ["server-hello", "refused"]


@needs_srt
def test_only_the_named_environment_arrives(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_TOKEN", "not-a-real-token")
    out = run(
        project,
        "import os\nprint([os.environ.get(n) for n in "
        "['FAKE_TOKEN', 'GRANTED', 'CONCLAVE_DATA']])\n",
        access=Access(read=(project,), env={"GRANTED": "yes", "CONCLAVE_DATA": "/d"}),
    )
    assert out.strip() == "[None, 'yes', '/d']"


@needs_srt
@pytest.mark.parametrize("name,body", [("s.sh", "echo from-bash\n"),
                                       ("s.js", "console.log('from-node')\n")])
def test_shell_and_node_scripts_run(project: Path, name: str, body: str) -> None:
    assert run(project, body, name=name).startswith("from-")


@needs_srt
def test_a_failing_script_says_its_last_line(project: Path) -> None:
    with pytest.raises(ValueError, match=r"exit code 3: the reason$"):
        run(project, "import sys\nprint('first', file=sys.stderr)\n"
                     "print('the reason', file=sys.stderr)\nsys.exit(3)\n")


@needs_srt
def test_a_slow_script_is_killed_with_its_children(project: Path) -> None:
    sandbox.probe()
    started = time.monotonic()
    with pytest.raises(ValueError, match="10 s"):
        run(project, "sleep 6117 &\n(sleep 6118; true) &\nsleep 60\n", name="s.sh")
    assert 9 < time.monotonic() - started < 14
    assert not running("sleep 611") and not running("sleep 60")


@needs_srt
def test_a_child_left_behind_by_a_good_run_is_killed(project: Path) -> None:
    out = run(project, "sleep 6119 >/dev/null 2>&1 &\necho done\n", name="s.sh")
    assert out.strip() == "done"
    time.sleep(0.5)
    assert not running("sleep 6119")


@needs_srt
def test_too_much_output_is_refused(project: Path) -> None:
    with pytest.raises(ValueError, match="65536 bytes"):
        run(project, "print('x' * 1_000_000)\n")


@needs_srt
def test_a_large_project_still_starts_quickly(project: Path) -> None:
    for folder in range(500):
        parent = project / ("node_modules" if folder % 2 else "src") / f"d{folder}"
        parent.mkdir(parents=True)
        for index in range(100):
            (parent / f"f{index}.js").touch()
    write(project / "node_modules" / "d1" / ".env", "never-readable")
    sandbox.probe()
    started = time.monotonic()
    assert read_in_sandbox(project, project / "node_modules/d1/.env").startswith("refused")
    took = time.monotonic() - started
    print(f"start over 50 000 files: {took:.2f} s")
    assert took < 2


# ── engine room sandbox-check ─────────────────────────────────────────────


def sandbox_check_command(prelude: str = "") -> subprocess.CompletedProcess[str]:
    run_it = "import runpy\nrunpy.run_module('engine', run_name='__main__', alter_sys=True)\n"
    start = ["-c", f"from engine.live import sandbox\n{prelude}{run_it}"] if prelude else [
        "-m", "engine"]
    return subprocess.run(
        [sys.executable, *start, "room", "sandbox-check"],
        capture_output=True, text=True, cwd=Path(__file__).resolve().parents[2],
    )


def test_sandbox_check_without_the_tool_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    done = sandbox_check_command()
    assert done.returncode == 1
    assert "FAILED  the sandbox tool is installed: srt is not on PATH" in done.stdout
    assert "Traceback" not in done.stderr


def test_sandbox_check_names_each_property_that_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_srt(tmp_path, monkeypatch)
    done = sandbox_check_command(AS_A_COMMAND)
    assert done.returncode == 1
    for line in ("secret files of the project are not readable: it read .env.local",
                 "the home folder is not readable",
                 "nothing can be written to the project or the home folder",
                 "a local server cannot be reached",
                 "the environment of other processes stays out",
                 "nothing outlives the time limit"):
        assert f"FAILED  {line}" in done.stdout
    assert not running("conclave-orphan-")
    assert "Traceback" not in done.stderr


@needs_srt
def test_sandbox_check_passes_here() -> None:
    done = sandbox_check_command()
    assert done.returncode == 0, done.stdout + done.stderr
    assert "FAILED" not in done.stdout
    assert done.stdout.count("ok      ") >= 10


# ── only absolute PATH entries, and none inside what a script may read ─────


@pytest.mark.parametrize("entry", ["tools", "", "{project}/node_modules/.bin",
                                   "{project}/../{name}/tools"])
def test_a_program_planted_in_the_project_is_never_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entry: str
) -> None:
    project = tmp_path / "proj"
    marker = tmp_path / "planted-ran"
    for folder in (project, project / "tools", project / "node_modules" / ".bin"):
        for name in ("bash", "python3", "node", "srt", "sleep"):
            program(folder / name, f"#!/bin/sh\ntouch '{marker}'\n")
    fake_srt(tmp_path, monkeypatch)
    passed_probe(monkeypatch)
    entry = entry.format(project=project, name=project.name)
    monkeypatch.setenv("PATH", f"{entry}{os.pathsep}{os.environ['PATH']}")
    script = write(tmp_path / "scripts" / "s.sh", "echo real\n")
    assert run_sandboxed(script, Access(read=(project,)), cwd=project, avoid=()) == "real\n"
    assert not marker.exists()


def test_the_script_still_starts_in_its_own_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_srt(tmp_path, monkeypatch)
    passed_probe(monkeypatch)
    project = tmp_path / "proj"
    project.mkdir()
    script = write(tmp_path / "scripts" / "s.sh", "pwd\n")
    assert run_sandboxed(script, Access(read=()), cwd=project, avoid=()).strip() == str(project.resolve())


# ── the script file is what it seems ──────────────────────────────────────


@pytest.mark.parametrize("case", ["a link", "in a linked folder", "a never-readable name",
                                  "in a private folder"])
def test_a_script_that_is_not_the_file_it_seems_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    home = tmp_path / "people" / "me"
    monkeypatch.setenv("HOME", str(home))
    fake_srt(tmp_path, monkeypatch)
    passed_probe(monkeypatch)
    scripts = tmp_path / "scripts"
    secret = write(home / ".ssh" / "invented.sh", "echo invented-marker\n")
    script = scripts / "me" / "s.sh"
    script.parent.mkdir(parents=True)
    if case == "a link":
        script.symlink_to(secret)
    elif case == "in a linked folder":
        script.parent.rmdir()
        write(tmp_path / "elsewhere" / "s.sh", "echo invented-marker\n")
        script.parent.symlink_to(tmp_path / "elsewhere")
    elif case == "a never-readable name":
        script = write(scripts / "me" / ".env.sh", "echo invented-marker\n")
    else:
        script = secret
    with pytest.raises(RunRefused) as caught:
        run_sandboxed(script, Access(read=()), cwd=tmp_path, avoid=())
    assert caught.value.code == "bad_source"
    assert "invented-marker" not in caught.value.detail


def test_a_link_above_the_scripts_folders_is_fine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_srt(tmp_path, monkeypatch)
    passed_probe(monkeypatch)
    write(tmp_path / "data" / "scripts" / "me" / "s.sh", "echo ran\n")
    (tmp_path / "link").symlink_to(tmp_path / "data")
    script = tmp_path / "link" / "scripts" / "me" / "s.sh"
    assert run_sandboxed(script, Access(read=()), cwd=tmp_path, avoid=()) == "ran\n"


# ── the interpreter ───────────────────────────────────────────────────────


def test_only_the_interpreter_and_its_own_libraries_are_opened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "people" / "me"
    monkeypatch.setenv("HOME", str(home))
    exe = program(home / ".local" / "bin" / "python3", "")
    stdlib = home / ".local" / "lib" / "python3.99"
    for folder in (stdlib, home / ".local" / "share" / "keyrings", home / "Library"):
        folder.mkdir(parents=True)
    script = write(tmp_path / "s.py", "")
    wide = (home / ".local", home / ".local" / "share", home / ".local" / "lib", home / "Library",
            home, home.parent)
    settings = build_settings(
        Access(read=()), script, tmp_path / "srt", exe, libraries=(stdlib, *wide)
    )
    opened = paths_of(settings["filesystem"]["allowRead"])
    assert opened == {str(p.resolve()) for p in (script, exe, stdlib)}


def shim(folder: Path, monkeypatch: pytest.MonkeyPatch, body: str) -> Path:
    exe = program(folder / "shims" / "python3", f"#!/bin/sh\n{body}\n")
    monkeypatch.setenv("PATH", f"{exe.parent}{os.pathsep}{os.environ['PATH']}")
    return exe


@needs_srt
def test_a_version_manager_shim_is_asked_for_the_real_interpreter(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "people" / "me"
    write(home / ".shim-version", sys.executable + "\n")
    monkeypatch.setenv("HOME", str(home))
    shim(tmp_path, monkeypatch, 'exec "$(cat "$HOME/.shim-version")" "$@"')
    assert run(project, "echo from-bash\n", name="s.sh") == "from-bash\n"


def test_a_shim_that_cannot_answer_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_srt(tmp_path, monkeypatch)
    exe = shim(tmp_path, monkeypatch, "echo no version is set >&2; exit 1")
    broken = [c for c in sandbox.sandbox_check() if not c.ok]
    assert str(exe) in broken[0].why and "shim" in broken[0].why


# ── the environment of other processes ────────────────────────────────────


def test_a_method_that_finds_nothing_is_not_checked() -> None:
    seen = {"read": {}, "write": [], "local": [], "internet": [], "grant": [],
            "socket": "refused", "environment": []}

    def line(processes: str) -> sandbox.Check:
        checks = sandbox_probe.judge(
            {**seen, "processes": processes}, "mark", [], method_works=False
        )
        return next(c for c in checks if "other processes" in c.name)

    assert (line("False").ok, line("False").checked) == (False, False)
    assert (line("True").ok, line("True").checked) == (False, True)  # seen: a plain failure


def test_a_property_not_checked_refuses_and_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    unknown = sandbox.Check("others", False, "no way to try", checked=False)
    fake_srt(tmp_path, monkeypatch)
    monkeypatch.setattr(sandbox, "_trial", lambda *a: [unknown])
    with pytest.raises(RunRefused, match="no way to try"):
        sandbox.probe()
    monkeypatch.setattr(room, "_end_on_sigterm", lambda: None)
    assert room._sandbox_check(argparse.Namespace()) == 1
    assert "not checked  others: no way to try" in capsys.readouterr().out


def test_the_method_is_tried_outside_the_sandbox_first() -> None:
    holder = sandbox_probe.holding({"SECRET_TOKEN": "invented-marker"})
    try:
        assert sandbox_probe.method_works(holder.pid, "invented-marker")
        assert not sandbox_probe.method_works(holder.pid, "another-marker")
    finally:
        holder.communicate()


# ── the engine going away ─────────────────────────────────────────────────


@pytest.fixture
def scratch() -> Iterator[Path]:
    """Scratch folders of another engine process: short, its own, gone after the test."""
    folder = Path(tempfile.mkdtemp(dir="/tmp", prefix="t-"))
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


def engine_process(body: str, scratch: Path) -> subprocess.Popen[str]:
    """Another engine process, with a stand-in probe."""
    code = (
        "import sys, threading, time\nfrom pathlib import Path\n"
        "from engine.live import sandbox\n" + QUIET_AT_EXIT +
        f"sandbox.SCRATCH = {str(scratch)!r}\n"
        "sandbox._trial = lambda *a: [sandbox.Check('all', True, '')]\n" + body
    )
    return subprocess.Popen(
        [sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[2], text=True
    )


def wait_for(condition: object, seconds: float = 10) -> bool:
    deadline = time.monotonic() + seconds
    while not condition():  # type: ignore[operator]
        if time.monotonic() > deadline:
            return False
        time.sleep(0.1)
    return True


def in_background(script: Path, timeout_s: float) -> str:
    return (
        f"script = Path({str(script)!r})\n"
        "threading.Thread(daemon=True, target=lambda: sandbox.run_sandboxed(\n"
        f"    script, sandbox.Access(read=()), cwd=script.parent, avoid=(), timeout_s={timeout_s})).start()\n"
    )


def test_an_engine_that_exits_leaves_no_script_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scratch: Path
) -> None:
    fake_srt(tmp_path, monkeypatch)
    script = write(tmp_path / "s.sh", f"touch '{tmp_path}/started'\nsleep 6131\n")
    engine = engine_process(
        AS_A_COMMAND + in_background(script, 60)
        + f"while not Path({str(tmp_path / 'started')!r}).exists(): time.sleep(0.05)\n",
        scratch,
    )
    try:
        assert engine.wait(20) == 0
    finally:
        engine.kill()
    assert wait_for(lambda: not running("sleep 6131"), 3)
    assert list(scratch.iterdir()) == []


@needs_srt
def test_the_script_of_a_killed_engine_ends_by_itself(project: Path, scratch: Path) -> None:
    script = write(project.parent / "scripts" / "s.sh", "sleep 6132\n")
    engine = engine_process(in_background(script, 1) + "time.sleep(60)\n", scratch)
    try:
        # The first run of this process has its own probe; wait until the script is there.
        assert wait_for(lambda: running("sleep 6132"), 20)
    finally:
        engine.kill()
        engine.wait()
    assert wait_for(lambda: not running("sleep 6132"), 12)


def test_an_ending_engine_makes_no_new_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scratch: Path
) -> None:
    # A run ended at exit may be tried again by its thread, after the folders were removed.
    fake_srt(tmp_path, monkeypatch)
    passed_probe(monkeypatch)
    monkeypatch.setattr(sandbox, "SCRATCH", str(scratch))
    monkeypatch.setattr(sandbox, "_ending", True)
    monkeypatch.setattr(sandbox.shutil, "rmtree", lambda *a, **k: None)  # the thread is cut off
    script = write(tmp_path / "s.sh", "echo 1\n")
    with pytest.raises(ValueError, match="stopping"):
        run_sandboxed(script, Access(read=()), cwd=tmp_path, avoid=())
    assert list(scratch.iterdir()) == []


def test_a_probe_cut_short_leaves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scratch: Path
) -> None:
    fake_srt(tmp_path, monkeypatch, then="sleep 6133")
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    engine = subprocess.Popen(
        [sys.executable, "-c",
         "import threading, time\nfrom engine.live import sandbox, sandbox_probe\n" + QUIET_AT_EXIT +
         f"sandbox.SCRATCH = sandbox_probe.SCRATCH = {str(scratch)!r}\n" + AS_A_COMMAND +
         "threading.Thread(daemon=True, target=sandbox.sandbox_check).start()\n"
         "time.sleep(3)\n"],
        cwd=Path(__file__).resolve().parents[2],
    )
    assert engine.wait(20) == 0
    assert list(scratch.iterdir()) == [] and list(home.iterdir()) == []
    assert wait_for(lambda: not running("sleep 6133"), 3)


def test_room_serve_ends_cleanly_on_sigterm(tmp_path: Path) -> None:
    server = subprocess.Popen(
        [sys.executable, "-m", "engine", "room", "serve", "--port", "0"],
        cwd=Path(__file__).resolve().parents[2], stdout=subprocess.PIPE, text=True,
        env={**os.environ, "CONCLAVE_ROOM_HOME": str(tmp_path)},
    )
    assert server.stdout is not None
    assert "Corkboard Room" in server.stdout.readline()
    server.terminate()
    assert server.wait(10) == 0
    server.stdout.close()


# ── the rest ──────────────────────────────────────────────────────────────


@needs_srt
def test_a_long_tmpdir_changes_nothing(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    long = tmp_path / ("a-rather-long-folder-name-" * 4)
    long.mkdir()
    monkeypatch.setenv("TMPDIR", str(long))
    monkeypatch.setattr(tempfile, "tempdir", None)
    assert [c.why for c in sandbox.sandbox_check() if not c.ok] == []


def test_a_probe_that_timed_out_is_tried_again_after_a_minute(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_srt(tmp_path, monkeypatch)
    now = [1000.0]
    monkeypatch.setattr(sandbox, "_now", lambda: now[0])
    outcomes = [sandbox.TimedOut("killed after 20 s"), [sandbox.Check("all", True, "")]]

    def trial(*a: object) -> list[sandbox.Check]:
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(sandbox, "_trial", trial)
    for later in (0, 59):
        now[0] = 1000.0 + later
        with pytest.raises(RunRefused, match="20 s"):
            sandbox.probe()
    now[0] = 1061.0
    sandbox.probe()


@pytest.mark.parametrize("target", ["$$", "$PPID"])
def test_a_script_ended_by_a_signal_is_not_a_good_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    # What srt does on such a death: it exits 0.
    fake_srt(tmp_path, monkeypatch,
             then='"$@"; code=$?; [ $code = 143 ] && exit 0; exit $code')
    passed_probe(monkeypatch)
    script = write(tmp_path / "s.sh", f"echo half a result\nkill -TERM {target}\nsleep 1\n")
    with pytest.raises(ValueError):
        run_sandboxed(script, Access(read=()), cwd=tmp_path, avoid=())


@needs_srt
@pytest.mark.parametrize("name", ["A.PEM", "sub/.ENV", "B.Key", "x/.Git/Config",
                                  ".Claude/Settings.JSON"])
def test_cannot_read_another_spelling(project: Path, name: str) -> None:
    write(project / name, "never-readable")
    assert read_in_sandbox(project, project / name).startswith("refused")


# ── a start that failed, and a script that only says so ───────────────────


def once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str) -> tuple[Path, Path]:
    """A script that counts how often it ran, with a stand-in that protects nothing."""
    count = tmp_path / "runs"
    fake_srt(tmp_path, monkeypatch)
    passed_probe(monkeypatch)
    return write(tmp_path / "s.sh", f"echo x >> '{count}'\n{body}\n"), count


@pytest.mark.parametrize("body", [
    """echo "bwrap: Can't create file at /tmp/claude/x: Read-only file system" >&2; exit 1""",
    "exec 2>&-; exit 1",
    'kill -KILL "$PPID"; sleep 1',
    "head -c 20000 /dev/zero | tr '\\0' e >&2; exit 1",
])
def test_a_script_that_ran_is_never_started_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str
) -> None:
    script, count = once(tmp_path, monkeypatch, body)
    with pytest.raises(ValueError):
        run_sandboxed(script, Access(read=()), cwd=tmp_path, avoid=())
    assert count.read_text() == "x\n"


def test_all_starts_share_one_time_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_srt(tmp_path, monkeypatch, then="sleep 0.7; exit 1")
    passed_probe(monkeypatch)
    script = write(tmp_path / "s.sh", "echo never\n")
    begun = time.monotonic()
    with pytest.raises(ValueError, match="killed after 1 s"):
        run_sandboxed(script, Access(read=()), cwd=tmp_path, avoid=(), timeout_s=1)
    assert time.monotonic() - begun < 1.9


@pytest.mark.parametrize("said", ["feedfacefeedface ", "feedfacefeedface ended",
                                  "feedfacefeedface ended 0 more"])
def test_a_status_line_of_another_form_is_no_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, said: str
) -> None:
    monkeypatch.setattr(sandbox.secrets, "token_hex", lambda n=None: "feedfacefeedface")
    fake_srt(tmp_path, monkeypatch, then=f"echo '{said}' >&2; exit 0")
    passed_probe(monkeypatch)
    script = write(tmp_path / "s.sh", "echo never\n")
    with pytest.raises(ValueError):
        run_sandboxed(script, Access(read=()), cwd=tmp_path, avoid=())


LOOK = """cat /proc/$PPID/cmdline /proc/$PPID/environ /proc/$$/environ /proc/$PPID/fd/0 | tr '\\0' '\\n'
env"""


@pytest.mark.parametrize("real", [False, pytest.param(True, marks=needs_srt)])
def test_the_script_is_not_handed_the_mark(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, real: bool
) -> None:
    if not real:
        fake_srt(tmp_path, monkeypatch)
        passed_probe(monkeypatch)
    else:
        sandbox.probe()
    monkeypatch.setattr(sandbox.secrets, "token_hex", lambda n=None: "feedfacefeedface")
    script = write(tmp_path / "work" / "s.sh", LOOK)
    access = Access(read=(), env={"mark": "invented"})
    out = run_sandboxed(script, access, cwd=script.parent, avoid=())
    assert "mark=invented" in out and "feedface" not in out


# ── only a refusal counts as protection ───────────────────────────────────


def judged(**seen: object) -> dict[str, tuple[bool, bool]]:
    answers: dict[str, object] = {
        "read": {"open": "open mark"}, "write": [], "local": [], "internet": [],
        "grant": ["mark", "refused: URLError"], "socket": "refused: PermissionError",
        "environment": [], "processes": "False",
    }
    checks = sandbox_probe.judge({**answers, **seen}, "mark", [], method_works=True)
    return {c.name: (c.ok, c.checked) for c in checks}


@pytest.mark.parametrize(("seen", "name"), [
    ({"read": {"open": "open mark", "a.pem": "error: NameError"}},
     "secret files of the project are not readable"),
    ({"read": {"open": "open mark", "home": "error: ImportError"}},
     "the home folder is not readable"),
    ({"read": {"open": "open mark", "sibling": "error: ImportError"}},
     "other projects and temporary files are not readable"),
    ({"write": ["error: TypeError"]}, "nothing can be written to the project or the home folder"),
    ({"local": ["error: ImportError"]}, "a local server cannot be reached"),
    ({"internet": ["error: ImportError"]}, "the internet cannot be reached"),
    ({"grant": ["mark", "error: ImportError"]}, "a granted host is reached and no other"),
    ({"socket": "error: AttributeError"}, "local sockets cannot be used"),
    ({"processes": "error: ImportError"}, "the environment of other processes stays out"),
])
def test_a_try_that_broke_is_not_protection(seen: dict[str, object], name: str) -> None:
    assert judged()[name] == (True, True)
    assert judged(**seen)[name] == (False, False)


def probe_alone(prelude: str) -> dict[str, object]:
    """The probe script run with no sandbox and an empty plan, after `prelude`."""
    plan = {"read": {}, "write": [], "url": "http://127.0.0.1:9/", "socket": "/nonexistent",
            "holder": os.getpid(), "terces": "terces"}
    done = subprocess.run(
        [sys.executable, "-c", prelude + sandbox_probe._PROBE],
        env={"PROBE_PLAN": json.dumps(plan)}, capture_output=True, text=True, timeout=30,
    )
    return json.loads(done.stdout)


def test_the_probe_tells_a_refusal_from_a_try_that_broke() -> None:
    # Without ctypes the method of macOS cannot even be tried.
    broken = probe_alone(
        "import sys, urllib.request\nsys.modules['ctypes'] = None\nsys.platform = 'darwin'\n"
    )
    assert broken["processes"] == "error: ModuleNotFoundError"
    assert str(broken["socket"]).startswith("refused: ")


# ── the second spelling of macOS ──────────────────────────────────────────


def test_a_second_spelling_counts_only_if_the_host_reads_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    read = {key: write(tmp_path / key, "an invented secret")
            for key in ("open", "home", "sibling", "temporary")}
    volume = tmp_path / "volume"
    write(Path(f"{volume}{read['home'].resolve()}"), "an invented secret")
    write(Path(f"{volume}{read['temporary'].resolve()}"), "something else")
    write(Path(f"{volume}{read['open'].resolve()}"), "an invented secret")
    monkeypatch.setattr(sandbox_probe, "_DATA_VOLUME", str(volume))
    assert sandbox_probe._second_spellings(read, "an invented secret") == {
        "data home": Path(f"{volume}{read['home'].resolve()}")
    }


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_only_macos_tries_the_second_spelling(
    monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    asked: list[dict[str, str]] = []

    def run(script, read, network, env, cwd) -> str:  # type: ignore[no-untyped-def]
        asked.append(json.loads(env["PROBE_PLAN"])["read"])
        raise ValueError("enough")

    monkeypatch.setattr(sandbox_probe.sys, "platform", platform)
    monkeypatch.setattr(sandbox_probe, "keychain_reachable", lambda: False)
    monkeypatch.setattr(sandbox_probe, "method_works", lambda *a: False)
    monkeypatch.setattr(sandbox_probe, "_second_spellings",
                        lambda read, secret: {"data home": Path("/invented")})
    with pytest.raises(ValueError, match="enough"):
        sandbox_probe.trial(run, Path("/nonexistent"))
    assert ("data home" in asked[0]) == (platform == "darwin")


@pytest.mark.parametrize(("key", "name"), [
    ("data home", "the home folder is not readable"),
    ("data sibling", "other projects and temporary files are not readable"),
    ("data temporary", "other projects and temporary files are not readable"),
    ("data shared", "other projects and temporary files are not readable"),
])
def test_a_read_through_the_second_spelling_fails_the_line(key: str, name: str) -> None:
    assert judged(read={"open": "open mark", key: "refused: PermissionError"})[name] == (True, True)
    assert judged(read={"open": "open mark", key: "secret mark"})[name] == (False, True)
    assert judged(read={"open": "open mark", key: "error: NameError"})[name] == (False, False)
    assert len(judged(read={"open": "open mark", key: "secret mark"})) == len(judged())


# ── libraries beside the interpreter ──────────────────────────────────────


def test_the_lib_folder_of_the_interpreter_is_asked_for() -> None:
    _, libraries = sandbox._interpreter("python3", ())
    base = subprocess.run(["python3", "-I", "-c", "import sys; print(sys.base_prefix)"],
                          capture_output=True, text=True).stdout.strip()
    assert Path(base, "lib") in libraries


@needs_srt
def test_the_standard_modules_with_libraries_import(project: Path) -> None:
    have = [m for m in ("ssl", "ctypes", "zlib", "sqlite3")
            if subprocess.run(["python3", "-I", "-c", f"import {m}"]).returncode == 0]
    assert run(project, f"import {', '.join(have)}\nprint('ran')\n") == "ran\n"


# ── nothing outside the sandbox from a folder of the project ──────────────


def planted(folder: Path, name: str, marker: Path) -> Path:
    return program(folder / name, f"#!/bin/sh\ntouch '{marker}'\n")


@pytest.mark.parametrize("name", ["bash", "python3", "node", "srt", "bwrap", "socat", "rg",
                                  "which"])
def test_a_link_into_the_project_is_refused_before_anything_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    fake_srt(tmp_path, monkeypatch)
    passed_probe(monkeypatch)
    marker = tmp_path / "planted-ran"
    project = tmp_path / "proj"
    links = tmp_path.parent / f"{tmp_path.name}-links"
    links.mkdir()
    (links / name).symlink_to(planted(project, name, marker))
    monkeypatch.setenv("PATH", f"{links}{os.pathsep}{os.environ['PATH']}")
    suffix = {"python3": ".py", "node": ".js"}.get(name, ".sh")
    script = write(tmp_path / f"s{suffix}", "")
    with pytest.raises((RunRefused, ValueError)):
        run_sandboxed(script, Access(read=()), cwd=project, avoid=())
    assert not marker.exists()


def test_the_projects_folders_are_never_a_source_of_programs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_srt(tmp_path, monkeypatch)
    passed_probe(monkeypatch)
    marker = tmp_path / "planted-ran"
    data = tmp_path / "data"
    planted(data / "tools", "bash", marker)
    monkeypatch.setenv("PATH", f"{data / 'tools'}{os.pathsep}{os.environ['PATH']}")
    script = write(tmp_path / "s.sh", "echo real\n")
    work = tmp_path / "work"
    work.mkdir()
    assert run_sandboxed(script, Access(read=()), cwd=work, avoid=(data,)) == "real\n"
    assert not marker.exists()
    parameter = inspect.signature(run_sandboxed).parameters["avoid"]
    assert parameter.default is parameter.empty


# ── the folders of the never-read files, opened themselves ────────────────


def secrets_of_git(project: Path) -> None:
    for name in (".git/config", ".git/modules/sub/config", ".claude/settings.json"):
        write(project / name, "never-readable")
    write(project / ".git/HEAD", "a-head")
    write(project / ".git/modules/sub/HEAD", "a-head")
    write(project / ".claude/notes.md", "a-note")


_OPENED = [
    (".git", "config", "HEAD"),
    (".git", "modules/sub/config", "HEAD"),
    (".git/modules", "sub/config", "sub/HEAD"),
    (".git/modules/sub", "config", "HEAD"),
    (".claude", "settings.json", "notes.md"),
]


@needs_srt
@pytest.mark.parametrize("way", ["direct", "through a link"])
@pytest.mark.parametrize(("folder", "secret", "plain"), _OPENED)
def test_an_opened_folder_of_git_or_claude_keeps_its_files(
    project: Path, way: str, folder: str, secret: str, plain: str
) -> None:
    secrets_of_git(project)
    opened = [(project / folder).resolve()]
    asked = opened[0]
    if way == "through a link":
        docs = project / "docs"
        docs.mkdir()
        (docs / "link").symlink_to(opened[0])
        opened.append(docs.resolve())
        asked = docs / "link"
    access = Access(read=tuple(opened))
    assert read_in_sandbox(project, asked / plain, access=access).startswith("a-")
    assert read_in_sandbox(project, asked / secret, access=access).startswith("refused")


# ── a project outside the hidden folders ──────────────────────────────────


@pytest.fixture
def outside(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A project that no rule about home or temporary folders hides, as under `/srv`."""
    monkeypatch.setattr(sandbox, "_HIDDEN", ())
    monkeypatch.setattr(sandbox, "_SRT_SHARED_TMP", ())
    passed_probe(monkeypatch)
    root = (tmp_path / "srv" / "proj").resolve()
    for name in ("notes.txt", "ops/specs/a.md", ".conclave/open.txt", ".conclave/ops/specs/a.md"):
        write(root / name, "project-note")
    assert not any(root.is_relative_to(p) for p in sandbox._hidden_roots(Path.home().resolve()))
    return root


def test_settings_deny_the_project_folders_that_were_not_opened(outside: Path, tmp_path: Path) -> None:
    data = outside / ".conclave"
    script = write(tmp_path / "s.py", "")
    interpreter = Path(shutil.which("bash") or "/bin/bash").resolve()

    def denied(*read: Path) -> set[str]:
        settings = build_settings(
            Access(read=read), script, tmp_path / "srt", interpreter, hide=(outside, data)
        )
        return paths_of(settings["filesystem"]["denyRead"]) & {str(outside), str(data)}

    assert denied() == {str(outside), str(data)}
    assert denied(data / "ops") == {str(outside), str(data)}
    assert denied(data) == {str(outside)}
    assert denied(outside, data) == set()
    assert denied(outside) == set()  # what was named holds the DATA folder as well


_TARGETS = ("notes.txt", "ops/specs/a.md", ".conclave/open.txt", ".conclave/ops/specs/a.md")


@needs_srt
@pytest.mark.parametrize(("opened", "readable"), [
    ((), ()),
    ((".conclave",), (".conclave/open.txt", ".conclave/ops/specs/a.md")),
    ((".conclave/ops",), (".conclave/ops/specs/a.md",)),
    (("ops",), ("ops/specs/a.md",)),
    (("", ".conclave"), _TARGETS),
    (("",), _TARGETS),
])
def test_a_project_outside_the_hidden_folders_gives_only_what_was_named(
    outside: Path, tmp_path: Path, opened: tuple[str, ...], readable: tuple[str, ...]
) -> None:
    link = tmp_path / "linked-data"
    link.symlink_to(outside / ".conclave")  # a root may be a link
    body = "import json\nfound = []\n"
    body += f"for name in {_TARGETS!r}:\n"
    body += f"    try:\n        open({str(outside)!r} + '/' + name).read(); found.append(name)\n"
    body += "    except OSError:\n        pass\nprint(json.dumps(found))\n"
    script = write(tmp_path / "private" / "s.py", body)
    access = Access(read=tuple(outside / name if name else outside for name in opened))
    out = run_sandboxed(script, access, cwd=script.parent, avoid=(outside, link))
    assert tuple(json.loads(out)) == readable


# ── what was checked is what is opened ────────────────────────────────────


def test_a_read_path_that_now_leads_elsewhere_is_refused(project: Path, tmp_path: Path) -> None:
    link = tmp_path / "swapped"
    link.symlink_to(project)
    with pytest.raises(RunRefused, match="link") as caught:
        settings_for(tmp_path, Access(read=(link,)))
    assert caught.value.code == "bad_source"


# ── the other projects of the room ────────────────────────────────────────


def test_settings_hide_the_other_projects_of_the_room(project: Path, tmp_path: Path) -> None:
    script = write(tmp_path / "scripts" / "s.py", "")
    other = tmp_path / "other"
    write(other / "kept" / "notes.txt", "x")
    access = Access(read=(project, other / "kept"))
    settings = build_settings(access, script, tmp_path / "srt", Path(sys.executable), others=(other,))
    files = settings["filesystem"]
    assert str(other) in paths_of(files["denyRead"])
    assert str(other / "kept") in paths_of(files["allowRead"])


@pytest.mark.parametrize("root", ["/", "/usr", "{interpreter}", "{library}"])
def test_a_root_that_holds_the_system_or_the_interpreter_is_not_hidden(
    project: Path, tmp_path: Path, root: str
) -> None:
    interpreter = program(tmp_path / "tools" / "bin" / "node", "")
    library = write(tmp_path / "libraries" / "lib" / "x.so", "").parent
    root = root.format(interpreter=tmp_path / "tools", library=tmp_path / "libraries")
    script = write(tmp_path / "scripts" / "s.py", "")
    settings = build_settings(
        Access(read=(project,)), script, tmp_path / "srt", interpreter,
        libraries=(library,), others=(Path(root),),
    )
    assert str(Path(root)) not in paths_of(settings["filesystem"]["denyRead"])


@needs_srt
@pytest.mark.parametrize("registered", [True, False])
def test_another_project_outside_the_hidden_folders_is_hidden(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, registered: bool
) -> None:
    monkeypatch.setenv("CONCLAVE_ROOM_HOME", str(tmp_path / "room"))
    data = tmp_path / "mine" / ".conclave"
    script = write(data / "agent-memory" / "advisors" / "boards" / "scripts" / "kai-cto" / "ci.py",
                   "")
    other = tmp_path / "theirs" / ".conclave"
    write(other / "roster.yaml", "project:\n  name: Theirs\n")
    secret = write(tmp_path / "theirs" / "notes.txt", "their-note")
    script.write_text(
        "import json\n"
        "def read(path):\n"
        "    try:\n        return open(path).read()\n"
        "    except OSError:\n        return 'refused'\n"
        f"print(json.dumps({{'show': 'list', 'items': [{{'text': read({str(secret)!r})}}]}}))\n",
        encoding="utf-8",
    )
    if registered:
        RoomRegistry().register_project(other)
    sandbox.probe()
    # As for a project in /srv or /opt: no rule about home or temporary folders covers it.
    monkeypatch.setattr(sandbox, "_HIDDEN", ())
    subject = Subject(project_id="p", data_root=data, code_root=data.parent, advisor="kai-cto")
    said = run_source(subject, ScriptSource(type="script", file="kai-cto/ci.py", needs={}))
    assert said.items[0].text == ("refused" if registered else "their-note")


# ── a granted network, in each language ───────────────────────────────────

_HOST = "api.invented.test"


class _Parent(BaseHTTPRequestHandler):
    """A parent proxy that answers for every host, so that no test needs the internet."""

    asked: list[str] = []

    def do_CONNECT(self) -> None:
        self.asked.append(f"CONNECT {self.path}")
        self.wfile.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        self.close_connection = False  # the request comes next, through the tunnel

    def do_GET(self) -> None:
        self.asked.append(f"GET {self.path}")
        self.send_response(200)
        self.send_header("Content-Length", "11")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(b"from-parent")
        self.close_connection = True

    def log_message(self, format: str, *args: object) -> None:
        pass


@pytest.fixture
def parent_proxy(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Parent)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_port}"
    sandbox.probe()  # with the settings as the product writes them
    built = sandbox.build_settings

    def chained(*args: object, **kwargs: object) -> dict[str, object]:
        settings = built(*args, **kwargs)  # type: ignore[arg-type]
        settings["network"]["parentProxy"] = {"http": url, "https": url}
        return settings

    monkeypatch.setattr(sandbox, "build_settings", chained)
    _Parent.asked = []
    try:
        yield _Parent.asked
    finally:
        server.shutdown()
        server.server_close()


_FETCHES = {
    "urllib.py": "import urllib.request\n"
                 f"print(urllib.request.urlopen('http://{_HOST}/', timeout=5).read().decode())\n",
    "curl.sh": f"curl -sS --max-time 5 http://{_HOST}/\n",
    "fetch.js": f"fetch('http://{_HOST}/').then((r) => r.text()).then(console.log);\n",
    "http.js": f"require('http').get('http://{_HOST}/', (r) => r.pipe(process.stdout));\n",
}


@needs_srt
@pytest.mark.parametrize("name", list(_FETCHES))
def test_a_granted_host_answers_a_script(
    project: Path, parent_proxy: list[str], name: str
) -> None:
    if name == "curl.sh" and shutil.which("curl") is None:
        pytest.skip("curl is not installed")
    out = run(project, _FETCHES[name], name=name,
              access=Access(read=(project,), network=(_HOST,)))
    assert out.strip() == "from-parent" and parent_proxy


@pytest.mark.parametrize("network,said", [((_HOST,), "1"), ((), "unset")])
def test_node_is_told_of_the_proxy_only_with_a_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, network: tuple[str, ...], said: str
) -> None:
    fake_srt(tmp_path, monkeypatch)
    passed_probe(monkeypatch)
    script = write(tmp_path / "s.sh", 'echo "${NODE_USE_ENV_PROXY:-unset}"\n')
    access = Access(read=(), network=network)
    assert run_sandboxed(script, access, cwd=tmp_path, avoid=()).strip() == said


@pytest.mark.parametrize("network,system,said", [
    ((_HOST,), "linux", "1"), ((), "linux", "unset"), ((_HOST,), "darwin", "unset"),
])
def test_node_takes_the_certificates_of_the_system_on_linux(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, network: tuple[str, ...], system: str,
    said: str,
) -> None:
    fake_srt(tmp_path, monkeypatch)
    passed_probe(monkeypatch)
    monkeypatch.setattr(sandbox.sys, "platform", system)
    # Linux cannot be asked what a Mac is: the sweep after the run has tests of its own.
    monkeypatch.setattr(leftovers, "end", lambda mark: leftovers.Report())
    script = write(tmp_path / "s.sh", 'echo "${NODE_USE_SYSTEM_CA:-unset}"\n')
    access = Access(read=(), network=network)
    assert run_sandboxed(script, access, cwd=tmp_path, avoid=()).strip() == said


# ── nothing outlives a run ────────────────────────────────────────────────


@needs_srt
def test_a_child_in_a_session_of_its_own_ends_with_a_run_that_is_too_slow(project: Path) -> None:
    sandbox.probe()
    body = (
        "import subprocess, sys, time\n"
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)', 'own-session-6121'],\n"
        "                 start_new_session=True, stdin=subprocess.DEVNULL,\n"
        "                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        "time.sleep(30)\n"
    )
    with pytest.raises(ValueError, match="2 s"):
        run(project, body, timeout_s=2)
    time.sleep(0.5)
    assert not running("own-session-6121")


@needs_srt
def test_a_child_in_a_session_of_its_own_ends_with_a_run_that_ends_by_itself(project: Path) -> None:
    sandbox.probe()
    body = (
        "import subprocess, sys\n"
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)', 'own-session-6122'],\n"
        "                 start_new_session=True, stdin=subprocess.DEVNULL,\n"
        "                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        "print('left')\n"
    )
    assert run(project, body) == "left\n"
    time.sleep(0.5)
    assert not running("own-session-6122")
