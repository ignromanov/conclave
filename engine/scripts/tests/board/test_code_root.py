"""Which folder may stand as a project's code root (Spec 126, 5.3).

A script with no needs is given that folder without a grant, so one that holds more than the
project counts as unknown, when it is recorded and again at every use.
"""
from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from engine.cmd.board_data import subject_for
from engine.live import runner
from engine.live.builtins import BUILTINS
from engine.live.runner import run_source
from engine.live.sandbox import Access
from enginelib.board import BoardItem, BoardStore, format_iso
from enginelib.board.live import ScriptSource
from enginelib.board.live_cache import LiveEntry
from enginelib.board.registry import RoomRegistry, code_root_of
from lifecycle import session_init
from tests.board.test_live_sandbox import needs_srt


@pytest.fixture(autouse=True)
def _own_room(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONCLAVE_ROOM_HOME", str(tmp_path / "room"))


def _data(root: Path, name: str = "Demo") -> Path:
    root.mkdir(parents=True)
    (root / "roster.yaml").write_text(f"project:\n  name: {name}\n", encoding="utf-8")
    return root.resolve()


def _wide(tmp_path: Path) -> tuple[Path, Path]:
    """The reproduction: a project and a folder beside it that the room never heard of."""
    wide = tmp_path / "wide"
    data = _data(wide / "projA" / ".conclave")
    (wide / "projB").mkdir()
    (wide / "projB" / "notes.txt").write_text("INVENTED-SIBLING-MARKER", encoding="utf-8")
    return wide.resolve(), data


def _recorded(wide: Path, data: Path) -> None:
    """A registry that already holds the wide folder, as an older engine left it."""
    registry = RoomRegistry()
    registry.register_project(data)
    stored = registry._load_unlocked()
    stored.projects[0].code_root = str(wide)
    registry._save_unlocked(stored)


def _access(data: Path, monkeypatch: pytest.MonkeyPatch) -> Access:
    """What a script with no needs would be run with."""
    script = data / "agent-memory" / "advisors" / "boards" / "scripts" / "kai-cto" / "s.py"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text("print(1)\n", encoding="utf-8")
    seen: list[Access] = []

    def stand_in(path: Path, access: Access, **kwargs: object) -> str:
        seen.append(access)
        return '{"show": "number", "value": 1}'

    monkeypatch.setattr(runner, "run_sandboxed", stand_in)
    now = format_iso(datetime.now(UTC))
    item = BoardItem(
        id="itm_s", scope="permanent", kind="card", by="kai-cto", created_at=now, updated_at=now,
        source={"type": "script", "file": "kai-cto/s.py", "needs": {}},
    )
    subject = subject_for(data, "kai-cto")
    entry: LiveEntry = runner.run_item(
        BoardStore(data), "kai-cto", item, subject, datetime.now(UTC)
    )
    assert entry.status == "ok", entry.reason
    return seen[0]


def test_a_session_opened_on_a_wider_folder_does_not_record_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wide, data = _wide(tmp_path)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(wide))
    session_init._sync_board_on_start("kai-cto", data, 0)

    [entry] = RoomRegistry().load().projects
    assert entry.code_root == str(wide / "projA")
    access = _access(data, monkeypatch)
    assert access.read == (data, wide / "projA")
    assert access.env["CONCLAVE_CODE"] == str(wide / "projA")


def test_a_refused_folder_does_not_replace_the_recorded_one(tmp_path: Path) -> None:
    code = (tmp_path / "widgets").resolve()
    data = _data(tmp_path / "widgets-data")
    (code / ".git").mkdir(parents=True)
    registry = RoomRegistry()
    registry.register_project(data, code_root=code)

    assert registry.register_project(data, code_root=Path.home()).code_root == str(code)


def test_a_wide_folder_already_in_the_registry_counts_as_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wide, data = _wide(tmp_path)
    _recorded(wide, data)

    assert code_root_of(data, str(wide)) is None
    subject = subject_for(data, "kai-cto")
    assert subject.code_root is None
    access = _access(data, monkeypatch)
    assert access.read == (data,)
    assert "CONCLAVE_CODE" not in access.env
    said = BUILTINS["audits"].run(subject, {})
    assert said.show == "absent"
    assert "not used" in said.reason and "direct child" not in said.reason
    assert str(wide) in said.reason


@pytest.mark.parametrize("where", ["home", "above home", "disk", "usr", "temporary"])
def test_a_home_system_or_temporary_folder_is_never_a_code_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    home = tmp_path / "users" / "someone"
    home.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    # DATA as a direct child, so only the folder itself can be what refuses it.
    code = {
        "home": home, "above home": home.parent, "disk": Path("/"), "usr": Path("/usr"),
        "temporary": Path("/tmp"),
    }[where]
    data = code / ".conclave"

    assert code_root_of(data) is None
    assert code_root_of(data, str(code)) is None


def test_a_folder_above_the_parent_of_the_data_is_not_a_code_root(tmp_path: Path) -> None:
    data = _data(tmp_path / "work" / "repo" / ".conclave")
    assert code_root_of(data, str(tmp_path / "work")) is None
    assert code_root_of(data, str(tmp_path / "work" / "repo")) == tmp_path / "work" / "repo"


def test_a_monorepo_counts_until_another_project_is_registered_in_it(tmp_path: Path) -> None:
    mono = tmp_path / "mono"
    data = _data(mono / ".conclave")
    registry = RoomRegistry()
    registry.register_project(data, code_root=mono)
    (mono / "packages" / "one").mkdir(parents=True)
    assert code_root_of(data, str(mono)) == mono

    other = registry.register_project(_data(mono / "packages" / "two" / ".conclave", "Two"))

    assert code_root_of(data, str(mono)) is None
    assert code_root_of(data) is None
    assert subject_for(data, "kai-cto").code_root is None
    # The inner project keeps its own folder.
    assert other.code_root == str((mono / "packages" / "two").resolve())


def test_a_folder_that_holds_the_code_of_another_project_is_not_a_code_root(
    tmp_path: Path,
) -> None:
    mono = tmp_path / "mono"
    data = _data(mono / ".conclave")
    theirs = mono / "vendor" / "tool"
    theirs.mkdir(parents=True)
    outside = _data(tmp_path / "out" / "tool-data", "Tool")
    (theirs / ".conclave").symlink_to(outside)
    assert code_root_of(data) == mono.resolve()

    RoomRegistry().register_project(outside, code_root=theirs)

    assert code_root_of(data) is None


def test_data_in_the_repository_is_a_code_root(tmp_path: Path) -> None:
    repo = tmp_path / "widgets"
    data = _data(repo / ".conclave")
    entry = RoomRegistry().register_project(data, code_root=repo)
    assert entry.code_root == str(repo.resolve())
    assert subject_for(data, "kai-cto").code_root == repo.resolve()


@pytest.mark.parametrize("linked", [".conclave", ".ai", ""])
def test_sibling_clones_are_a_code_root(tmp_path: Path, linked: str) -> None:
    data = _data(tmp_path / "clones" / "widgets-data")
    code = tmp_path / "clones" / "widgets"
    (code / ".git").mkdir(parents=True)
    if linked:
        (code / linked).symlink_to(data)
    entry = RoomRegistry().register_project(data, code_root=code)
    assert entry.code_root == str(code.resolve())
    assert subject_for(data, "kai-cto").code_root == code.resolve()


def test_a_linked_data_folder_counts_wherever_the_two_lie(tmp_path: Path) -> None:
    data = _data(tmp_path / "notes" / "widgets-data")
    code = tmp_path / "work" / "widgets"
    code.mkdir(parents=True)
    (code / ".conclave").symlink_to(data)
    assert code_root_of(data, str(code)) == code


@pytest.mark.parametrize("why", ["no repository", "has data of its own", "not beside it"])
def test_an_unrelated_folder_is_not_taken_for_the_sibling(tmp_path: Path, why: str) -> None:
    data = _data(tmp_path / "clones" / "widgets-data")
    code = tmp_path / ("apart" if why == "not beside it" else "clones") / "other"
    code.mkdir(parents=True)
    if why != "no repository":
        (code / ".git").mkdir()
    if why == "has data of its own":
        (code / ".conclave").mkdir()

    assert code_root_of(data, str(code)) is None
    assert RoomRegistry().register_project(data, code_root=code).code_root is None


def test_the_sibling_that_is_another_projects_code_is_not_taken(tmp_path: Path) -> None:
    mine = _data(tmp_path / "clones" / "widgets-data")
    theirs = _data(tmp_path / "clones" / "gadgets-data", "Gadgets")
    code = tmp_path / "clones" / "gadgets"
    (code / ".git").mkdir(parents=True)
    (code / ".conclave-data").symlink_to(theirs)
    registry = RoomRegistry()
    registry.register_project(theirs, code_root=code)

    assert registry.register_project(mine, code_root=code).code_root is None
    # Theirs keeps it.
    assert subject_for(theirs, "kai-cto").code_root == code.resolve()


def test_an_unreadable_registry_leaves_the_code_root_unknown(tmp_path: Path) -> None:
    data = _data(tmp_path / "widgets" / ".conclave")
    (tmp_path / "room").mkdir()
    (tmp_path / "room" / "registry.json").write_text("{", encoding="utf-8")
    assert code_root_of(data) is None


@needs_srt
@pytest.mark.parametrize("opened", ["wider", "home"])
def test_a_default_script_of_a_session_opened_wide_reads_no_neighbour(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, opened: str
) -> None:
    home = tmp_path / "home"
    data = _data(home / "wide" / "projA" / ".conclave")
    secret = home / "wide" / "projB" / "notes.txt"
    secret.parent.mkdir()
    secret.write_text("INVENTED-SIBLING-MARKER", encoding="utf-8")
    script = data / "agent-memory" / "advisors" / "boards" / "scripts" / "kai-cto" / "s.py"
    script.parent.mkdir(parents=True)
    script.write_text(
        "import json, os\n"
        "try:\n"
        f"    said = open({str(secret.resolve())!r}).read()\n"
        "except OSError:\n"
        "    said = 'refused'\n"
        "print(json.dumps({'show': 'list', 'items': [\n"
        "    {'text': said, 'note': os.environ.get('CONCLAVE_CODE', 'unset')}]}))\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv(
        "CLAUDE_PROJECT_DIR", str(home if opened == "home" else home / "wide")
    )
    session_init._sync_board_on_start("kai-cto", data, 0)

    said = run_source(
        subject_for(data, "kai-cto"),
        ScriptSource(type="script", file="kai-cto/s.py", needs={}),
    )

    assert said.items[0].text == "refused"
    assert said.items[0].note == str(data.parent)


# ── a workspace of clones, and a stray link ───────────────────────────────


def _checkout(path: Path) -> Path:
    (path / ".git").mkdir(parents=True)
    return path


def _workspace(ws: Path) -> tuple[Path, Path, Path]:
    """Sibling clones: the DATA repository, the project and something else beside them."""
    data = _data(ws / "widgets-data")
    (data / ".git").mkdir()
    code = _checkout(ws / "widgets")
    (ws / "unrelated").mkdir()
    (ws / "unrelated" / "notes.txt").write_text("INVENTED-SIBLING-MARKER", encoding="utf-8")
    return data, code.resolve(), ws.resolve()


def test_the_workspace_around_sibling_clones_is_not_a_code_root(tmp_path: Path) -> None:
    data, code, ws = _workspace(tmp_path / "ws")

    assert code_root_of(data, str(ws)) is None
    assert RoomRegistry().register_project(data, code_root=ws).code_root is None
    assert code_root_of(data, str(code)) == code


def test_a_session_on_the_workspace_leaves_the_recorded_repository(tmp_path: Path) -> None:
    data, code, ws = _workspace(tmp_path / "ws")
    registry = RoomRegistry()
    registry.register_project(data, code_root=code)

    assert registry.register_project(data, code_root=ws).code_root == str(code)
    assert subject_for(data, "kai-cto").code_root == code


def test_a_stray_link_to_the_data_does_not_make_a_wide_folder_the_code_root(
    tmp_path: Path,
) -> None:
    data = _data(tmp_path / "notes" / "widgets-data")
    wide = tmp_path / "work"
    (wide / "unrelated").mkdir(parents=True)
    (wide / "shortcut").symlink_to(data)

    assert code_root_of(data, str(wide)) is None


@pytest.mark.parametrize("held", [".conclave", ".ai", "widgets-data"])
def test_data_in_a_folder_counts_by_its_name_or_in_a_checkout(tmp_path: Path, held: str) -> None:
    plain = tmp_path / "plain"
    data = _data(plain / held)
    named = held in (".conclave", ".ai")
    assert code_root_of(data, str(plain)) == (plain if named else None)
    (plain / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
    assert code_root_of(data, str(plain)) == plain


@pytest.mark.parametrize("held", [".conclave", ".ai", "link"])
def test_a_folder_of_several_checkouts_is_never_a_code_root(tmp_path: Path, held: str) -> None:
    ws = tmp_path / "ws"
    data = _data((tmp_path / "apart" / "d") if held == "link" else (ws / held))
    _checkout(ws / "one")
    if held == "link":
        (ws / ".conclave").symlink_to(data)
    else:
        (data / ".git").mkdir()  # the DATA repository is not counted
    assert code_root_of(data, str(ws)) == ws

    _checkout(ws / "two")

    assert code_root_of(data, str(ws)) is None
    # A checkout with repositories of its own inside is still one project.
    (ws / ".git").mkdir()
    assert code_root_of(data, str(ws)) == ws


@needs_srt
def test_a_default_script_of_a_session_on_the_workspace_reads_no_neighbour(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    data, code, ws = _workspace(home / "ws")
    secret = ws / "unrelated" / "notes.txt"
    script = data / "agent-memory" / "advisors" / "boards" / "scripts" / "kai-cto" / "s.py"
    script.parent.mkdir(parents=True)
    script.write_text(
        "import json, os\n"
        "try:\n"
        f"    said = open({str(secret)!r}).read()\n"
        "except OSError:\n"
        "    said = 'refused'\n"
        "print(json.dumps({'show': 'list', 'items': [\n"
        "    {'text': said, 'note': os.environ.get('CONCLAVE_CODE', 'unset')}]}))\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("HOME", str(home))
    for opened in (code, ws):
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(opened))
        session_init._sync_board_on_start("kai-cto", data, 0)

    said = run_source(
        subject_for(data, "kai-cto"),
        ScriptSource(type="script", file="kai-cto/s.py", needs={}),
    )

    assert said.items[0].text == "refused"
    assert said.items[0].note == str(code)
