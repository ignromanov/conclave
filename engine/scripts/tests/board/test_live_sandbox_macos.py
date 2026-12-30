"""The start of a run on macOS: `srt`'s library with three rules more (Spec 126, 5.3).

Linux cannot run Seatbelt. What can be done here is to let the installed package build the macOS
command, with node told that it is on a Mac, and to catch it where it would be started.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from engine.live import sandbox, sandbox_probe
from engine.live.runner import RunRefused
from engine.live.sandbox import Access, build_settings, run_sandboxed

LAUNCHER = Path(sandbox.__file__).with_name("srt_macos.mjs")
RULES = ('(deny sysctl-read (sysctl-name-prefix "kern.procargs"))\n'
         "(deny process-info* (target others))\n"
         '(deny mach-lookup (global-name "com.apple.SecurityServer")'
         ' (global-name "com.apple.securityd.xpc"))')
_LAUNCH = sandbox._launch  # before any stand-in replaces it

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
needs_srt = pytest.mark.skipif(shutil.which("srt") is None, reason="srt is not installed")

# Loaded before the launcher: node says it is on a Mac, and the command that would go to
# sandbox-exec is written down and not run.
_CATCH = """
import cp from 'node:child_process';
import fs from 'node:fs';
import { syncBuiltinESMExports } from 'node:module';
Object.defineProperty(process, 'platform', { value: 'darwin' });
const real = cp.spawn;
cp.spawn = (program, args, options) => {
  if (program !== 'env') return real(program, args, options);
  fs.writeFileSync(process.env.CAUGHT, JSON.stringify([program, ...args]));
  return real('true', [], options);
};
syncBuiltinESMExports();
"""


@pytest.fixture(autouse=True)
def _forget_the_probe() -> Iterator[None]:
    sandbox.forget()
    yield
    sandbox.forget()


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def launch(
    tmp_path: Path, package: Path, settings: Path, args: list[str], **env: str
) -> tuple[subprocess.CompletedProcess[str], list[str] | None]:
    """The launcher as the engine starts it, and the command it would have started."""
    catch = write(tmp_path / "catch.mjs", _CATCH)
    caught = tmp_path / "caught.json"
    caught.unlink(missing_ok=True)
    done = subprocess.run(
        [str(shutil.which("node")), "--import", catch.as_uri(), str(LAUNCHER), str(package),
         "--settings", str(settings), "--", *args],
        env={**sandbox._clean_env({}), "CAUGHT": str(caught), **env},
        cwd=tmp_path, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL,
    )
    return done, json.loads(caught.read_text()) if caught.exists() else None


# ── the real package ──────────────────────────────────────────────────────


@needs_srt
@pytest.mark.parametrize("name", [
    "plain", "with some spaces", "an owner's data", "проект Žluť 数据",
    "' /usr/bin/sandbox-exec -p '(version 1)(allow default)",
])
@pytest.mark.parametrize("network", [(), ("api.example.com",)], ids=["offline", "a host"])
def test_the_profile_of_the_package_gets_the_rules_last(
    tmp_path: Path, name: str, network: tuple[str, ...]
) -> None:
    project = tmp_path / name.replace("/", "_")
    script = write(project / "s.sh", "echo never\n")
    package = sandbox._srt_home(Path(str(shutil.which("srt"))))
    interpreter = Path(str(shutil.which("bash"))).resolve()
    settings = write(tmp_path / "settings.json", json.dumps(build_settings(
        Access(read=(project,), network=network), script, package, interpreter)))
    args = ["/bin/sh", "-c", 'echo "$1"', "run", str(script)]
    done, caught = launch(tmp_path, package, settings, args)
    assert done.returncode == 0 and caught is not None, done.stderr
    at = caught.index("/usr/bin/sandbox-exec")
    profile = caught[at + 2]
    assert caught[at + 1] == "-p" and caught[at + 4] == "-c"
    assert profile.startswith("(version 1)\n(deny default ")
    assert json.dumps(str(project.resolve()), ensure_ascii=False) in profile
    assert profile.endswith("\n" + RULES) and profile.count(RULES) == 1
    for line in RULES.split("\n"):
        assert profile.split("\n").count(line) == 1
    for allow in ("(allow process-info", "(allow sysctl-read", "(allow mach-lookup"):
        assert 0 <= profile.rindex(allow) < profile.index(RULES)
    if network:
        assert "(allow network-outbound (remote ip" in profile
    # The script and its folder stay one argument of the shell inside, whatever their names.
    assert str(script).replace("'", "'\"'\"'") in caught[at + 5]


# Runs the command without its sandbox-exec, to see what the launcher does around it.
_THROUGH = """
import cp from 'node:child_process';
import { syncBuiltinESMExports } from 'node:module';
Object.defineProperty(process, 'platform', { value: 'darwin' });
const real = cp.spawn;
cp.spawn = (program, args, options) => {
  const at = args.indexOf('/usr/bin/sandbox-exec');
  return real(program, at < 0 ? args : [...args.slice(0, at), ...args.slice(at + 3)], options);
};
syncBuiltinESMExports();
"""


@needs_srt
@pytest.mark.parametrize("end", ["by itself", "on TERM"])
def test_the_launcher_does_what_the_command_does(tmp_path: Path, end: str) -> None:
    """stdin, output, exit status and the environment pass; TERM reaches the command."""
    through = write(tmp_path / "through.mjs", _THROUGH)
    package = sandbox._srt_home(Path(str(shutil.which("srt"))))
    script = write(tmp_path / "s.sh", "")
    settings = write(tmp_path / "settings.json", json.dumps(build_settings(
        Access(read=()), script, package, Path(str(shutil.which("bash"))).resolve())))
    body = 'read -r line; echo "$line $GIVEN"; echo aside >&2; '
    body += "exit 7" if end == "by itself" else "exec sleep 6141"
    proc = subprocess.Popen(
        [str(shutil.which("node")), "--import", through.as_uri(), str(LAUNCHER), str(package),
         "--settings", str(settings), "--", "/bin/sh", "-c", body],
        env={**sandbox._clean_env({}), "GIVEN": "given"}, cwd=tmp_path, text=True,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        start_new_session=True,
    )
    try:
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write("the mark\n")
        proc.stdin.close()
        proc.stdin = None
        first = proc.stdout.readline()
        if end == "on TERM":
            proc.terminate()  # the launcher only: it has to pass the signal on
        out, err = proc.communicate(timeout=15)  # ends only once the command has
    finally:
        sandbox._kill_group(proc)
    assert first + out == "the mark given\n"
    assert "aside" in err
    assert proc.returncode == (7 if end == "by itself" else 0)  # 0 on TERM, as cli.js says


# ── a command that is not what was expected ───────────────────────────────

_QUOTE = r"""
export const quote = (args) => args.map((a) => /^[A-Za-z0-9_./:@+,-][A-Za-z0-9_./:=@+,-]*$/
  .test(a) ? a : "'" + a.replace(/'/g, `'"'"'`) + "'").join(' ');
"""
_LOADER = """
export const loadConfig = () => ({ kind: process.env.KIND ?? 'ok', config: {},
  reason: process.env.REASON });
"""
# Answers with the words in SHAPE, quoted as the package quotes, or with the text in RAW.
_MANAGER = """
import { quote } from './utils/shell-quote.js';
export const SandboxManager = {
  initialize: async () => {},
  cleanupAfterCommand: () => {},
  wrapWithSandbox: async (command) => process.env.RAW
    ?? quote(JSON.parse(process.env.SHAPE).map((word) => word === 'COMMAND' ? command : word)),
};
"""
PROFILE = "(version 1)\n(deny default (with message \"tag\"))\n(allow process-exec)"
GOOD = ["env", "-u", "GONE", "A=b c", "/usr/bin/sandbox-exec", "-p", PROFILE, "/bin/bash",
        "-c", "COMMAND"]


def stand_in_package(tmp_path: Path, index: str = _MANAGER) -> Path:
    package = tmp_path / "package"
    write(package / "package.json", '{"type": "module"}')
    write(package / "dist" / "index.js", index)
    write(package / "dist" / "utils" / "shell-quote.js", _QUOTE)
    write(package / "dist" / "utils" / "config-loader.js", _LOADER)
    return package


def stand_in(
    tmp_path: Path, package: Path, **env: str
) -> tuple[subprocess.CompletedProcess[str], list[str] | None]:
    return launch(tmp_path, package, tmp_path / "s.json", ["echo", "it's"], **env)


def at(index: int, *words: str) -> list[str]:
    return [*GOOD[:index], *words, *GOOD[index + 1:]]


@needs_node
def test_the_stand_in_package_in_the_expected_shape_is_started(tmp_path: Path) -> None:
    done, caught = stand_in(tmp_path, stand_in_package(tmp_path), SHAPE=json.dumps(GOOD))
    assert done.returncode == 0, done.stderr
    assert caught == ["env", "-u", "GONE", "A=b c", "/usr/bin/sandbox-exec", "-p",
                      f"{PROFILE}\n{RULES}", "/bin/bash", "-c", "echo 'it'\"'\"'s'"]


@needs_node
@pytest.mark.parametrize("env", [
    {"RAW": "echo unwrapped"},
    {"RAW": ""},
    {"SHAPE": json.dumps(at(4, "/usr/bin/other"))},
    {"SHAPE": json.dumps(at(4, "/usr/bin/sandbox-exec", "-p", PROFILE, "/usr/bin/sandbox-exec"))},
    {"SHAPE": json.dumps([*GOOD, *GOOD[4:]])},
    {"SHAPE": json.dumps(at(0, "/usr/bin/env"))},
    {"SHAPE": json.dumps(at(5, "-f"))},
    {"SHAPE": json.dumps(at(6, "(version 1)\n(allow default)"))},
    {"SHAPE": json.dumps(at(9, "another command"))},
    {"RAW": f"env /usr/bin/sandbox-exec -p \"{PROFILE}\" /bin/bash -c x"},
    {"RAW": "env  /usr/bin/sandbox-exec"},
    {"SHAPE": json.dumps(GOOD), "KIND": "invalid"},
], ids=["not wrapped", "nothing", "no sandbox-exec", "sandbox-exec twice", "a second command",
        "another env", "another flag", "a profile that allows", "another command",
        "other quoting", "two spaces", "bad settings"])
def test_a_command_of_another_shape_starts_nothing(tmp_path: Path, env: dict[str, str]) -> None:
    done, caught = stand_in(tmp_path, stand_in_package(tmp_path), **env)
    assert done.returncode != 0 and caught is None
    assert "conclave-srt-refused: " in done.stderr


@needs_node
@pytest.mark.parametrize("index", ["export const Other = {};", "export const SandboxManager = {};",
                                   "this is not javascript"])
def test_a_package_that_exports_something_else_starts_nothing(
    tmp_path: Path, index: str
) -> None:
    done, caught = stand_in(tmp_path, stand_in_package(tmp_path, index), SHAPE=json.dumps(GOOD))
    assert done.returncode != 0 and caught is None
    assert "conclave-srt-refused: " in done.stderr


@needs_node
def test_a_long_reason_keeps_the_line_short(tmp_path: Path) -> None:
    """The engine keeps only the end of stderr: a long line would lose its prefix."""
    done, caught = stand_in(tmp_path, stand_in_package(tmp_path), KIND="invalid",
                            REASON="an invented reason " * 1000, SHAPE=json.dumps(GOOD))
    assert caught is None
    line = next(x for x in done.stderr.splitlines() if x.startswith("conclave-srt-refused: "))
    assert line.startswith("conclave-srt-refused: an invented reason ")
    assert len(line) == len("conclave-srt-refused: ") + 300


# ── the engine's side ─────────────────────────────────────────────────────


def package_with_srt(tmp_path: Path) -> Path:
    package = tmp_path / "lib" / "srt"
    write(package / "package.json", '{"name": "@anthropic-ai/sandbox-runtime"}')
    write(package / "dist" / "index.js", "")
    return write(package / "dist" / "cli.js", "")


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_only_darwin_starts_through_the_launcher(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, platform: str
) -> None:
    srt = package_with_srt(tmp_path)
    monkeypatch.setattr(sandbox.sys, "platform", platform)
    monkeypatch.setattr(sandbox, "_program", lambda name, avoid: f"/somewhere/{name}")
    assert LAUNCHER.is_file()
    expected = [str(srt)]
    if platform == "darwin":
        expected = ["/somewhere/node", str(LAUNCHER), str(srt.parent.parent)]
    assert _LAUNCH(srt, ()) == expected


@pytest.mark.parametrize("missing", ["node", "the package"])
def test_darwin_without_what_the_launcher_needs_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing: str
) -> None:
    srt = package_with_srt(tmp_path)
    if missing == "the package":
        srt = write(tmp_path / "bin" / "srt", "")
    monkeypatch.setattr(sandbox.sys, "platform", "darwin")
    monkeypatch.setattr(sandbox, "_program",
                        lambda name, avoid: None if missing == "node" else name)
    said = "cannot find node" if missing == "node" else "install it globally: npm i -g"
    with pytest.raises(RunRefused, match=said) as caught:
        _LAUNCH(srt, ())
    assert caught.value.code == "sandbox_broken"


@pytest.mark.parametrize("started", [False, True])
def test_a_launcher_that_refuses_refuses_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, started: bool
) -> None:
    """The line counts only while the script has not started: a script cannot fake it."""
    count = tmp_path / "starts"
    said = "echo 'conclave-srt-refused: an invented reason' >&2; exit 1"
    stand = write(tmp_path / "launcher.sh",
                  f"echo x >> '{count}'\nshift 3\n" + ('exec "$@"\n' if started else said))
    srt = write(tmp_path.parent / f"{tmp_path.name}-tool" / "srt",
                "#!/bin/sh\necho " + sandbox.SRT_VERSION + "\n")
    srt.chmod(0o755)
    monkeypatch.setenv("PATH", f"{srt.parent}:/usr/bin:/bin")
    monkeypatch.setattr(sandbox, "_launch", lambda srt, avoid: ["/bin/sh", str(stand)])
    monkeypatch.setattr(sandbox, "_trial", lambda *a: [sandbox.Check("all", True, "")])
    script = write(tmp_path / "s.sh", said)
    error = ValueError if started else RunRefused
    with pytest.raises(error, match="an invented reason") as caught:
        run_sandboxed(script, Access(read=()), cwd=tmp_path, avoid=())
    if not started:
        assert caught.value.code == "sandbox_broken"  # type: ignore[attr-defined]
    assert count.read_text() == "x\n"


# ── what the probe asks on macOS ──────────────────────────────────────────


@pytest.mark.parametrize("answering", [(49, 38), (38,), (49,), ()])
def test_both_ways_to_ask_for_an_environment_are_tried(
    monkeypatch: pytest.MonkeyPatch, answering: tuple[int, ...]
) -> None:
    """`KERN_PROCARGS2` and the older `KERN_PROCARGS` both give it."""
    import ctypes

    asked: list[int] = []

    class Kernel:
        def sysctl(self, name, parts, buffer, size, new, length) -> int:  # type: ignore[no-untyped-def]
            asked.append(name[1])
            if name[1] not in answering:
                return -1
            said = f"SECRET={name[1]};".encode()
            ctypes.memmove(buffer, said, len(said))
            size._obj.value = len(said)
            return 0

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(ctypes, "CDLL", lambda *a, **k: Kernel())
    if answering:
        seen = sandbox_probe.process_environment(1)
        assert seen == "".join(f"SECRET={n};" for n in (49, 38) if n in answering)
    else:
        with pytest.raises(OSError):
            sandbox_probe.process_environment(1)
    assert asked == [49, 38]


# ── the keychain, on macOS ────────────────────────────────────────────────

KEYCHAIN = "the keychain stays out"


def keychain_line(seen: object, *, works: bool | None) -> sandbox.Check | None:
    answers = {
        "read": {}, "write": [], "local": [], "internet": [], "grant": [], "socket": "",
        "environment": [], "processes": "False",
    }
    if seen is not None:
        answers["keychain"] = seen
    checks = sandbox_probe.judge(answers, "mark", [], method_works=True, keychain_works=works)
    return next((c for c in checks if c.name == KEYCHAIN), None)


def test_there_is_no_keychain_line_off_macos() -> None:
    assert keychain_line(None, works=None) is None


@pytest.mark.parametrize(("seen", "works", "ok", "checked"), [
    ("1100 1100", True, True, True),
    ("1102 1100", True, True, True),
    ("0 1100", True, False, True),
    ("1100 0", True, False, True),
    ("0 0", False, False, True),  # reached: a plain failure, whatever was seen outside
    ("1100 1100", False, False, False),  # the way to try it does not work outside
    ("1100 5", True, False, False),  # a code that is no refusal
    ("1100", True, False, False),
    ("error: AttributeError", True, False, False),
    ("refused: OSError", True, False, False),
    (None, True, False, False),
])
def test_only_a_refusal_keeps_the_keychain_out(
    seen: str | None, works: bool, ok: bool, checked: bool
) -> None:
    line = keychain_line(seen, works=works)
    assert line is not None
    assert (line.ok, line.checked) == (ok, checked)


@pytest.mark.parametrize("codes", [(0, 0), (1100, 1102)])
def test_the_keychain_services_are_looked_up_and_nothing_else(
    monkeypatch: pytest.MonkeyPatch, codes: tuple[int, int]
) -> None:
    import ctypes

    asked: list[tuple[int, bytes]] = []
    answers = list(codes)

    class Port(ctypes.c_uint):
        @classmethod
        def in_dll(cls, library: object, name: str) -> Port:
            assert name == "bootstrap_port"
            return cls(7)

    def look_up(bootstrap: Port, name: bytes, port: object) -> int:
        asked.append((bootstrap.value, name))
        return answers.pop(0)

    class Libc:
        bootstrap_look_up = staticmethod(look_up)

    monkeypatch.setattr(ctypes, "c_uint", Port)
    monkeypatch.setattr(ctypes, "CDLL", lambda *a, **k: Libc())
    assert sandbox_probe.keychain_lookup() == f"{codes[0]} {codes[1]}"
    assert asked == [(7, b"com.apple.SecurityServer"), (7, b"com.apple.securityd.xpc")]
    assert look_up.argtypes[1] is ctypes.c_char_p  # type: ignore[attr-defined]
    assert look_up.restype is ctypes.c_int  # type: ignore[attr-defined]
    answers.extend(codes)
    assert sandbox_probe.keychain_reachable() is (codes == (0, 0))


def test_the_probe_asks_for_the_keychain_on_macos_only() -> None:
    plan = {"read": {}, "write": [], "url": "http://127.0.0.1:9/", "socket": "/nonexistent",
            "holder": 1, "terces": "terces"}

    # There is no sandbox here: nothing may leave the machine or read another process.
    harmless = (
        "import os, socket, urllib.request\n"
        "def no(*a, **k): raise OSError('stubbed')\n"
        "class Opener: open = no\n"
        "socket.socket.connect = no\n"
        "urllib.request.build_opener = lambda *a: Opener()\n"
        "os.listdir = lambda *a: []\n"
    )

    def asked(prelude: str) -> dict[str, object]:
        done = subprocess.run(
            [sys.executable, "-c", harmless + prelude + sandbox_probe._PROBE],
            env={"PROBE_PLAN": json.dumps(plan)}, capture_output=True, text=True, timeout=30,
        )
        return json.loads(done.stdout)

    if sys.platform != "darwin":
        assert "keychain" not in asked("")
    # Without ctypes it cannot be tried, which is no refusal.
    broken = asked(
        "import sys, urllib.request\nsys.modules['ctypes'] = None\nsys.platform = 'darwin'\n"
    )
    assert broken["keychain"] == "error: ModuleNotFoundError"
