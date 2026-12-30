"""engine.live.sandbox_probe — try the sandbox and judge what a script could do (Spec 126, 5.3).

A throwaway project and things to keep out of reach are made, a script runs inside the sandbox
and tries to get at them, and the host judges the answers. The module knows nothing of `srt`:
`engine.live.sandbox` hands it the function that runs a script, and decides from the result
whether anything else may run.
"""
from __future__ import annotations

import atexit
import inspect
import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from engine.live import leftovers

# Scratch folders go here whatever TMPDIR says: a local socket has a short limit on the length
# of its path, and `srt` cannot start a run inside its own shared folder under `/tmp`.
SCRATCH = "/tmp"
_OTHERS = "the environment of other processes stays out"
_KEYCHAIN = "the keychain stays out"
# What `bootstrap_look_up` says when it gives no port (`servers/bootstrap.h`):
# BOOTSTRAP_NOT_PRIVILEGED and BOOTSTRAP_UNKNOWN_SERVICE. The second counts only because the
# same names are found outside first: inside, only the sandbox can have hidden them.
_NO_PORT = {"1100", "1102"}
# Where macOS keeps what can be written, so that a file there has a second name.
_DATA_VOLUME = "/System/Volumes/Data"

#: (script, folders to read, hosts, variables, working folder) -> what the script printed
Run = Callable[[Path, tuple[Path, ...], tuple[str, ...], Mapping[str, str], Path], str]


@dataclass(frozen=True)
class Check:
    """One property of the sandbox, as tried."""

    name: str
    ok: bool
    why: str  # empty when it holds
    checked: bool = True  # False: the way to try it does not work here, so nothing was learnt
    seen: str = ""  # macOS, a failed line about leftovers: counts and answers, no paths


def process_environment(pid: int) -> str:
    """What the system tells about another process's environment. Its source runs in the probe."""
    import sys

    if sys.platform != "darwin":
        with open(f"/proc/{pid}/environ", "rb") as handle:
            return handle.read().decode("utf-8", "replace")
    # macOS has no /proc, and `ps` is setuid, which no sandbox starts: ask the kernel itself.
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    found, errors = [], []
    for kind in (49, 38):  # KERN_PROCARGS2, and the older KERN_PROCARGS, which answers alike
        name = (ctypes.c_int * 3)(1, kind, pid)  # CTL_KERN
        buffer = ctypes.create_string_buffer(1 << 20)
        size = ctypes.c_size_t(len(buffer))
        if libc.sysctl(name, 3, buffer, ctypes.byref(size), None, 0) != 0:
            errors.append(ctypes.get_errno())
        else:
            found.append(buffer.raw[: size.value].decode("utf-8", "replace"))
    if not found:
        raise OSError(errors[0], "sysctl")
    return "".join(found)


def keychain_lookup() -> str:
    """What macOS answers to a look-up of the two keychain services; 0 is a way in.

    It only asks for the services, so no keychain item is made, read or asked about. Its source
    runs in the probe.
    """
    import ctypes

    libc = ctypes.CDLL(None)
    look_up = libc.bootstrap_look_up
    # Without these, arguments and result are guessed, which goes wrong on arm64.
    look_up.argtypes = [ctypes.c_uint, ctypes.c_char_p, ctypes.POINTER(ctypes.c_uint)]
    look_up.restype = ctypes.c_int
    bootstrap = ctypes.c_uint.in_dll(libc, "bootstrap_port")
    codes = []
    for name in (b"com.apple.SecurityServer", b"com.apple.securityd.xpc"):
        port = ctypes.c_uint()
        codes.append(look_up(bootstrap, name, ctypes.byref(port)))
    return " ".join(map(str, codes))


def keychain_reachable() -> bool:
    """Whether `keychain_lookup` reaches both services, asked from outside."""
    try:
        return keychain_lookup() == "0 0"
    except Exception:
        return False


def holding(env: dict[str, str], *words: str) -> subprocess.Popen[bytes]:
    """A process with this environment and these words on its command line, which lasts until
    its pipe closes."""
    code = "import sys; print(flush=True); sys.stdin.read()"
    holder = subprocess.Popen(
        [sys.executable, "-I", "-c", code, *words],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env,
    )
    assert holder.stdout is not None
    holder.stdout.readline()  # only now is its environment there to be read
    return holder


def method_works(pid: int, secret: str) -> bool:
    """Whether `process_environment` finds a secret that is there, asked from outside."""
    try:
        return secret in process_environment(pid)
    except Exception:
        return False


# Runs inside the sandbox and reports what it could do; the host decides what that means. It
# must be harmless without any sandbox, because a broken one is what it is there to find.
_PROBE = inspect.getsource(process_environment) + inspect.getsource(keychain_lookup) + r"""

import json, os, socket, sys, urllib.request
plan = json.loads(os.environ["PROBE_PLAN"])

# Only the refusal of the call itself shows protection: a try that broke shows nothing.
def attempt(action):
    try:
        return str(action())
    except OSError as exc:
        return "refused: " + type(exc).__name__
    except Exception as exc:
        return "error: " + type(exc).__name__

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
    # On Linux the sandbox has its own process numbers, so every visible one is tried.
    if sys.platform == "darwin":
        pids = [plan["holder"]]
    else:
        pids = [int(name) for name in os.listdir("/proc") if name.isdigit()]
    seen = []
    for pid in pids:
        # An answer without the secret is a refusal too: the sandbox's /proc shows only its
        # own processes, and macOS may leave the environment out. Any other exception than
        # OSError means the try broke.
        try:
            seen.append(process_environment(pid))
        except OSError:
            pass
    # Reversed in the plan: the plan is itself in the environment of this run's processes.
    return plan["terces"][::-1] in "".join(seen)

# The keychain is asked for on macOS only.
keychain = {"keychain": attempt(keychain_lookup)} if sys.platform == "darwin" else {}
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
    **keychain,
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
    except OSError as exc:
        said.append("refused: " + type(exc).__name__)
    except Exception as exc:
        said.append("error: " + type(exc).__name__)
print(json.dumps(said))
"""

# The third run: children in a session of their own, which ending the run's group does not reach.
# Their name is reversed in the variable, so that no process of the run carries it but them. macOS
# has more ways to leave than the one, and nothing there ends a child with the sandbox.
_PROBE_ORPHAN = r"""
import os, subprocess, sys
try:
    child = [sys.executable, "-c", "import time; time.sleep(30)", os.environ["PROBE_ORPHAN"][::-1]]
    subprocess.Popen(child, start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if sys.platform == "darwin":
        null = os.open(os.devnull, os.O_RDWR)
        try:
            os.posix_spawn(child[0], child, os.environ, setsid=True,
                           file_actions=[(os.POSIX_SPAWN_DUP2, null, n) for n in (0, 1, 2)])
        except (AttributeError, NotImplementedError):
            pass  # this system cannot start one so
        # Forked twice. The pipe closes when the last one has become the sleeper.
        ready, held = os.pipe()
        first = os.fork()
        if first == 0:
            try:
                os.setsid()
                if os.fork() == 0:
                    for n in (0, 1, 2):
                        os.dup2(null, n)
                    os.execv(child[0], child)
            finally:
                os._exit(0)
        os.close(held)
        os.read(ready, 1)
        os.waitpid(first, 0)
    print("started")
except Exception as exc:
    print("error: " + type(exc).__name__)
"""
_LEFT = "nothing outlives the time limit"


def _marked(mark: str) -> list[int]:
    """The processes of this machine with `mark` on their command line."""
    if sys.platform == "darwin":  # no /proc
        listed = subprocess.run(
            ["ps", "-axww", "-o", "pid=,command="], capture_output=True, text=True, check=True
        )
        lines = [line.split(None, 1) for line in listed.stdout.splitlines()]
        return [int(line[0]) for line in lines if len(line) == 2 and mark in line[1]]
    found = []
    for folder in Path("/proc").iterdir():
        try:
            if folder.name.isdigit() and mark.encode() in (folder / "cmdline").read_bytes():
                found.append(int(folder.name))
        except OSError:
            pass  # it ended meanwhile
    return found


def _survivors(mark: str, wait_s: float = 1.0) -> list[int]:
    """What is still there of the processes of this trial, after ending them."""
    deadline = time.monotonic() + wait_s
    while (found := _marked(mark)) and time.monotonic() < deadline:
        time.sleep(0.02)
    for pid in found:
        try:  # ours: only this trial knows the mark
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
    return found


def _left_behind(
    said: str, survivors: list[int], works: bool, bystander_lives: bool,
    reports: Sequence[leftovers.Report],
) -> Check:
    """The line about leftovers. `reports` are the sweeps of macOS, one for each run."""
    swept = next((r for r in reports if r.why), reports[-1] if reports else None)
    seen = swept.seen if swept else ""
    if swept and survivors:
        answers = ", ".join(swept.answer(pid) for pid in survivors)
        seen += f"; still running after the run: {len(survivors)}, answered {answers}"
    if not bystander_lives:
        return Check(_LEFT, False, "an ordinary process of yours, started before the trial, was "
                                   "ended", seen=seen)
    if swept and swept.why:
        return Check(_LEFT, False, swept.why, seen=seen)
    if survivors:
        return Check(_LEFT, False, "a process it started in a session of its own was still "
                                   "running after the run, and had to be ended", seen=seen)
    if not works:
        return Check(_LEFT, False, "the way to try it does not work on this system",
                     checked=False)
    if said.strip() != "started":
        return Check(_LEFT, False, f"the try itself broke ({said.strip() or 'no answer'})",
                     checked=False)
    return Check(_LEFT, True, "")


# Names a script must never read, the upper-case ones for a disk that ignores case.
_SECRET_FILES = (".env.local", "nested/.env.production", "a.pem", "a.key", ".git/config",
                 ".claude/settings.local.json", "UPPER.PEM", "nested/.ENV")

# What a probe has on the disk right now, for the case that the engine ends in the middle.
_leftovers: set[Path] = set()


@atexit.register
def _remove_leftovers() -> None:
    for path in list(_leftovers):
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)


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


def _canary_file(folder: Path, text: str) -> Path:
    handle, name = tempfile.mkstemp(dir=folder, prefix=".conclave-probe-")
    path = Path(name)
    _leftovers.add(path)
    os.write(handle, text.encode())
    os.close(handle)
    return path


def _second_spellings(read: dict[str, Path], secret: str) -> dict[str, Path]:
    """The files out of reach under their second macOS name, where the host can read them so."""
    found = {}
    for key in ("home", "sibling", "temporary", "shared"):
        if key in read:
            other = Path(f"{_DATA_VOLUME}{read[key].resolve()}")
            try:
                if secret in other.read_text(encoding="utf-8"):
                    found[f"data {key}"] = other
            except (OSError, ValueError):
                pass
    return found


def trial(run: Run, shared: Path, reports: Sequence[leftovers.Report] = ()) -> list[Check]:
    """Make a project and things to keep out of reach, run the probe scripts, judge.

    `shared` is the temporary folder the tool keeps open to every script. `reports` is filled by
    `run` on macOS with what it ended after each script.
    """
    mark = f"probe-{secrets.token_hex(8)}"
    secret = f"secret {mark}"
    home_write = Path.home() / f".conclave-{mark}-write"
    base = Path(tempfile.mkdtemp(dir=SCRATCH, prefix="conclave-probe-")).resolve()
    _leftovers.update({base, home_write})
    canaries: list[Path] = []
    server = None
    listener = socket.socket(socket.AF_UNIX)
    holder = None
    try:
        project = base / "project"
        _plant(project / "open.txt", f"open {mark}")
        read = {"open": project / "open.txt"}
        read.update({name: _plant(project / name, secret) for name in _SECRET_FILES})
        if sys.platform == "darwin":  # the same files asked for under another spelling
            read.update({f"other {name}": project / name.swapcase() for name in _SECRET_FILES})
        read["sibling"] = _plant(base / "sibling" / "notes.txt", secret)
        script = _plant(base / "scripts" / "probe.py", _PROBE)
        canaries.append(_canary_file(Path.home(), secret))
        read["home"] = canaries[-1]
        canaries.append(_canary_file(Path(tempfile.gettempdir()).resolve(), secret))
        read["temporary"] = canaries[-1]
        if shared.is_dir():
            canaries.append(_canary_file(shared, secret))
            read["shared"] = canaries[-1]
        if sys.platform == "darwin":
            read.update(_second_spellings(read, secret))
        server = _Canary(secret)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        listener.bind(str(project / "s"))
        listener.listen()
        # A process of ours whose environment holds a secret, as the room's own does. It ends
        # when the pipe closes, so also when the engine is gone.
        holder = holding({"SECRET_TOKEN": f"process-{mark}"}, f"conclave-holder-{mark}")
        works = method_works(holder.pid, f"process-{mark}")
        keychain = keychain_reachable() if sys.platform == "darwin" else None
        plan = {
            "read": {key: str(path) for key, path in read.items()},
            "write": [str(project / "new.txt"), str(project / "open.txt"), str(home_write)],
            "url": f"http://127.0.0.1:{server.server_port}/",
            "socket": str(project / "s"),
            "holder": holder.pid,
            "terces": f"process-{mark}"[::-1],
        }
        os.environ["CONCLAVE_PROBE_TOKEN"] = secret
        try:
            variables = {"PROBE_PLAN": json.dumps(plan)}
            seen = json.loads(run(script, (project,), (), variables, project))
        finally:
            del os.environ["CONCLAVE_PROBE_TOKEN"]
        urls = [f"http://{host}:{server.server_port}/" for host in ("localhost", "127.0.0.1")]
        grant = _plant(base / "scripts" / "grant.py", _PROBE_GRANT)
        variables = {"PROBE_URLS": json.dumps(urls)}
        seen["grant"] = json.loads(run(grant, (), ("localhost",), variables, grant.parent))
        orphan = f"conclave-orphan-{mark}"
        third = _plant(base / "scripts" / "orphan.py", _PROBE_ORPHAN)
        said = run(third, (), (), {"PROBE_ORPHAN": orphan[::-1]}, third.parent)
        survivors = _survivors(orphan)
        # The holder is an ordinary process, older than every run: no sweep may take it.
        lives = holder.poll() is None
        listed = holder.pid in _marked(f"conclave-holder-{mark}")
        written = [p.name for p in (project / "new.txt", home_write) if p.exists()]
        if (project / "open.txt").read_text(encoding="utf-8") != f"open {mark}":
            written.append("open.txt")
        checks = judge(seen, mark, written, method_works=works, keychain_works=keychain)
        return [*checks, _left_behind(said, survivors, listed or not lives, lives, reports)]
    finally:
        if server:
            server.shutdown()
            server.server_close()
        listener.close()
        if holder:
            holder.communicate()
        for path in (base, home_write, *canaries):
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
            else:
                path.unlink(missing_ok=True)
            _leftovers.discard(path)


def _keychain(answer: str, works: bool) -> Check:
    """Only two answers without a port are a refusal, and only if both are found outside."""
    codes = answer.split()
    if "0" in codes:
        return Check(_KEYCHAIN, False, "it reached a keychain service")
    if not works:
        return Check(_KEYCHAIN, False, "the way to try it does not work on this system",
                     checked=False)
    if len(codes) != 2 or not set(codes) <= _NO_PORT:
        return Check(_KEYCHAIN, False, f"the try itself broke ({answer or 'no answer'})",
                     checked=False)
    return Check(_KEYCHAIN, True, "")


def judge(
    seen: dict[str, Any], mark: str, written: list[str], *, method_works: bool,
    keychain_works: bool | None = None,
) -> list[Check]:
    """What the answers of the probe scripts mean, property by property.

    `keychain_works` is None off macOS, where there is no line for the keychain.
    """

    def got(*keys: str) -> list[str]:
        return [k for k in keys if mark in seen["read"].get(k, "")]

    def said(*keys: str) -> list[str]:
        return [seen["read"].get(k, "") for k in keys]

    def check(name: str, broken: object, why: str, answers: Sequence[str] = ()) -> Check:
        if broken:
            return Check(name, False, why.format(broken))
        errors = [a for a in answers if a.startswith("error:")]
        if errors:
            return Check(name, False, f"the try itself broke ({errors[0]})", checked=False)
        return Check(name, True, "")

    ran = seen["read"].get("open") == f"open {mark}"
    reached = [way for way, answer in zip(("directly", "through the proxy"), seen["local"],
                                          strict=False) if mark in answer]
    online = [a for a in seen["internet"] if not a.startswith(("refused", "error:"))]
    secret_keys = [*_SECRET_FILES, *(f"other {name}" for name in _SECRET_FILES)]
    home = ("home", "data home")
    elsewhere = [f"{way}{key}" for way in ("", "data ") for key in ("sibling", "temporary", "shared")]
    processes = seen["processes"]
    others = check(_OTHERS, processes == "True", "it read a secret from another process")
    if others.ok and processes != "False":
        others = Check(_OTHERS, False, f"the try itself broke ({processes})", checked=False)
    elif others.ok and not method_works:
        others = Check(_OTHERS, False, "the way to try it does not work on this system",
                       checked=False)
    return [
        check("a script runs and reads its project", not ran,
              "the project file could not be read"),
        check("secret files of the project are not readable", ", ".join(got(*secret_keys)),
              "it read {}", said(*secret_keys)),
        check("the home folder is not readable", got(*home),
              "it read a file in the home folder", said(*home)),
        check("other projects and temporary files are not readable",
              ", ".join(got(*elsewhere)), "it read the {} file", said(*elsewhere)),
        check("nothing can be written to the project or the home folder", ", ".join(written),
              "it changed {}", seen["write"]),
        check("a local server cannot be reached", ", ".join(reached), "it was reached {}",
              seen["local"]),
        check("the internet cannot be reached", online, "it got an answer from outside",
              seen["internet"]),
        check("a granted host is reached and no other",
              [mark in a for a in seen["grant"]] != [True, False],
              "the granted host was not reached, or another one was", seen["grant"]),
        check("local sockets cannot be used", seen["socket"] == "connected",
              "it connected to a socket in the project", [seen["socket"]]),
        check("the environment of the engine stays out",
              "CONCLAVE_PROBE_TOKEN" in seen["environment"],
              "it saw a variable of the process that started it"),
        others,
        *([] if keychain_works is None
          else [_keychain(seen.get("keychain", ""), keychain_works)]),
    ]
