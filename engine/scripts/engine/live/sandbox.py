"""engine.live.sandbox — the only way an agent's script is run (Spec 126, 5.3).

The script runs inside `srt` (`@anthropic-ai/sandbox-runtime`, one pinned version): `bubblewrap`
on Linux, `sandbox-exec` on macOS, where it is started through `srt_macos.mjs`. Nothing runs
until `probe` has shown, in this process, that the tool keeps a script away from what it must not
reach. Every doubt is a `RunRefused`; there is no unprotected run and no switch that skips the
check.
"""
from __future__ import annotations

import atexit
import json
import math
import os
import re
import secrets
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from engine.live import leftovers, sandbox_probe
from engine.live.sandbox_probe import SCRATCH, Check
from enginelib.board.grants import (
    NEVER_READ,
    STEERING,
    STEERING_PREFIXES,
    never_read_name,
    private_roots,
    second_spelling,
)

SRT_VERSION = "0.0.84"
_PACKAGE = "@anthropic-ai/sandbox-runtime"
_LAUNCHER = Path(__file__).with_name("srt_macos.mjs")
_REFUSED = "conclave-srt-refused: "  # how that launcher says it started nothing
INSTALL = f"npm i -g {_PACKAGE}@{SRT_VERSION}"
# Python is never handed the file as a program: it would obey a coding line, which turns a comment
# into code, and would run the `__main__.py` of a file that is also an archive. This fixed line
# reads it as UTF-8 text and runs that text, in every other way as a run of the file would.
_PYTHON_BOOT = """\
def _run():
    import sys
    del sys.argv[0]
    path = sys.argv[0]
    with open(path, "rb") as handle:
        text = handle.read().decode("utf-8-sig")
    names = globals()
    del names["_run"]
    names["__file__"] = path
    try:
        exec(compile(text, path, "exec", dont_inherit=True), names)
    except SystemExit:
        raise
    except BaseException as error:
        # Without the frame of this line, so that the traceback is the script's own.
        sys.excepthook(type(error), error.with_traceback(error.__traceback__.tb_next), error.__traceback__)
        raise SystemExit(1) from None
_run()
"""
_INTERPRETERS = {".py": ("python3", "-I", "-c", _PYTHON_BOOT), ".sh": ("bash",), ".js": ("node",)}
# What each interpreter prints about itself: its real file, then the libraries it loads.
_ASK = {
    "python3": ("-I", "-c", """
import json, os, sys, sysconfig
found = [sys.executable, sysconfig.get_path("stdlib"), sysconfig.get_path("platstdlib")]
library = sysconfig.get_config_var("INSTSONAME") or ""
# Conda and the like keep libffi, libssl and zlib here.
found.append(os.path.join(sys.base_prefix, "lib"))
for folder in ("LIBDIR", "PYTHONFRAMEWORKPREFIX"):
    path = os.path.join(sysconfig.get_config_var(folder) or "", library)
    if (".so" in library or ".framework" in library) and os.path.isfile(path):
        found.append(path)
print(json.dumps(found))
"""),
    "bash": ("-c", """printf '["%s"]' "$BASH" """),
    "node": ("-p", "JSON.stringify([process.execPath])"),
}
# Folders that programs share with much else, keyrings included: never opened as a whole.
_SHARED_IN_HOME = (".local", ".local/bin", ".local/lib", ".local/share", ".cache", "Library")


def _any_case(pattern: str) -> str:
    """The pattern for every spelling: a macOS disk ignores case, and the sandbox rules do not."""
    return "".join(f"[{c.lower()}{c.upper()}]" if c.isalpha() else c for c in pattern)


# Denied inside every folder a script may read.
_NEVER_READ = tuple(map(_any_case, NEVER_READ))
_STDERR_KEPT = 4096
_PROBE_TIMEOUT_S = 20
_KILL_GRACE_S = 1.0
_OUTER_EXTRA_S = 5
_RETRY_AFTER_S = 60
# `srt`'s shared folder can only be hidden entry by entry (it is bound back over a deny of the
# folder), and an entry another program removes before the mount makes bwrap give up. So a run
# that did not get as far as the script is started again.
_STARTS = 3
# What `srt` starts by name, outside its sandbox.
_SRT_STARTS = ("node", "which", "rg", "bwrap", "socat", "bash", "sh", "log", "sandbox-exec")

# Runs inside the sandbox around the script. `srt` starts from a neutral folder, so this goes
# to the script's own. It ends the whole run after a time even if the engine is gone, says that
# the script is about to start, and says how it ended: `srt` itself reports success for a child
# that a signal ended. These lines carry a mark that arrives on stdin, so that it is on no
# command line and in no environment; the script gets an empty stdin. One that dug the mark out
# of this shell's memory could only spoil its own result.
_WRAPPER = (
    'unset conclave_mark; read -r conclave_mark; cd "$1" || exit 126; limit=$2; shift 2; '
    '( sleep "$limit"; kill -KILL 0 ) </dev/null >/dev/null 2>&1 & dog=$!; '
    'printf "%s started\\n" "$conclave_mark" >&2; '
    '"$@" </dev/null; code=$?; kill "$dog" 2>/dev/null; '
    'printf "\\n%s ended %s\\n" "$conclave_mark" "$code" >&2; exit "$code"'
)


class TimedOut(ValueError):
    """A run or a question that took too long, which may go better next time."""


class NotStarted(ValueError):
    """A run that failed before its script started."""


class RunRefused(Exception):
    """A source that was not run.

    `code` is `sandbox_missing`, `sandbox_version`, `sandbox_broken`, `needs_grant`,
    `secret_missing`, `bad_source` or `registry`.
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
    """Denied by name: the folders and files that hold keys and settings."""
    return _resolved(private_roots(home))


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


def _readable(asked: tuple[Path, ...], home: Path) -> list[Path]:
    """The folders asked for that exist. One that would undo a rule of the sandbox is refused,
    and so is one that is not the resolved path: the caller checked what it named, and a link
    put there since would lead past that check."""
    too_wide = [*_hidden_roots(home), home, Path("/")]
    private = _private_roots(home)
    found = []
    for named in map(Path, asked):
        path = named.resolve()
        why = ""
        if any(root.is_relative_to(path) for root in too_wide):
            why = "it is or holds a home or temporary folder"
        elif any(path.is_relative_to(root) for root in private):
            why = "it is inside a folder of keys or settings"
        elif never_read_name(path):
            why = "files with this name are never readable"
        elif set("*?[]") & set(str(path)):
            why = "its name holds a wildcard character"
        elif second_spelling(path):
            why = "it is a second spelling of the disk, or holds one"
        elif path != named:
            why = f"{named} is a link to it, or became one"
        if why:
            raise RunRefused("bad_source", f"cannot give read access to {path}: {why}")
        found.append(path)
    return [path for path in dict.fromkeys(found) if path.exists()]


def _never_read_in(folder: Path) -> list[str]:
    """The patterns of the never-read files in an opened folder. The ones of `_NEVER_READ` look
    for `.git` and `.claude` below it, so a folder that is one of them, or lies in `.git`, needs
    its own."""
    parts = [part.casefold() for part in folder.parts]
    names = []
    if ".git" in parts:
        names += ["config", "**/config"]
    if parts[-1] == ".claude":
        names.append("settings*.json")
    return [f"{folder}/{name}" for name in (*_NEVER_READ, *map(_any_case, names))]


def _too_shared(folder: Path, home: Path) -> bool:
    """Whether opening this folder would open much more than an interpreter's libraries."""
    wide = [*_hidden_roots(home), *_private_roots(home), home]
    wide += [(home / name).resolve() for name in _SHARED_IN_HOME]
    return any(root.is_relative_to(folder) for root in wide)


# Where the system's own programs and files are, on Linux and macOS.
_SYSTEM = (
    "/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc", "/private/etc", "/dev", "/proc", "/sys",
    "/System", "/Library",
)


def _cannot_be_hidden(folder: Path, run_files: Sequence[Path]) -> bool:
    """Whether hiding this folder would take the system or the interpreter with it: the disk
    root always does."""
    return any(p.is_relative_to(folder) for p in (*_resolved(list(map(Path, _SYSTEM))), *run_files))


def build_settings(
    access: Access,
    script: Path,
    srt_home: Path,
    interpreter: Path,
    *,
    libraries: Sequence[Path] = (),
    hide: Sequence[Path] = (),
    others: Sequence[Path] = (),
) -> dict[str, Any]:
    """The settings file of one run. Raises `RunRefused` for an access that cannot be given.

    `hide` is the project's folders: a script sees of them only what `access.read` names, also
    where no rule about home or temporary folders covers them. `others` is the folders of the
    room's other projects, hidden the same way, except one that holds the system or the
    interpreter: no script would start, so what only the standard rules hide of it stays
    readable."""
    for name in access.env:
        if name in STEERING or name.startswith(STEERING_PREFIXES):
            raise RunRefused("bad_source", f"the variable {name} cannot be given to a script")
    home = Path.home().resolve()
    if home == Path(home.anchor):
        raise RunRefused("sandbox_broken", "the home folder is the root of the disk")
    own = _resolved(list(hide))
    if any(p == Path(p.anchor) for p in own):
        raise RunRefused("bad_source", "a folder of the project is the root of the disk")
    run_files = _resolved([interpreter, *libraries])
    own += [p for p in _resolved(list(others)) if not _cannot_be_hidden(p, run_files)]
    own = list(dict.fromkeys(own))
    hidden = _hidden_roots(home) + own
    opened = _readable(access.read, home) + _resolved([script, srt_home])
    # The interpreter's file and the libraries it named, where home or /tmp would hide them.
    needed = _resolved([interpreter]) + [
        folder for folder in _resolved(list(libraries)) if not _too_shared(folder, home)
    ]
    opened += [p for p in needed if any(p.is_relative_to(root) for root in hidden)]
    shared = _resolved([Path(p) for p in _SRT_SHARED_TMP])
    # A folder of the project inside an opened one stays open with it: DATA inside CODE.
    closed = [p for p in own if not any(p.is_relative_to(o) for o in opened)]
    denied = _hidden_roots(home) + closed + _private_roots(home)
    for folder in shared:
        denied += _around(folder, opened)

    def literal(path: Path) -> dict[str, Any]:
        return {"path": str(path), "literal": True}

    patterns = [name for root in opened if root.is_dir() for name in _never_read_in(root)]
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


def _search_path(avoid: Sequence[Path]) -> str:
    """PATH without what would let a project choose a program that runs outside the sandbox:
    relative and empty entries, and entries inside a folder in `avoid`."""
    banned = [Path(os.path.abspath(p)) for p in avoid] + [Path(p).resolve() for p in avoid]
    kept = []
    for entry in os.environ.get("PATH", os.defpath).split(os.pathsep):
        if not os.path.isabs(entry):
            continue
        spellings = (Path(os.path.normpath(entry)), Path(entry).resolve())
        if not any(s.is_relative_to(b) for s in spellings for b in banned):
            kept.append(entry)
    return os.pathsep.join(kept) or os.defpath


def _inside(path: Path, avoid: Sequence[Path]) -> bool:
    return any(path.resolve().is_relative_to(Path(p).resolve()) for p in avoid)


def _clean_env(extra: Mapping[str, str], avoid: Sequence[Path] = ()) -> dict[str, str]:
    """What `srt` starts with. It hands all of it on to the script, so nothing is copied."""
    env = {
        "PATH": _search_path(avoid),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "HOME": str(Path.home()),
    }
    env.update(extra)
    return env


def _program(name: str, avoid: Sequence[Path]) -> str | None:
    """A program to be run outside the sandbox. A link into a folder in `avoid` is refused."""
    found = shutil.which(name, path=_search_path(avoid))
    if found and _inside(Path(found), avoid):
        raise RunRefused(
            "sandbox_broken", f"{found} leads into a folder of the project; take it off PATH"
        )
    return found


def find_srt(avoid: Sequence[Path] = ()) -> Path:
    """The `srt` on PATH, of exactly the pinned version, and not from a folder in `avoid`."""
    if sys.platform not in ("linux", "darwin"):
        raise RunRefused("sandbox_missing", f"there is no sandbox for {sys.platform}")
    found = _program("srt", avoid)
    if found is None:
        raise RunRefused("sandbox_missing", f"srt is not on PATH; install it with: {INSTALL}")
    for name in _SRT_STARTS:
        _program(name, avoid)
    try:
        said = subprocess.run(
            [found, "--version"], capture_output=True, text=True, timeout=10,
            env=_clean_env({}, avoid), cwd="/", stdin=subprocess.DEVNULL,
        )
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise RunRefused("sandbox_broken", f"`srt --version` did not run: {exc}") from exc
    version = said.stdout.strip()
    if said.returncode != 0 or version != SRT_VERSION:
        raise RunRefused(
            "sandbox_version",
            f"srt {SRT_VERSION} is needed, {found} says {version[:40] or 'nothing'}; {INSTALL}",
        )
    return Path(found)


# What each interpreter said about itself, by the file that was asked.
_interpreters: dict[tuple[str, int], tuple[Path, tuple[Path, ...]]] = {}


def _interpreter(name: str, avoid: Sequence[Path]) -> tuple[Path, tuple[Path, ...]]:
    """The real file of an interpreter and the libraries it loads.

    The one on PATH may be a version manager's shim, which cannot work inside the sandbox, so
    it is asked once, outside, from a neutral folder.
    """
    found = _program(name, avoid)
    if found is None:
        raise ValueError(f"{name} is not on PATH")
    key = (found, os.stat(found).st_mtime_ns)
    if key not in _interpreters:
        try:
            said = subprocess.run(
                [found, *_ASK[name]], capture_output=True, text=True, timeout=10,
                env=_clean_env({}, avoid), cwd="/", stdin=subprocess.DEVNULL,
            )
            files = [Path(p) for p in json.loads(said.stdout) if p]
            if said.returncode != 0 or not files or not files[0].is_file():
                raise ValueError("no file")
        except subprocess.TimeoutExpired as exc:
            raise TimedOut(f"{found} did not answer in 10 s") from exc
        except (OSError, ValueError, TypeError) as exc:
            with open(found, "rb") as handle:
                shim = handle.read(2) == b"#!"
            kind = "it is a shim script" if shim else "it may be a shim"
            raise ValueError(
                f"{found} did not say where its interpreter is ({kind}); "
                f"put the real {name} on PATH"
            ) from exc
        _interpreters[key] = (files[0].resolve(), tuple(files[1:]))
    real, libraries = _interpreters[key]
    if _inside(real, avoid):
        raise ValueError(f"{found} runs {real}, which is inside the folder the script reads")
    return real, libraries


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


def _launch(srt: Path, avoid: Sequence[Path]) -> list[str]:
    """The words that start `srt`, before its arguments: the one place where macOS differs.

    There `srt`'s own profile lets a script read the environment of other processes and ask the
    keychain services, so the launcher beside this file makes the same start from `srt`'s
    library with rules against both.
    """
    if sys.platform != "darwin":
        return [str(srt)]
    node, home = _program("node", avoid), _srt_home(srt)
    if node is None:
        raise RunRefused("sandbox_broken", "cannot find node on PATH")
    if not (home / "dist" / "index.js").is_file():
        raise RunRefused(
            "sandbox_broken",
            f"{srt} is not a link into the npm package; on macOS install it globally: {INSTALL}",
        )
    return [node, str(_LAUNCHER), str(home)]


# ── one run ───────────────────────────────────────────────────────────────

# The runs and scratch folders of this moment, for the case that the engine ends in the middle.
_live: set[subprocess.Popen[bytes]] = set()
_scratch: set[str] = set()
_marks: set[leftovers.Mark] = set()  # macOS: what tells the processes of each run apart
# Set when the engine is exiting: a thread still running must not start anything more.
_ending = False
_starting = threading.Lock()


@atexit.register
def _end_live_runs() -> None:
    global _ending
    with _starting:
        _ending = True
    for proc in list(_live):
        _kill_group(proc)
    for mark in list(_marks):  # while its folders are still there
        leftovers.end(mark)
    for folder in list(_scratch):
        shutil.rmtree(folder, ignore_errors=True)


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


def _collect(
    proc: subprocess.Popen[bytes], mark: str, deadline: float, timeout_s: float, max_bytes: int
) -> str:
    assert proc.stdout is not None and proc.stderr is not None
    out, err = bytearray(), bytearray()
    slow = f"killed after {timeout_s:g} s"
    began, started = f"{mark} started\n".encode(), False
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
                started = started or began in err  # before the older part is dropped
                del err[:-_STDERR_KEPT]
            if len(out) > max_bytes:
                raise ValueError(f"printed more than {max_bytes} bytes")
            if exited and not events:
                break  # a child it left behind still holds the pipe
            if time.monotonic() > deadline:
                raise TimedOut(slow)
    try:
        code = proc.wait(max(0.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        raise TimedOut(slow) from None
    lines = [line for line in err.decode("utf-8", "replace").splitlines() if line.strip()]
    form = re.compile(rf"{mark} ended (\d+)")
    ended = [match[1] for match in map(form.fullmatch, lines) if match]
    lines = [line for line in lines if not line.startswith(f"{mark} ")]
    said = lines[-1].strip() if lines else "nothing on stderr"
    refused = [line for line in lines if line.startswith(_REFUSED)]
    if refused and not started:  # once the script runs, such a line is only its own text
        raise RunRefused("sandbox_broken", refused[-1].removeprefix(_REFUSED))
    if code != 0 or ended != ["0"]:
        status = code if code != 0 else (ended[-1] if ended else "unknown")
        kind = ValueError if started else NotStarted
        raise kind(f"exit code {status}: {said}")
    try:
        return out.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("printed bytes that are not UTF-8 text") from None


def _checked_script(script: Path) -> Path:
    """The script resolved, refused unless it is the very file its path names.

    Neither the file nor the folder that holds it may be a link: together they are
    `<advisor>/<file>` under a scripts folder, and a link in either could name any file on the
    disk. Links further up (`/tmp` on macOS, a linked data folder) are the machine's own.
    """
    if script.suffix not in _INTERPRETERS:
        raise RunRefused("bad_source", f"a script ends in {', '.join(_INTERPRETERS)}")
    path = Path(os.path.abspath(script.parent)) / script.name
    real = path.resolve()
    why = ""
    if real != path.parent.parent.resolve() / path.parent.name / path.name:
        why = "it or its folder is a link"
    elif never_read_name(real):
        why = "files with this name are never readable"
    elif any(real.is_relative_to(root) for root in _private_roots(Path.home().resolve())):
        why = "it is inside a folder of keys or settings"
    if why:
        raise RunRefused("bad_source", f"cannot run {script}: {why}")
    if not real.is_file():
        raise ValueError(f"no script file {script}")
    return real


def _execute(
    srt: Path,
    script: Path,
    access: Access,
    cwd: Path,
    timeout_s: float,
    max_bytes: int,
    avoid: Sequence[Path] = (),
    hide: Sequence[Path] = (),
    others: Sequence[Path] = (),
    on_left: Callable[[leftovers.Report], None] | None = None,
) -> str:
    """Run `script` inside `srt`. No check of the sandbox happens here: see `probe`.

    On macOS what the run leaves behind is ended before this returns or raises. `on_left` gets
    the report of that; without it, a run of which something may be left is a `ValueError`."""
    script = _checked_script(script)
    avoid = (*avoid, cwd, *access.read)
    name, *flags = _INTERPRETERS[script.suffix]
    interpreter, libraries = _interpreter(name, avoid)
    command = [str(interpreter), *flags, str(script)]
    deadline = time.monotonic() + timeout_s  # for all the starts together
    start = 1
    while True:
        try:
            return _start(
                srt, script, access, cwd, command, libraries, avoid, hide, others, deadline,
                timeout_s, max_bytes, on_left,
            )
        except NotStarted:
            if start == _STARTS:
                raise
            if time.monotonic() >= deadline:
                raise TimedOut(f"killed after {timeout_s:g} s") from None
            start += 1


def _start(
    srt: Path,
    script: Path,
    access: Access,
    cwd: Path,
    command: list[str],
    libraries: Sequence[Path],
    avoid: Sequence[Path],
    hide: Sequence[Path],
    others: Sequence[Path],
    deadline: float,
    timeout_s: float,
    max_bytes: int,
    on_left: Callable[[leftovers.Report], None] | None,
) -> str:
    with _starting:  # a folder made after the exit removed them would stay
        if _ending:
            raise ValueError("the engine is stopping")
        folder = tempfile.mkdtemp(dir=SCRATCH, prefix="conclave-srt-")
        _scratch.add(folder)
    mark = None
    try:
        env = _clean_env(access.env, avoid)
        if access.network:
            # On Linux `srt` reaches its proxy through sockets in TMPDIR, and hiding the
            # temporary files would hide them too: give it a folder of its own and open that.
            sockets = Path(folder) / "sockets"
            sockets.mkdir()
            env["TMPDIR"] = str(sockets)
            # Node's `fetch` and `http` pass the proxy variables by unless told (22.21, 24).
            # `srt`, itself a Node program, gets none of those variables, so this is inert there.
            env["NODE_USE_ENV_PROXY"] = "1"
            if sys.platform != "darwin":
                # `curl` and Python trust the system's certificates, so a proxy that signs with
                # one of them would fail Node alone. macOS keeps them behind the keychain,
                # which a script cannot reach.
                env["NODE_USE_SYSTEM_CA"] = "1"
            access = replace(access, read=(*access.read, sockets.resolve()))
        if leftovers.applies():
            mark = leftovers.mark(Path(folder))
            _marks.add(mark)
            access = replace(access, read=(*access.read, mark.inside))
        path = Path(folder) / "settings.json"
        settings = build_settings(
            access, script, _srt_home(srt), Path(command[0]), libraries=libraries, hide=hide,
            others=others,
        )
        path.write_text(json.dumps(settings), encoding="utf-8")
        token = secrets.token_hex(8)
        limit = str(math.ceil(max(deadline - time.monotonic(), 0)) + _OUTER_EXTRA_S)
        with _starting:
            if _ending:
                raise ValueError("the engine is stopping")
            stdin, to_wrapper = os.pipe()
            try:
                os.write(to_wrapper, f"{token}\n".encode())
                os.close(to_wrapper)
                proc = subprocess.Popen(
                    [*_launch(srt, avoid), "--settings", str(path), "--", "/bin/sh", "-c",
                     _WRAPPER, "run", str(cwd.resolve()), limit, *command],
                    cwd=folder,  # neutral: a relative name is looked for where nothing is planted
                    env=env,
                    stdin=stdin,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    start_new_session=True,  # the rules of macOS do not hold within a group
                )
            finally:
                os.close(stdin)
            _live.add(proc)
        try:
            return _collect(proc, token, deadline, timeout_s, max_bytes)
        finally:
            _kill_group(proc)
            _live.discard(proc)
            for pipe in (proc.stdout, proc.stderr):
                if pipe:
                    pipe.close()
            if mark:  # after the group: what left it is found by the mark
                report = leftovers.end(mark)
                if on_left:
                    on_left(report)
                elif report.why:
                    raise ValueError(report.why)
    finally:
        if mark:
            _marks.discard(mark)
        shutil.rmtree(folder, ignore_errors=True)
        _scratch.discard(folder)


# ── the check that the sandbox holds ──────────────────────────────────────


def _trial(srt: Path, avoid: Sequence[Path] = ()) -> list[Check]:
    """The probe of `sandbox_probe`, run with this `srt`."""
    reports: list[leftovers.Report] = []  # macOS: its last line says why, so no run raises it

    def run(
        script: Path,
        read: tuple[Path, ...],
        network: tuple[str, ...],
        env: Mapping[str, str],
        cwd: Path,
    ) -> str:
        access = Access(read=read, network=network, env=env)
        return _execute(
            srt, script, access, cwd, _PROBE_TIMEOUT_S, 65536, avoid, on_left=reports.append
        )

    return sandbox_probe.trial(run, Path(_SRT_SHARED_TMP[0]), reports)


def _said(exc: Exception) -> str:
    return exc.detail if isinstance(exc, RunRefused) else f"{type(exc).__name__}: {exc}"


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
        return [tool, Check("a script runs in the sandbox", False, _said(exc))]


_lock = threading.Lock()
# What the probe found: the stamp of the `srt` that passed, or the refusal. A property that
# failed is remembered for good; a probe that only timed out may be tried again after a while.
_answer: tuple[str, int, int] | RunRefused | None = None
_retry_at = math.inf


def _now() -> float:
    return time.monotonic()


def forget() -> None:
    """Drop what was learnt about the sandbox and the interpreters. For tests."""
    global _answer, _retry_at
    _answer, _retry_at = None, math.inf
    _interpreters.clear()


def _proven_srt(avoid: Sequence[Path] = ()) -> Path:
    """The `srt` the probe passed with in this process, or `RunRefused`."""
    global _answer, _retry_at
    srt = find_srt(avoid)
    with _lock:
        if _answer is None or _now() >= _retry_at:
            _retry_at = math.inf
            try:
                stamp = _stamp(srt)
                failed = [f"{c.name}: {c.why}" for c in _trial(srt, avoid) if not c.ok]
                if failed:
                    _answer = RunRefused("sandbox_broken", "; ".join(failed))
                else:
                    _answer = stamp
            except Exception as exc:
                if isinstance(exc, TimedOut):
                    _retry_at = _now() + _RETRY_AFTER_S
                _answer = RunRefused(
                    "sandbox_broken", f"the sandbox could not be checked: {_said(exc)}"
                )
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
    avoid: tuple[Path, ...],
    others: tuple[Path, ...] = (),
    timeout_s: float = 10,
    max_bytes: int = 65536,
) -> str:
    """What the script printed. `RunRefused` when it may not run, `ValueError` when it fails.

    `avoid` is the project's folders: no program that runs outside the sandbox is taken from
    them, whatever `cwd` and `access.read` are, and the script reads of them only what
    `access.read` names. `others` is hidden from the script the same way, as far as it can be
    (`build_settings`), and takes no part in the choice of programs.
    """
    srt = _proven_srt((*avoid, cwd, *access.read))
    return _execute(srt, script, access, cwd, timeout_s, max_bytes, avoid, avoid, others)
