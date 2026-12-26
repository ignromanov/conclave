"""The sandbox agent scripts run in (Spec 126, 5.3).

Tests marked `needs_srt` start the real tool and skip where it is not installed; CI installs it
and fails on a skip. The rest use a stand-in for `srt` and run everywhere.
"""
from __future__ import annotations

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

from engine.live import sandbox
from engine.live.runner import RunRefused
from engine.live.sandbox import SRT_VERSION, Access, build_settings, run_sandboxed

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
    return [line for line in ps.stdout.splitlines() if marker in line]


# ── without the tool ──────────────────────────────────────────────────────


def fake_srt(folder: Path, monkeypatch: pytest.MonkeyPatch, version: str = SRT_VERSION) -> None:
    """A stand-in that reports a version and runs its command with no protection at all."""
    exe = write(
        folder / "bin" / "srt",
        f'#!/bin/bash\n[ "$1" = --version ] && {{ echo {version}; exit 0; }}\n'
        'while [ "$1" != -- ]; do shift; done; shift; exec "$@"\n',
    )
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{exe.parent}{os.pathsep}{os.environ['PATH']}")


def refusal(script: Path, cwd: Path) -> str:
    with pytest.raises(RunRefused) as caught:
        run_sandboxed(script, Access(read=(cwd,)), cwd=cwd)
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
    home_before = set(Path.home().iterdir())
    with pytest.raises(RunRefused) as caught:
        sandbox.probe()
    assert caught.value.code == "sandbox_broken"
    assert refusal(script, tmp_path) == "sandbox_broken"
    assert not marker.exists()
    assert set(Path.home().iterdir()) <= home_before  # the check cleans up after itself


def test_the_probe_runs_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_srt(tmp_path, monkeypatch)
    trials = []

    def trial(srt: Path) -> list[sandbox.Check]:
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

    def trial(srt: Path) -> list[sandbox.Check]:
        raise error

    monkeypatch.setattr(sandbox, "_trial", trial)
    with pytest.raises(RunRefused) as caught:
        sandbox.probe()
    assert caught.value.code == "sandbox_broken"


def test_a_tool_replaced_after_the_probe_means_no_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_srt(tmp_path, monkeypatch)
    monkeypatch.setattr(sandbox, "_trial", lambda srt: [sandbox.Check("all", True, "")])
    sandbox.probe()
    with (tmp_path / "bin" / "srt").open("a") as handle:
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
        assert f"{project.resolve()}/{name}" in denied
    assert str(project.resolve()) in paths_of(files["allowRead"])
    assert files["allowWrite"] == []
    assert settings["network"] == {"allowedDomains": ["api.example.com"], "deniedDomains": []}
    assert set(settings) == {"network", "filesystem"}  # no weaker-isolation switch


@pytest.mark.parametrize("asked", ["/", "~", "~/..", "/tmp", "~/.ssh/keys", "~/.claude",
                                   "p/.env.local", "p/a.pem", "p/.git/config", "p/x[1]"])
def test_a_read_that_would_undo_the_rules_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, asked: str
) -> None:
    home = tmp_path / "people" / "me"
    monkeypatch.setenv("HOME", str(home))
    for name in (".ssh/keys", ".claude/x"):
        write(home / name, "k")
    for name in ("p/.env.local", "p/a.pem", "p/.git/config", "p/x[1]/f"):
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


# ── with the tool ─────────────────────────────────────────────────────────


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


def sandbox_check_command() -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "engine", "room", "sandbox-check"],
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
    done = sandbox_check_command()
    assert done.returncode == 1
    for line in ("secret files of the project are not readable: it read .env.local",
                 "the home folder is not readable",
                 "nothing can be written to the project or the home folder",
                 "a local server cannot be reached",
                 "the environment of other processes stays out"):
        assert f"FAILED  {line}" in done.stdout
    assert "Traceback" not in done.stderr


@needs_srt
def test_sandbox_check_passes_here() -> None:
    done = sandbox_check_command()
    assert done.returncode == 0, done.stdout + done.stderr
    assert "FAILED" not in done.stdout
    assert done.stdout.count("ok      ") >= 10
