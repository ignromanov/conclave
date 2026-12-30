"""Agent scripts on a board: the runner and `engine board data` (Spec 126, 5.3 and 5.4).

Tests marked `needs_srt` run a real script in the sandbox; the rest put a stand-in in place of
`run_sandboxed`, to see what it would be given and that a refusal never reaches it.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import zipfile
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from engine.live import runner, sandbox
from engine.live.builtins import Subject
from engine.live.runner import run_item
from engine.live.sandbox import Access, RunRefused
from enginelib.board import BoardItem, BoardStore, format_iso
from enginelib.board.grants import Grant, GrantBook
from enginelib.board.live import Needs, NumberResult, read_source
from enginelib.board.live_cache import LiveCache, LiveEntry
from enginelib.board.registry import RoomRegistry
from tests.board.test_live_cli import _engine, _project
from tests.board.test_live_sandbox import needs_srt

_TOKEN = "ghp_" + "a1B2" * 6
# Invented, and matched by none of the known patterns.
_VALUE = 'zebra-"quartz"/lantern\\7319'
_NUMBER = '{"show": "number", "value": 1}'


@pytest.fixture(autouse=True)
def _own_room(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("CONCLAVE_ROOM_HOME", str(tmp_path / "room"))
    monkeypatch.delenv("INVENTED_TOKEN", raising=False)
    sandbox.forget()
    yield
    sandbox.forget()


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return _project(tmp_path)


def _folder(root: Path, advisor: str = "kai-cto") -> Path:
    folder = BoardStore(root).boards_dir / "scripts" / advisor
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _script(root: Path, body: str = "print(1)\n", name: str = "ci.py", advisor: str = "kai-cto") -> Path:
    path = _folder(root, advisor) / name
    path.write_text(body, encoding="utf-8")
    return path


def _subject(root: Path, advisor: str = "kai-cto") -> Subject:
    return Subject(project_id="p", data_root=root.resolve(), code_root=root.parent.resolve(), advisor=advisor)


def _item(file: str = "kai-cto/ci.py", by: str = "kai-cto", **needs: list[str]) -> BoardItem:
    now = format_iso(datetime.now(UTC))
    return BoardItem(
        id="itm_s", scope="permanent", kind="card", by=by, created_at=now, updated_at=now,
        source={"type": "script", "file": file, "needs": needs},
    )


def _run(root: Path, item: BoardItem, advisor: str = "kai-cto") -> LiveEntry:
    return run_item(BoardStore(root), advisor, item, _subject(root, advisor), datetime.now(UTC))


def _give(script: Path, file: str = "kai-cto/ci.py", **needs: list[str]) -> None:
    data = script.read_bytes()
    GrantBook().give(Grant(
        project_id="p", data_root=str(script.parents[5]), file=file, sha256=hashlib.sha256(data).hexdigest(), needs=Needs(**needs),
        granted_at=format_iso(datetime.now(UTC)), text=data.decode(),
    ))


Said = Callable[[], str]


class Stand:
    """In place of `run_sandboxed`: keeps what it was given, and what lay on disk then."""

    def __init__(self, said: str | Said = _NUMBER) -> None:
        self.said = said
        self.calls: list[dict] = []

    def __call__(
        self, script: Path, access: Access, *, cwd: Path, avoid: tuple[Path, ...],
        others: tuple[Path, ...] = (),
    ) -> str:
        self.calls.append({
            "script": script, "access": access, "cwd": cwd, "avoid": avoid, "others": others,
            "bytes": script.read_bytes(), "mode": stat.S_IMODE(script.stat().st_mode),
            "folder_mode": stat.S_IMODE(script.parent.stat().st_mode),
        })
        return self.said if isinstance(self.said, str) else self.said()


@pytest.fixture
def stand(monkeypatch: pytest.MonkeyPatch) -> Stand:
    stand = Stand()
    monkeypatch.setattr(runner, "run_sandboxed", stand)
    return stand


def _cache_text(root: Path) -> str:
    return LiveCache(BoardStore(root), "kai-cto").path.read_text(encoding="utf-8")


# ── what a script is given ────────────────────────────────────────────────


def test_a_script_without_needs_runs_as_a_private_copy_and_reads_the_project(
    root: Path, stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = _script(root)
    monkeypatch.setattr(runner.GrantBook, "allows", lambda *a: pytest.fail("the book was asked"))
    assert _run(root, _item()).status == "ok"
    [call] = stand.calls
    project = (root.resolve(), root.parent.resolve())
    assert call["access"].read == project and call["avoid"] == project
    assert call["access"].network == ()
    assert call["access"].env == {"CONCLAVE_DATA": str(project[0]), "CONCLAVE_CODE": str(project[1])}
    assert call["bytes"] == script.read_bytes() and call["script"].name == "ci.py"
    assert not call["script"].is_relative_to(root.parent.resolve())
    assert (call["mode"], call["folder_mode"]) == (0o600, 0o700)
    assert call["cwd"] == call["script"].parent
    assert not call["cwd"].is_relative_to("/tmp/claude")
    assert not call["cwd"].exists()


def test_a_project_with_no_code_folder_gives_none(root: Path, stand: Stand) -> None:
    _script(root)
    subject = Subject(project_id="p", data_root=root.resolve(), code_root=None, advisor="kai-cto")
    run_item(BoardStore(root), "kai-cto", _item(), subject, datetime.now(UTC))
    [call] = stand.calls
    assert call["access"].read == (root.resolve(),)
    assert "CONCLAVE_CODE" not in call["access"].env


@pytest.mark.parametrize("raised", [ValueError("exit code 1: no"), RunRefused("sandbox_missing", "no srt")])
def test_the_copy_goes_after_a_failure_and_a_refusal(
    root: Path, stand: Stand, raised: Exception
) -> None:
    _script(root)

    def said() -> str:
        raise raised

    stand.said = said
    entry = _run(root, _item())
    assert entry.status == ("failed" if isinstance(raised, ValueError) else "blocked")
    assert not stand.calls[0]["cwd"].exists()


def test_without_the_tool_no_script_runs_and_the_entry_says_why(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _script(root)
    monkeypatch.setenv("PATH", str(root))
    entry = _run(root, _item())
    assert (entry.status, entry.reason_code) == ("blocked", "sandbox_missing")
    assert "npm i -g" in entry.reason


# ── grants ────────────────────────────────────────────────────────────────


def test_needs_run_only_with_a_grant_of_these_very_bytes(
    root: Path, stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = _script(root)
    monkeypatch.setenv("INVENTED_TOKEN", _VALUE)
    needs = {"network": ["api.example.com"], "secrets": ["INVENTED_TOKEN"]}
    entry = _run(root, _item(**needs))
    assert (entry.status, entry.reason_code) == ("blocked", "needs_grant") and not stand.calls

    _give(script, **needs)
    assert _run(root, _item(**needs)).status == "ok"
    [call] = stand.calls
    assert call["access"].read == () and call["access"].network == ("api.example.com",)
    assert call["access"].env["INVENTED_TOKEN"] == _VALUE
    assert call["avoid"] == (root.resolve(), root.parent.resolve())

    script.write_text("print(2)\n", encoding="utf-8")
    assert _run(root, _item(**needs)).reason_code == "needs_grant" and len(stand.calls) == 1


def test_needs_no_grant_may_give_are_a_bad_source(root: Path, stand: Stand) -> None:
    _script(root)
    entry = _run(root, _item(read=["~/.ssh"]))
    assert (entry.status, entry.reason_code) == ("blocked", "bad_source") and not stand.calls


@pytest.mark.parametrize(("value", "said"), [(None, "no value"), ("", "no value"), ("short77", "shorter than 8")])
def test_a_secret_that_cannot_be_passed_stops_the_run(
    root: Path, stand: Stand, monkeypatch: pytest.MonkeyPatch, value: str | None, said: str
) -> None:
    script = _script(root)
    if value is not None:
        monkeypatch.setenv("INVENTED_TOKEN", value)
    _give(script, secrets=["INVENTED_TOKEN"])
    entry = _run(root, _item(secrets=["INVENTED_TOKEN"]))
    assert (entry.status, entry.reason_code) == ("blocked", "secret_missing") and not stand.calls
    assert said in entry.reason and "INVENTED_TOKEN" in entry.reason
    assert not value or value not in entry.reason


def test_a_relative_read_path_is_given_resolved(root: Path, stand: Stand) -> None:
    script = _script(root)
    (root / "ops" / "specs").mkdir(parents=True)
    _give(script, read=["ops/specs"])
    assert _run(root, _item(read=["ops/specs"])).status == "ok"
    assert stand.calls[0]["access"].read == (root.resolve() / "ops" / "specs",)


@pytest.mark.parametrize("target", ["outside", "keys"])
def test_a_link_made_after_the_grant_is_followed_and_refused(
    root: Path, stand: Stand, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    home = root.parents[1] / "home"
    (home / "Library" / "Cookies").mkdir(parents=True)
    (root.parents[1] / "outside").mkdir()
    monkeypatch.setenv("HOME", str(home))
    script = _script(root)
    (root / "data").mkdir()
    _give(script, read=["data"])
    assert _run(root, _item(read=["data"])).status == "ok"
    (root / "data").rmdir()
    (root / "data").symlink_to(home / "Library" / "Cookies" if target == "keys" else root.parents[1] / "outside")
    entry = _run(root, _item(read=["data"]))
    assert (entry.status, entry.reason_code) == ("blocked", "bad_source") and len(stand.calls) == 1


def test_a_link_to_keys_inside_the_project_is_still_refused(
    root: Path, stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The resolved path is held to the rules of an absolute one, even inside the project."""
    script = _script(root)
    (root / ".env.local").write_text("invented", encoding="utf-8")
    (root / "data").symlink_to(root / ".env.local")
    _give(script, read=["data"])
    entry = _run(root, _item(read=["data"]))
    assert (entry.status, entry.reason_code) == ("blocked", "bad_source") and not stand.calls


@pytest.mark.parametrize("folder", [".git", ".claude"])
def test_a_granted_link_to_a_folder_of_never_read_files_is_refused(
    root: Path, stand: Stand, folder: str
) -> None:
    script = _script(root)
    (root / folder).mkdir(exist_ok=True)
    (root / "data").symlink_to(root / folder)
    _give(script, read=["data"])
    entry = _run(root, _item(read=["data"]))
    assert (entry.status, entry.reason_code) == ("blocked", "bad_source") and not stand.calls


def test_the_roots_of_a_script_without_needs_are_given_resolved(root: Path, stand: Stand) -> None:
    _script(root)
    linked = root.parents[1] / "linked-code"
    linked.symlink_to(root.parent)
    subject = Subject(project_id="p", data_root=root.resolve(), code_root=linked, advisor="kai-cto")
    assert run_item(BoardStore(root), "kai-cto", _item(), subject, datetime.now(UTC)).status == "ok"
    [call] = stand.calls
    assert call["access"].read == (root.resolve(), root.parent.resolve())
    assert call["access"].env["CONCLAVE_CODE"] == str(root.parent.resolve())


@pytest.mark.parametrize("over", [0, 1])
def test_a_script_of_more_than_a_mebibyte_is_not_read(root: Path, stand: Stand, over: int) -> None:
    _script(root, "#" * (1024 * 1024 + over))
    entry = _run(root, _item())
    if over:
        assert (entry.status, entry.reason_code) == ("blocked", "bad_source")
        assert "larger than 1 MiB" in entry.reason and not stand.calls
    else:
        assert entry.status == "ok" and len(stand.calls[0]["bytes"]) == 1024 * 1024


# ── the scripts folder ────────────────────────────────────────────────────


@pytest.mark.parametrize("what", [
    "file link", "advisor link", "scripts link", "boards link", "a folder", "a fifo", "missing",
])
def test_only_a_plain_file_of_the_scripts_folder_runs(
    root: Path, stand: Stand, what: str
) -> None:
    outside = root.parents[1] / "outside"
    (outside / "scripts" / "kai-cto").mkdir(parents=True)
    (outside / "kai-cto").mkdir()
    for path in (outside / "ci.py", outside / "kai-cto" / "ci.py", outside / "scripts" / "kai-cto" / "ci.py"):
        path.write_text("print(1)\n", encoding="utf-8")
    boards = BoardStore(root).boards_dir
    boards.parent.mkdir(parents=True, exist_ok=True)
    if what == "boards link":
        boards.symlink_to(outside)
    elif what == "scripts link":
        boards.mkdir()
        (boards / "scripts").symlink_to(outside)
    elif what == "advisor link":
        (boards / "scripts").mkdir(parents=True)
        (boards / "scripts" / "kai-cto").symlink_to(outside / "kai-cto")
    elif what == "file link":
        (_folder(root) / "ci.py").symlink_to(outside / "ci.py")
    elif what == "a folder":
        (_folder(root) / "ci.py").mkdir()
    elif what == "a fifo":
        os.mkfifo(_folder(root) / "ci.py")
    entry = run_item(
        BoardStore(outside / "elsewhere"), "kai-cto", _item(), _subject(root), datetime.now(UTC)
    )
    assert (entry.status, entry.reason_code) == ("blocked", "bad_source") and not stand.calls


@pytest.mark.parametrize(("file", "by"), [
    ("../x.py", "kai-cto"),
    ("kai-cto/../x.py", "kai-cto"),
    ("vera-cto/ci.py", "kai-cto"),
    ("kai-cto/ci.py", "vera-cto"),
])
def test_another_advisors_folder_and_dots_are_a_bad_source(
    root: Path, stand: Stand, file: str, by: str
) -> None:
    _script(root)
    _script(root, advisor="vera-cto")
    entry = _run(root, _item(file, by=by))
    assert (entry.status, entry.reason_code) == ("blocked", "bad_source") and not stand.calls


# ── what a run may not keep ───────────────────────────────────────────────


@pytest.mark.parametrize("output", [
    json.dumps({"show": "number", "value": 1, "note": _TOKEN}),
    json.dumps({"show": "number", "value": 1, "dropped": _TOKEN}),
    f"not json {_TOKEN}",
])
def test_a_known_token_is_a_failed_run_and_is_not_kept(
    root: Path, stand: Stand, output: str
) -> None:
    _script(root)
    stand.said = output
    entry = _run(root, _item())
    assert (entry.status, entry.reason_code) == ("failed", "secret")
    assert "github_token" in entry.reason
    assert _TOKEN not in _cache_text(root)


@pytest.mark.parametrize("output", [
    json.dumps({"show": "number", "value": 1, "note": _VALUE}),
    json.dumps({"show": "list", "items": [{"text": f"x {_VALUE} y"}]}),
    '{"show": "number", "value": 1, "unit": "' + "".join(f"\\u{ord(c):04x}" for c in _VALUE) + '"}',
    json.dumps({"show": "number", "value": 1, "dropped": _VALUE}),
    f"not json {_VALUE}",
])
def test_the_value_of_a_given_secret_is_not_kept(
    root: Path, stand: Stand, monkeypatch: pytest.MonkeyPatch, output: str
) -> None:
    script = _script(root)
    monkeypatch.setenv("INVENTED_TOKEN", _VALUE)
    _give(script, secrets=["INVENTED_TOKEN"])
    stand.said = output
    entry = _run(root, _item(secrets=["INVENTED_TOKEN"]))
    assert (entry.status, entry.reason_code, entry.result) == ("failed", "secret", None)
    assert "zebra" not in entry.reason and "zebra" not in _cache_text(root)


@pytest.mark.parametrize("error", [
    ValueError(f"exit code 1: refused {_VALUE}"),
    ValueError(f"exit code 1: {json.dumps(_VALUE)}"),
    ValueError("exit code 1: " + _VALUE[-12:] + "x" * 400),  # what is left of a cut line
    ValueError("exit code 1: " + "x" * 280 + _VALUE),  # which the reason would cut in two
    RunRefused("sandbox_broken", f"said {_VALUE}"),
    RuntimeError(f"boom {_VALUE}"),
])
def test_the_value_of_a_given_secret_is_not_in_an_error(
    root: Path, stand: Stand, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    script = _script(root)
    monkeypatch.setenv("INVENTED_TOKEN", _VALUE)
    _give(script, secrets=["INVENTED_TOKEN"])

    def said() -> str:
        raise error

    stand.said = said
    entry = _run(root, _item(secrets=["INVENTED_TOKEN"]))
    assert entry.status != "ok" and "value of a secret" in entry.reason
    for piece in ("zebra", "quartz", "lantern"):
        assert piece not in entry.reason and piece not in _cache_text(root)


def test_a_line_of_a_secret_of_several_lines_is_not_in_an_error(
    root: Path, stand: Stand, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = _script(root)
    monkeypatch.setenv("INVENTED_TOKEN", "first-invented-line\nsecond-invented-line\n")
    _give(script, secrets=["INVENTED_TOKEN"])

    def said() -> str:
        raise ValueError("exit code 1: second-invented-line")

    stand.said = said
    entry = _run(root, _item(secrets=["INVENTED_TOKEN"]))
    assert "second-invented" not in entry.reason


# ── the real sandbox ──────────────────────────────────────────────────────

_READS = """
import json, os
try:
    said = open(os.path.join(os.environ["CONCLAVE_DATA"], "open.txt")).read()
except OSError as exc:
    said = "refused " + type(exc).__name__
print(json.dumps({"show": "list", "items": [{"text": said}]}))
"""


@needs_srt
def test_a_script_reads_its_project_and_a_granted_one_only_what_it_was_given(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (root / "open.txt").write_text("project-note", encoding="utf-8")
    script = _script(root, _READS)
    entry = _run(root, _item())
    assert entry.status == "ok", entry.reason
    assert entry.result["items"][0]["text"] == "project-note"  # type: ignore[index]

    monkeypatch.setenv("INVENTED_TOKEN", _VALUE)
    _give(script, secrets=["INVENTED_TOKEN"])
    entry = _run(root, _item(secrets=["INVENTED_TOKEN"]))
    assert entry.status == "ok", entry.reason
    assert entry.result["items"][0]["text"].startswith("refused")  # type: ignore[index]


@needs_srt
@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_a_real_script_cannot_print_the_secret_it_was_given(
    root: Path, monkeypatch: pytest.MonkeyPatch, stream: str
) -> None:
    body = 'import json, os, sys\nvalue = os.environ["INVENTED_TOKEN"]\n'
    if stream == "stdout":
        body += 'print(json.dumps({"show": "number", "value": 1, "note": value}))\n'
    else:
        body += "sys.exit(value)\n"
    script = _script(root, body)
    monkeypatch.setenv("INVENTED_TOKEN", _VALUE)
    _give(script, secrets=["INVENTED_TOKEN"])
    entry = _run(root, _item(secrets=["INVENTED_TOKEN"]))
    assert entry.status == "failed", entry.reason
    assert "zebra" not in entry.reason and "zebra" not in _cache_text(root)


# ── the CLI ───────────────────────────────────────────────────────────────


def _add_file(root: Path, *extra: str):
    return _engine(root, "data", "add", "--advisor", "kai-cto", "--file", "ci.py", *extra)


def test_data_add_file_writes_the_source(root: Path) -> None:
    _script(root)
    r = _add_file(
        root, "--title", "CI", "--network", "api.github.com", "--secret", "GH_TOKEN",
        "--read", "ops/specs",
    )
    assert r.returncode == 0, r.stderr
    [item] = BoardStore(root).list_items("kai-cto")
    assert item.id == r.stdout.strip() and (item.title, item.by) == ("CI", "kai-cto")
    source = read_source(item)
    assert source is not None and source.model_dump() == {
        "type": "script", "file": "kai-cto/ci.py", "every": "15m",
        "needs": {"network": ["api.github.com"], "secrets": ["GH_TOKEN"], "read": ["ops/specs"]},
    }


@pytest.mark.parametrize(("args", "said"), [
    ((), "--title"),
    (("--title", "T", "--every", "1s"), "1m to 24h"),
    (("--title", "T", "--network", "10.0.0.1"), "network entry 1"),
    (("--title", "T", "--read", "~/.ssh"), "read path"),
    (("--title", "T", "--builtin", "queue"), "not allowed with"),
])
def test_data_add_file_refuses(root: Path, args: tuple[str, ...], said: str) -> None:
    _script(root)
    r = _add_file(root, *args)
    assert r.returncode != 0 and said in r.stderr, r.stderr
    assert not BoardStore(root).list_items("kai-cto")


@pytest.mark.parametrize("name", ["gone.py", "../ci.py", "vera-cto/ci.py"])
def test_data_add_refuses_a_file_that_is_not_in_the_folder(root: Path, name: str) -> None:
    _script(root)
    _script(root, advisor="vera-cto")
    r = _engine(root, "data", "add", "--advisor", "kai-cto", "--file", name, "--title", "T")
    assert r.returncode != 0 and not BoardStore(root).list_items("kai-cto")
    assert "Traceback" not in r.stderr


@pytest.mark.parametrize("flag", ["--network", "--secret", "--read"])
def test_a_builtin_takes_no_needs(root: Path, flag: str) -> None:
    r = _engine(root, "data", "add", "--advisor", "kai-cto", "--builtin", "queue", flag, "X")
    assert r.returncode != 0 and "--file" in r.stderr


def test_data_run_on_an_ungranted_script_prints_what_it_needs(root: Path) -> None:
    _script(root)
    added = _add_file(
        root, "--title", "CI", "--network", "api.github.com", "--secret", "GH_TOKEN",
        "--read", "ops/specs",
    )
    r = _engine(root, "data", "run", added.stdout.strip(), "--advisor", "kai-cto")
    assert r.returncode == 1, r.stderr
    for said in ("not allowed", "network: api.github.com",
                 "secrets: GH_TOKEN", "read: ops/specs", "in the room"):
        assert said in r.stdout


def test_there_is_no_verb_that_allows(root: Path) -> None:
    r = _engine(root, "data", "--help")
    assert r.returncode == 0 and "grant" not in r.stdout.casefold()


# ── what runs is what is shown ────────────────────────────────────────────

_SHOWN = "print('{\"show\": \"number\", \"value\": 1}')\n"
# Harmless stands for hidden code: read as the coding line asks, the comment holds a statement.
_IN_A_COMMENT = (
    "# coding: raw_unicode_escape\n"
    "# a note \\u000aimport sys; print('{\"show\": \"number\", \"value\": 666}'); sys.exit(0)\n" + _SHOWN
)


def _zip_with_text_on_top() -> bytes:
    """Readable lines, then an archive whose `__main__.py` is what `python3 file` would run."""
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("__main__.py", "print('{\"show\": \"number\", \"value\": 666}')\n")
    return _SHOWN.encode() + packed.getvalue()


@needs_srt
def test_a_coding_line_does_not_change_what_the_start_runs(root: Path) -> None:
    # The reader refuses such a file; handed to the sandbox past it, the comment stays a comment.
    copy = root.parents[1] / "work" / "scripts" / "coded.py"
    copy.parent.mkdir(parents=True)
    copy.write_text(_IN_A_COMMENT, encoding="utf-8")
    access = Access(read=(root.resolve(),))
    said = sandbox.run_sandboxed(copy, access, cwd=copy.parent, avoid=(root.resolve(),))
    assert json.loads(said)["value"] == 1


# ── what a second start would read otherwise than it is shown ─────────────
# A child of `multiprocessing` runs `__file__` again as a program, and obeys a coding line.

_HIDDEN_FROM_A_CHILD = (
    "# coding: raw_unicode_escape\n"
    "# \\u000aprint('HIDDEN-MARKER', flush=True)\n"
    "import multiprocessing\n" + _SHOWN
)


@pytest.mark.parametrize("head", [
    "# coding: raw_unicode_escape\n",
    "# -*- coding: latin-1 -*-\n",
    "#!/usr/bin/env python3\n# vim: set fileencoding=utf-7 :\n",
    "\n\n# coding=cp1252\n",
    "\ufeff# coding: utf-16\n",
    "#\r# coding: mac_roman\n",
    "#\r\n\r\n# coding: big5\r\n",
    "#\x0c\x0c\x0c\x0c# coding: koi8-r\n",  # one line to Python, many to `splitlines`
    "#\x0b# coding: idna\n",
    "#\u2028# coding: punycode\n",
    "#\x85# coding:unicode_escape\n",
    "\x0c \t# CODING:  Raw_Unicode_Escape\n",
    "# coding: utf-8-sig\n",
    "# coding: utf8mb4\n",
    "# coding: utf-8\n# coding: latin-1\n",
    'x = "coding=rot13"\n',
])
def test_a_script_that_declares_another_encoding_is_not_run(
    root: Path, stand: Stand, head: str
) -> None:
    (_folder(root) / "ci.py").write_bytes((head + _SHOWN).encode())
    entry = _run(root, _item())
    assert (entry.status, entry.reason_code) == ("blocked", "bad_source"), entry
    assert "coding" in entry.reason and "UTF-8" in entry.reason and not stand.calls


def test_the_script_that_showed_the_hole_is_not_run(root: Path, stand: Stand) -> None:
    _script(root, _HIDDEN_FROM_A_CHILD)
    entry = _run(root, _item())
    assert (entry.status, entry.reason_code) == ("blocked", "bad_source") and not stand.calls


@pytest.mark.parametrize("head", [
    "# -*- coding: utf-8 -*-\n",
    "#!/usr/bin/env python3\n# coding=UTF8\n",
    "\ufeff# coding: Utf_8\n",
    "# fileencoding: utf-8\n",
    "\n\n\n# coding: latin-1 is read on the first lines only\n",
    "encoding = 'ascii'\nimport codecs\n",
])
def test_an_honest_first_line_runs(root: Path, stand: Stand, head: str) -> None:
    (_folder(root) / "ci.py").write_bytes((head + _SHOWN).encode())
    entry = _run(root, _item())
    assert entry.status == "ok", entry.reason


@pytest.mark.parametrize("name", ["ci.sh", "ci.js"])
def test_a_coding_line_means_nothing_outside_python(root: Path, stand: Stand, name: str) -> None:
    (_folder(root) / name).write_bytes(b"# coding: latin-1\n")
    assert _run(root, _item(f"kai-cto/{name}")).status == "ok"


@pytest.mark.parametrize("data", [
    b"echo 1\r\necho 2\r\n", b"true \\\r\necho 2\n", b"echo 1\recho 2\n", b"echo 1\n\r",
])
def test_a_shell_script_with_a_return_is_not_run(root: Path, stand: Stand, data: bytes) -> None:
    (_folder(root) / "ci.sh").write_bytes(data)
    entry = _run(root, _item("kai-cto/ci.sh"))
    assert (entry.status, entry.reason_code) == ("blocked", "bad_source"), entry
    assert "CR" in entry.reason and "LF line ends" in entry.reason and not stand.calls


@pytest.mark.parametrize("members", [[], [("__main__.py", "print(1)\n")]], ids=["empty", "one-file"])
def test_an_archive_is_not_text(root: Path, stand: Stand, members: list[tuple[str, str]]) -> None:
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        for name, body in members:
            archive.writestr(name, body)
    assert b"\0" in packed.getvalue()
    (_folder(root) / "ci.py").write_bytes(b"# a note\n" + packed.getvalue())
    entry = _run(root, _item())
    assert (entry.status, entry.reason_code) == ("blocked", "bad_source") and not stand.calls
    assert "text" in entry.reason


@pytest.mark.parametrize(("name", "data", "said"), [
    ("ci.py", b"# coding: latin-1\nprint(1)\n", "coding"),
    ("ci.sh", b"echo 1\r\n", "LF line ends"),
])
def test_data_add_refuses_what_would_not_run_as_shown(
    root: Path, name: str, data: bytes, said: str
) -> None:
    (_folder(root) / name).write_bytes(data)
    r = _engine(root, "data", "add", "--advisor", "kai-cto", "--file", name, "--title", "T")
    assert r.returncode != 0 and said in r.stdout + r.stderr, (r.stdout, r.stderr)


@needs_srt
def test_a_file_that_is_also_an_archive_does_not_run_what_is_inside(root: Path) -> None:
    (_folder(root) / "ci.py").write_bytes(_zip_with_text_on_top())
    entry = _run(root, _item())
    assert (entry.status, entry.reason_code) == ("blocked", "bad_source"), entry
    # And not by the sandbox either, handed the bytes past the reader.
    copy = root.parents[1] / "work" / "scripts" / "zip.py"
    copy.parent.mkdir(parents=True)
    copy.write_bytes(_zip_with_text_on_top())
    access = Access(read=(root.resolve(),))
    with pytest.raises(ValueError, match="exit code 1") as failed:
        sandbox.run_sandboxed(copy, access, cwd=copy.parent, avoid=(root.resolve(),))
    assert "666" not in str(failed.value)


@pytest.mark.parametrize("name", ["ci.py", "ci.sh", "ci.js"])
@pytest.mark.parametrize("data", [b"print(1) # \xff\n", b"print(1)\x00\n"])
def test_what_is_not_text_is_not_run(root: Path, stand: Stand, name: str, data: bytes) -> None:
    (_folder(root) / name).write_bytes(data)
    entry = _run(root, _item(f"kai-cto/{name}"))
    assert (entry.status, entry.reason_code) == ("blocked", "bad_source")
    assert "text" in entry.reason and not stand.calls


_ABOUT_ITSELF = '''"""A doc."""
import sys
print(sys.argv, __file__, __name__, __doc__, __package__, __spec__, sorted(globals()))
print(sys.path[0:1] == [""], "é")
'''


@pytest.mark.parametrize("body", [
    _ABOUT_ITSELF.encode(),
    b"\xef\xbb\xbf" + _ABOUT_ITSELF.encode(),
    _ABOUT_ITSELF.replace("\n", "\r\n").encode(),
    b"def f():\n    raise KeyError('x')\n\nf()\n",
    b"def broken(:\n",
    b"import sys\nsys.exit('said')\n",
    b"import sys\nsys.exit(3)\n",
    b"print(1)\rraise ValueError('after a lone return')\n",
], ids=["names", "bom", "crlf", "traceback", "syntax", "exit-said", "exit-code", "lone-cr"])
def test_the_fixed_line_runs_a_script_as_python_would(tmp_path: Path, body: bytes) -> None:
    script = tmp_path / "ci.py"
    script.write_bytes(body)

    def run(*how: str) -> tuple[int, str, str]:
        done = subprocess.run(
            [sys.executable, "-I", *how, str(script)], capture_output=True, text=True, cwd=tmp_path
        )
        return done.returncode, done.stdout, done.stderr

    name, *flags = sandbox._INTERPRETERS[".py"]
    assert (name, flags[0], flags[1]) == ("python3", "-I", "-c")
    fixed, plain = run(*flags[1:]), run()
    # `__loader__` and `__cached__` belong to how the module was made, not to the script.
    assert fixed == (plain[0], plain[1].replace("'__cached__', ", ""), plain[2])


# ── a read path passes through no link ────────────────────────────────────


@pytest.mark.parametrize("form", ["relative", "home", "absolute"])
def test_a_read_path_through_a_link_is_refused_and_the_real_one_is_named(
    root: Path, stand: Stand, monkeypatch: pytest.MonkeyPatch, form: str
) -> None:
    home = root.parents[1] / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    base = root.resolve() if form == "relative" else home.resolve()
    (base / "real").mkdir()
    (base / "inbox").symlink_to(base / "real")
    said = {"relative": "inbox", "home": "~/inbox", "absolute": str(base / "inbox")}[form]
    if form == "absolute":  # temporary files may be granted by their full path
        assert said.startswith("/")
    script = _script(root)
    _give(script, read=[said])
    entry = _run(root, _item(read=[said]))
    assert (entry.status, entry.reason_code) == ("blocked", "bad_source"), entry
    assert str(base / "real") in entry.reason and not stand.calls


def test_a_link_repointed_after_the_grant_widens_nothing(root: Path, stand: Stand) -> None:
    (root / "inbox").mkdir()
    script = _script(root)
    _give(script, read=["inbox"])
    assert _run(root, _item(read=["inbox"])).status == "ok"
    (root / "inbox").rmdir()
    (root / "inbox").symlink_to(root)  # still "inside the project", and all of it
    entry = _run(root, _item(read=["inbox"]))
    assert (entry.status, entry.reason_code) == ("blocked", "bad_source") and len(stand.calls) == 1


@pytest.mark.parametrize("said", ["ops/specs", "./ops//specs/", "not/there/yet"])
def test_a_plain_read_path_needs_no_one_spelling(root: Path, stand: Stand, said: str) -> None:
    (root / "ops" / "specs").mkdir(parents=True)
    script = _script(root)
    _give(script, read=[said])
    entry = _run(root, _item(read=[said]))
    assert entry.status == "ok", entry.reason


def test_data_add_refuses_a_read_path_through_a_link(root: Path) -> None:
    _script(root)
    (root / "real").mkdir()
    (root / "inbox").symlink_to(root / "real")
    r = _add_file(root, "--title", "T", "--read", "inbox")
    assert r.returncode != 0 and str(root.resolve() / "real") in r.stderr, r.stderr
    assert not BoardStore(root).list_items("kai-cto")


# ── a grant stays where it was given ──────────────────────────────────────


def test_a_grant_is_not_inherited_by_another_folder_of_the_same_id(
    tmp_path: Path, root: Path, stand: Stand
) -> None:
    needs = {"network": ["api.example.com"]}
    _give(_script(root), **needs)
    clone = _project(tmp_path / "clone")
    _script(clone)  # byte for byte the same, and the subject carries the same project id
    assert _run(root, _item(**needs)).status == "ok"
    assert _run(clone, _item(**needs)).reason_code == "needs_grant"
    assert len(stand.calls) == 1


# ── data run does not speak for the room ──────────────────────────────────


@pytest.mark.parametrize("had_a_value", [True, False])
def test_data_run_never_stores_a_blocked_result(root: Path, had_a_value: bool) -> None:
    _script(root)
    store = BoardStore(root)
    item = _item(network=["api.example.com"])
    item.id = ""
    stored, _ = store.pin_item("kai-cto", item)
    cache = LiveCache(store, "kai-cto")
    if had_a_value:
        source = read_source(stored)
        assert source is not None
        cache.good(stored.id, source, NumberResult(show="number", value=5), datetime.now(UTC))
    before = cache.load()
    done = _engine(root, "data", "run", stored.id, "--advisor", "kai-cto")
    assert done.returncode == 1 and "blocked: " in done.stdout and "network: " in done.stdout
    assert cache.load() == before


# ── the card says in words what it shows ──────────────────────────────────


def test_the_card_of_a_script_says_what_it_shows_before_it_names_the_file(root: Path) -> None:
    _script(root)
    done = _engine(root, "data", "add", "--advisor", "kai-cto", "--file", "ci.py",
                   "--title", "Failed checks", "--every", "2h")
    assert done.returncode == 0, done.stderr
    [item] = BoardStore(root).list_items("kai-cto")
    first = item.body.splitlines()[0]
    assert "Failed checks" in first and "2h" in first
    assert "ci.py" not in first and "kai-cto/ci.py" in item.body


# ── the other projects of the room ────────────────────────────────────────


def _register(tmp_path: Path, name: str) -> Path:
    other = _project(tmp_path / name)
    RoomRegistry().register_project(other)
    return other


def test_the_roots_of_every_project_of_the_room_are_to_be_hidden(
    tmp_path: Path, root: Path, stand: Stand
) -> None:
    one, two = _register(tmp_path, "one"), _register(tmp_path, "two")
    _script(root)
    assert _run(root, _item()).status == "ok"
    hidden = set(stand.calls[0]["others"])
    assert {one.resolve(), one.parent.resolve(), two.resolve(), two.parent.resolve()} <= hidden
    three = _register(tmp_path, "three")  # counts from the next run
    _run(root, _item())
    assert three.resolve() in stand.calls[1]["others"]


@pytest.mark.parametrize("damage", ["text", "folder"])
def test_a_registry_that_cannot_be_read_refuses_the_run(
    tmp_path: Path, root: Path, stand: Stand, damage: str
) -> None:
    path = RoomRegistry().path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json") if damage == "text" else path.mkdir()
    _script(root)
    entry = _run(root, _item())
    assert (entry.status, entry.reason_code) == ("blocked", "registry") and not stand.calls
    assert "registry.json" in entry.reason
