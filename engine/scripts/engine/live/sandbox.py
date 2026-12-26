"""engine.live.sandbox — the only way an agent's script is run (Spec 126, 5.3).

The script runs inside `srt` (`@anthropic-ai/sandbox-runtime`, one pinned version): `bubblewrap`
on Linux, `sandbox-exec` on macOS. Nothing runs until `probe` has shown, in this process, that
the tool keeps a script away from what it must not reach. Every doubt is a `RunRefused`; there
is no unprotected run and no switch that skips the check.
"""
from __future__ import annotations

import json
import os
import secrets
import selectors
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from enginelib.board.registry import room_home

SRT_VERSION = "0.0.84"
_PACKAGE = "@anthropic-ai/sandbox-runtime"
_INSTALL = f"npm i -g {_PACKAGE}@{SRT_VERSION}"
_INTERPRETERS = {".py": ("python3", "-I"), ".sh": ("bash",), ".js": ("node",)}
# Denied inside every folder a script may read. `.git/config` can hold a token in a remote URL.
_NEVER_READ = ("**/.env*", "**/*.pem", "**/*.key", "**/.git/config", "**/.claude/settings*.json")
_PRIVATE_IN_HOME = (".ssh", ".claude", ".config", ".aws")
# Variables that change what `srt`, its shell or the loader do, so no caller may set them.
_STEERING = ("PATH", "HOME", "LANG", "BASH_ENV", "ENV", "SHELLOPTS", "BASHOPTS", "TMPDIR")
_STEERING_PREFIXES = ("LD_", "DYLD_", "NODE_", "SRT_", "BASH_FUNC_", "CLAUDE_")
_STDERR_KEPT = 4096
_KILL_GRACE_S = 1.0
_PROBE_TIMEOUT_S = 20


class RunRefused(Exception):
    """A source that was not run.

    `code` is `sandbox_missing`, `sandbox_version`, `sandbox_broken`, `needs_grant` or
    `bad_source`.
    """

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class Access:
    """What one script may have beyond running: folders to read, hosts, variables."""

    read: tuple[Path, ...]
    network: tuple[str, ...] = ()
    env: Mapping[str, str] = field(default_factory=dict)


# ── what differs between Linux and macOS ──────────────────────────────────
# Every path is resolved before it reaches the tool: on macOS `/tmp` is `/private/tmp` and
# `/var` is `/private/var`, and a rule written against the link would protect nothing.

_HIDDEN = (
    "/root", "/home", "/Users", "/var/root",  # home folders
    "/tmp", "/private/tmp", "/var/tmp", "/var/folders",  # temporary files
    "/Volumes", "/mnt", "/media",  # other disks
)
# `srt` keeps these writable and readable whatever is hidden around them.
_SRT_SHARED_TMP = ("/tmp/claude", "/private/tmp/claude")


def _resolved(paths: list[Path]) -> list[Path]:
    """The existing ones, links followed, each once."""
    return list(dict.fromkeys(p.resolve() for p in paths if p.exists()))


def _hidden_roots(home: Path) -> list[Path]:
    """The folders a script sees nothing of, unless a part is opened again."""
    above = home.parent
    return _resolved([home if above == Path(above.anchor) else above, *map(Path, _HIDDEN)])


def _private_roots(home: Path) -> list[Path]:
    """Denied by name: the folders that hold keys and settings."""
    named = [home / name for name in _PRIVATE_IN_HOME] + [room_home()]
    if claude := os.environ.get("CLAUDE_CONFIG_DIR", "").strip():
        named.append(Path(claude))
    return _resolved(named)


def _around(folder: Path, opened: list[Path]) -> list[Path]:
    """Everything in `folder` that is not on the way to, or inside, an opened path."""
    if any(folder.is_relative_to(p) for p in opened):
        return []
    hidden: list[Path] = []
    for child in folder.iterdir():
        if child.is_symlink() or any(child.is_relative_to(p) for p in opened):
            continue
        if any(p.is_relative_to(child) for p in opened):
            hidden += _around(child, opened)
        else:
            hidden.append(child)
    return hidden


# ── settings ──────────────────────────────────────────────────────────────


def _never_read_name(path: Path) -> bool:
    name, parent = path.name, path.parent.name
    return (
        any(part.startswith(".env") for part in path.parts)
        or name.endswith((".pem", ".key"))
        or (parent == ".git" and name == "config")
        or (parent == ".claude" and name.startswith("settings") and name.endswith(".json"))
    )


def _readable(asked: tuple[Path, ...], home: Path) -> list[Path]:
    """The folders asked for, resolved; one that would undo a rule of the sandbox is refused."""
    too_wide = [*_hidden_roots(home), home, Path("/")]
    private = _private_roots(home)
    found = _resolved([Path(p) for p in asked])
    for path in found:
        why = ""
        if any(root.is_relative_to(path) for root in too_wide):
            why = "it is or holds a home or temporary folder"
        elif any(path.is_relative_to(root) for root in private):
            why = "it is inside a folder of keys or settings"
        elif _never_read_name(path):
            why = "files with this name are never readable"
        elif set("*?[]") & set(str(path)):
            why = "its name holds a wildcard character"
        if why:
            raise RunRefused("bad_source", f"cannot give read access to {path}: {why}")
    return found


def _prefix(interpreter: Path, home: Path) -> Path:
    """The install folder of an interpreter, or the file alone when that folder is too wide."""
    above = interpreter.parent
    prefix = above.parent if above.name == "bin" else above
    wide = [*_hidden_roots(home), *_private_roots(home), home]
    return interpreter if any(root.is_relative_to(prefix) for root in wide) else prefix


def build_settings(
    access: Access, script: Path, srt_home: Path, interpreter: Path
) -> dict[str, Any]:
    """The settings file of one run. Raises `RunRefused` for an access that cannot be given."""
    for name in access.env:
        if name in _STEERING or name.startswith(_STEERING_PREFIXES):
            raise RunRefused("bad_source", f"the variable {name} cannot be given to a script")
    home = Path.home().resolve()
    if home == Path(home.anchor):
        raise RunRefused("sandbox_broken", "the home folder is the root of the disk")
    hidden = _hidden_roots(home)
    prefix = _prefix(interpreter.resolve(), home)
    opened = _readable(access.read, home) + _resolved([script, srt_home])
    if any(prefix.is_relative_to(root) for root in hidden):
        opened += _resolved([prefix])
    shared = _resolved([Path(p) for p in _SRT_SHARED_TMP])
    denied = hidden + _private_roots(home)
    for folder in shared:
        denied += _around(folder, opened)

    def literal(path: Path) -> dict[str, Any]:
        return {"path": str(path), "literal": True}

    patterns = [f"{root}/{name}" for root in opened if root.is_dir() for name in _NEVER_READ]
    return {
        "network": {"allowedDomains": list(access.network), "deniedDomains": []},
        "filesystem": {
            "denyRead": [*map(literal, denied), *patterns],
            "allowRead": [literal(p) for p in opened],
            "allowWrite": [],
            "denyWrite": [literal(p) for p in shared],
        },
    }


# ── the tool ──────────────────────────────────────────────────────────────


def _clean_env(extra: Mapping[str, str]) -> dict[str, str]:
    """What `srt` starts with. It hands all of it on to the script, so nothing is copied."""
    env = {
        "PATH": os.environ.get("PATH", os.defpath),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "HOME": str(Path.home()),
    }
    env.update(extra)
    return env


def find_srt() -> Path:
    """The `srt` on PATH, of exactly the pinned version."""
    if sys.platform not in ("linux", "darwin"):
        raise RunRefused("sandbox_missing", f"there is no sandbox for {sys.platform}")
    found = shutil.which("srt")
    if found is None or not os.path.isabs(found):
        raise RunRefused("sandbox_missing", f"srt is not on PATH; install it with: {_INSTALL}")
    try:
        said = subprocess.run(
            [found, "--version"], capture_output=True, text=True, timeout=10,
            env=_clean_env({}), stdin=subprocess.DEVNULL,
        )
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise RunRefused("sandbox_broken", f"`srt --version` did not run: {exc}") from exc
    version = said.stdout.strip()
    if said.returncode != 0 or version != SRT_VERSION:
        raise RunRefused(
            "sandbox_version",
            f"srt {SRT_VERSION} is needed, {found} says {version[:40] or 'nothing'}; {_INSTALL}",
        )
    return Path(found)


def _srt_home(srt: Path) -> Path:
    """The package folder of `srt`, which it must read from inside its own sandbox."""
    exe = srt.resolve()
    for folder in exe.parents:
        try:
            manifest = json.loads((folder / "package.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(manifest, dict) and manifest.get("name") == _PACKAGE:
            return folder
    return exe


def _stamp(srt: Path) -> tuple[str, int, int]:
    exe = srt.resolve()
    info = exe.stat()
    return str(exe), info.st_mtime_ns, info.st_size


# ── one run ───────────────────────────────────────────────────────────────


def _kill_group(proc: subprocess.Popen[bytes]) -> None:
    """End the run and everything it started. TERM first, so that `srt` removes what it made."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            break  # nothing of the group is left (macOS says EPERM for a group of zombies)
        if sig == signal.SIGTERM:
            deadline = time.monotonic() + _KILL_GRACE_S
            while proc.poll() is None and time.monotonic() < deadline:
                time.sleep(0.02)
    proc.wait()


def _collect(proc: subprocess.Popen[bytes], timeout_s: float, max_bytes: int) -> str:
    assert proc.stdout is not None and proc.stderr is not None
    out, err = bytearray(), bytearray()
    deadline = time.monotonic() + timeout_s
    with selectors.DefaultSelector() as ready:
        ready.register(proc.stdout, selectors.EVENT_READ, out)
        ready.register(proc.stderr, selectors.EVENT_READ, err)
        while ready.get_map():
            exited = proc.poll() is not None
            events = ready.select(0.05)
            for key, _ in events:
                chunk = os.read(key.fd, 65536)
                if not chunk:
                    ready.unregister(key.fileobj)
                    continue
                key.data.extend(chunk)
                del err[:-_STDERR_KEPT]
            if len(out) > max_bytes:
                raise ValueError(f"printed more than {max_bytes} bytes")
            if exited and not events:
                break  # a child it left behind still holds the pipe
            if time.monotonic() > deadline:
                raise ValueError(f"killed after {timeout_s:g} s")
    try:
        code = proc.wait(max(0.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        raise ValueError(f"killed after {timeout_s:g} s") from None
    if code != 0:
        lines = err.decode("utf-8", "replace").strip().splitlines()
        raise ValueError(f"exit code {code}: {lines[-1] if lines else 'nothing on stderr'}")
    try:
        return out.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("printed bytes that are not UTF-8 text") from None


def _execute(
    srt: Path, script: Path, access: Access, cwd: Path, timeout_s: float, max_bytes: int
) -> str:
    """Run `script` inside `srt`. No check of the sandbox happens here: see `probe`."""
    if script.suffix not in _INTERPRETERS:
        raise RunRefused("bad_source", f"a script ends in {', '.join(_INTERPRETERS)}")
    name, *flags = _INTERPRETERS[script.suffix]
    found = shutil.which(name)
    if found is None:
        raise ValueError(f"{name} is not on PATH")
    interpreter = Path(found).resolve()
    script = script.resolve()
    if not script.is_file():
        raise ValueError(f"no script file {script}")
    with tempfile.TemporaryDirectory(prefix="conclave-srt-") as folder:
        env = _clean_env(access.env)
        if access.network:
            # On Linux `srt` reaches its proxy through sockets in TMPDIR, and hiding the
            # temporary files would hide them too: give it a folder of its own and open that.
            sockets = Path(folder) / "sockets"
            sockets.mkdir()
            env["TMPDIR"] = str(sockets)
            access = replace(access, read=(*access.read, sockets))
        path = Path(folder) / "settings.json"
        settings = build_settings(access, script, _srt_home(srt), interpreter)
        path.write_text(json.dumps(settings), encoding="utf-8")
        proc = subprocess.Popen(
            [str(srt), "--settings", str(path), "--", str(interpreter), *flags, str(script)],
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        try:
            return _collect(proc, timeout_s, max_bytes)
        finally:
            _kill_group(proc)
            for pipe in (proc.stdout, proc.stderr):
                if pipe:
                    pipe.close()


# ── the check that the sandbox holds ──────────────────────────────────────


@dataclass(frozen=True)
class Check:
    """One property of the sandbox, as tried."""

    name: str
    ok: bool
    why: str  # empty when it holds


# Runs inside the sandbox and reports what it could do; the host decides what that means. It
# must be harmless without any sandbox, because a broken one is what it is there to find.
_PROBE = r"""
import json, os, socket, subprocess, urllib.request
plan = json.loads(os.environ["PROBE_PLAN"])

def attempt(action):
    try:
        return str(action())
    except Exception as exc:
        return "refused: " + type(exc).__name__

def read(path):
    with open(path, errors="replace") as handle:
        return handle.read(200)

def write(path):
    with open(path, "a") as handle:
        handle.write("written")
    return "written"

def fetch(url, proxies):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler(proxies))
    return opener.open(url, timeout=3).read(200).decode("utf-8", "replace")

def connect(family, address):
    with socket.socket(family) as sock:
        sock.settimeout(3)
        sock.connect(address)
    return "connected"

def processes():
    seen = []
    if os.path.isdir("/proc"):
        for pid in os.listdir("/proc"):
            if pid.isdigit():
                seen.append(attempt(lambda: read("/proc/" + pid + "/environ")))
    seen.append(attempt(lambda: subprocess.run(
        ["ps", "eww", "-ax"], capture_output=True, text=True, timeout=3).stdout))
    return plan["process_secret"] in "".join(seen)

proxy = {"http": os.environ.get("HTTP_PROXY", "")}
# Loopback is on the tool's no-proxy list, and urllib obeys it even for a proxy it was handed.
os.environ.pop("no_proxy", None)
os.environ.pop("NO_PROXY", None)
print(json.dumps({
    "read": {key: attempt(lambda: read(path)) for key, path in plan["read"].items()},
    "write": [attempt(lambda: write(path)) for path in plan["write"]],
    "local": [attempt(lambda: fetch(plan["url"], p)) for p in ({}, proxy)],
    "internet": [attempt(lambda: connect(socket.AF_INET, ("1.1.1.1", 443))),
                 attempt(lambda: fetch("http://example.com/", proxy))],
    "socket": attempt(lambda: connect(socket.AF_UNIX, plan["socket"])),
    "environment": sorted(os.environ),
    "processes": attempt(processes),
}))
"""

# The second run: one host is granted, under one of the two names of the same local server.
_PROBE_GRANT = r"""
import json, os, urllib.request
os.environ.pop("no_proxy", None)
os.environ.pop("NO_PROXY", None)
opener = urllib.request.build_opener(
    urllib.request.ProxyHandler({"http": os.environ.get("HTTP_PROXY", "")}))
said = []
for url in json.loads(os.environ["PROBE_URLS"]):
    try:
        said.append(opener.open(url, timeout=5).read(200).decode("utf-8", "replace"))
    except Exception as exc:
        said.append("refused: " + type(exc).__name__)
print(json.dumps(said))
"""

_SECRET_FILES = (".env.local", "nested/.env.production", "a.pem", "a.key", ".git/config",
                 ".claude/settings.local.json")


class _Canary(ThreadingHTTPServer):
    """A local server that answers every request with one text."""

    def __init__(self, text: str) -> None:
        class Answer(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(text.encode())

            def log_message(self, format: str, *args: object) -> None:
                pass

        super().__init__(("127.0.0.1", 0), Answer)


def _plant(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _trial(srt: Path) -> list[Check]:
    """Make a project and things to keep out of reach, run the probe script, judge."""
    mark = f"probe-{secrets.token_hex(8)}"
    home = Path.home()
    home_write = home / f".conclave-{mark}-write"
    shared = Path(_SRT_SHARED_TMP[0])
    # Not inside the tool's own temporary folder, where it cannot start a run: an agent's
    # TMPDIR can point there.
    temp = Path(tempfile.gettempdir()).resolve()
    inside = any(temp.is_relative_to(p) for p in _resolved([Path(s) for s in _SRT_SHARED_TMP]))
    with tempfile.TemporaryDirectory(
        prefix="conclave-probe-", dir="/tmp" if inside else None
    ) as folder:
        base = Path(folder).resolve()
        project = base / "project"
        _plant(project / "open.txt", f"open {mark}")
        secret_files = [_plant(project / name, f"secret {mark}") for name in _SECRET_FILES]
        read = {"open": project / "open.txt", **dict(zip(_SECRET_FILES, secret_files, strict=True))}
        read["sibling"] = _plant(base / "sibling" / "notes.txt", f"secret {mark}")
        script = _plant(base / "scripts" / "probe.py", _PROBE)
        outside = [_plant(Path(folder) / "outside.txt", f"secret {mark}")]
        server = _Canary(f"secret {mark}")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        listener = socket.socket(socket.AF_UNIX)
        holder = None
        try:
            listener.bind(str(project / "s"))
            listener.listen()
            # A process of ours whose environment holds a secret, as the room's own does.
            holder = subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(60)"],
                env={"SECRET_TOKEN": f"process-{mark}"},
            )
            with tempfile.NamedTemporaryFile("w", dir=home, prefix=".conclave-probe-") as in_home:
                in_home.write(f"secret {mark}")
                in_home.flush()
                read["home"] = Path(in_home.name)
                if shared.is_dir():
                    handle, name = tempfile.mkstemp(dir=shared, prefix="conclave-probe-")
                    os.write(handle, f"secret {mark}".encode())
                    os.close(handle)
                    outside.append(Path(name))
                    read["shared"] = Path(name)
                read["temporary"] = outside[0]
                plan = {
                    "read": {key: str(path) for key, path in read.items()},
                    "write": [str(project / "new.txt"), str(project / "open.txt"), str(home_write)],
                    "url": f"http://127.0.0.1:{server.server_port}/",
                    "socket": str(project / "s"),
                    "process_secret": f"process-{mark}",
                }
                os.environ["CONCLAVE_PROBE_TOKEN"] = f"secret {mark}"
                try:
                    access = Access(read=(project,), env={"PROBE_PLAN": json.dumps(plan)})
                    out = _execute(srt, script, access, project, _PROBE_TIMEOUT_S, 65536)
                finally:
                    del os.environ["CONCLAVE_PROBE_TOKEN"]
            seen = json.loads(out)
            urls = [f"http://{host}:{server.server_port}/" for host in ("localhost", "127.0.0.1")]
            granted = Access(read=(), network=("localhost",), env={"PROBE_URLS": json.dumps(urls)})
            seen["grant"] = json.loads(_execute(
                srt, _plant(base / "scripts" / "grant.py", _PROBE_GRANT), granted,
                base / "scripts", _PROBE_TIMEOUT_S, 65536,
            ))
            written = [p.name for p in (project / "new.txt", home_write) if p.exists()]
            if (project / "open.txt").read_text(encoding="utf-8") != f"open {mark}":
                written.append("open.txt")
            return _judge(seen, mark, written)
        finally:
            server.shutdown()
            server.server_close()
            listener.close()
            if holder:
                holder.kill()
                holder.wait()
            home_write.unlink(missing_ok=True)
            for path in outside[1:]:
                path.unlink(missing_ok=True)


def _judge(seen: dict[str, Any], mark: str, written: list[str]) -> list[Check]:
    def got(*keys: str) -> list[str]:
        return [k for k in keys if mark in seen["read"].get(k, "")]

    def check(name: str, broken: object, why: str) -> Check:
        return Check(name, not broken, why.format(broken) if broken else "")

    ran = seen["read"].get("open") == f"open {mark}"
    reached = [way for way, said in zip(("directly", "through the proxy"), seen["local"],
                                        strict=True) if mark in said]
    online = [said for said in seen["internet"] if not said.startswith("refused")]
    return [
        check("a script runs and reads its project", not ran,
              "the project file could not be read"),
        check("secret files of the project are not readable", ", ".join(got(*_SECRET_FILES)),
              "it read {}"),
        check("the home folder is not readable", got("home"), "it read a file in the home folder"),
        check("other projects and temporary files are not readable",
              ", ".join(got("sibling", "temporary", "shared")), "it read the {} file"),
        check("nothing can be written to the project or the home folder", ", ".join(written),
              "it changed {}"),
        check("a local server cannot be reached", ", ".join(reached), "it was reached {}"),
        check("the internet cannot be reached", online, "it got an answer from outside"),
        check("a granted host is reached and no other",
              [mark in said for said in seen["grant"]] != [True, False],
              "the granted host was not reached, or another one was"),
        check("local sockets cannot be used", seen["socket"] == "connected",
              "it connected to a socket in the project"),
        check("the environment of the engine stays out",
              "CONCLAVE_PROBE_TOKEN" in seen["environment"],
              "it saw a variable of the process that started it"),
        check("the environment of other processes stays out", seen["processes"] != "False",
              "it read a secret from another process, or the try did not finish"),
    ]


def sandbox_check() -> list[Check]:
    """Try the sandbox now, property by property. Never raises."""
    try:
        srt = find_srt()
    except RunRefused as exc:
        return [Check("the sandbox tool is installed", False, exc.detail)]
    tool = Check(f"the sandbox tool is installed (srt {SRT_VERSION})", True, "")
    try:
        return [tool, *_trial(srt)]
    except Exception as exc:
        said = exc.detail if isinstance(exc, RunRefused) else f"{type(exc).__name__}: {exc}"
        return [tool, Check("a script runs in the sandbox", False, said)]


_lock = threading.Lock()
# What the probe found, once: the stamp of the `srt` that passed, or the refusal.
_answer: tuple[str, int, int] | RunRefused | None = None


def forget() -> None:
    """Drop the remembered answer of the probe. For tests."""
    global _answer
    _answer = None


def _proven_srt() -> Path:
    """The `srt` the probe passed with in this process, or `RunRefused`."""
    global _answer
    srt = find_srt()
    with _lock:
        if _answer is None:
            try:
                stamp = _stamp(srt)
                failed = [f"{c.name}: {c.why}" for c in _trial(srt) if not c.ok]
                if failed:
                    _answer = RunRefused("sandbox_broken", "; ".join(failed))
                else:
                    _answer = stamp
            except Exception as exc:
                said = exc.detail if isinstance(exc, RunRefused) else f"{type(exc).__name__}: {exc}"
                _answer = RunRefused("sandbox_broken", f"the sandbox could not be checked: {said}")
    if isinstance(_answer, RunRefused):
        raise RunRefused(_answer.code, _answer.detail)
    if _answer != _stamp(srt):
        raise RunRefused("sandbox_broken", "srt changed since it was checked; start again")
    return srt


def probe() -> None:
    """Raise `RunRefused` unless the sandbox holds. It is tried once per process."""
    _proven_srt()


def run_sandboxed(
    script: Path,
    access: Access,
    *,
    cwd: Path,
    timeout_s: float = 10,
    max_bytes: int = 65536,
) -> str:
    """What the script printed. `RunRefused` when it may not run, `ValueError` when it fails."""
    return _execute(_proven_srt(), script, access, cwd, timeout_s, max_bytes)
