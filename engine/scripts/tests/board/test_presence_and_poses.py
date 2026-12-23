"""Who the wall says is here, how it says a session ended, and which picture it shows."""
from __future__ import annotations

import os
import re
import shlex
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from engine.room_server.server import _serialize_avatar
from enginelib.board.duration import format_iso
from enginelib.board.models import AvatarRef
from enginelib.board.registry import RoomRegistry
from enginelib.board.state import CANONICAL_STATES, resolve_station_state

REPO = Path(__file__).resolve().parents[4]
NOW = datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 16


@pytest.fixture
def reg(tmp_path: Path) -> RoomRegistry:
    root = tmp_path / "proj" / ".conclave"
    root.mkdir(parents=True)
    (root / "roster.yaml").write_text("project:\n  name: Demo\n", encoding="utf-8")
    registry = RoomRegistry(home=tmp_path / "room", transcripts=tmp_path / "transcripts")
    registry.register_project(root, now=NOW)
    return registry


def _pid(reg: RoomRegistry) -> str:
    return reg.list_projects()[0].project_id


def _transcript(reg: RoomRegistry, session_id: str, at: datetime) -> None:
    path = reg.transcripts / "-Users-me-proj" / f"{session_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}\n", encoding="utf-8")
    os.utime(path, (at.timestamp(), at.timestamp()))


def _resolved(reg: RoomRegistry):
    return resolve_station_state(reg.load().sessions, None, now=NOW)


def test_a_growing_transcript_keeps_a_long_session_here(reg: RoomRegistry) -> None:
    reg.record_session(_pid(reg), "kai-cto", "sess-a", now=NOW - timedelta(hours=6))
    assert _resolved(reg).effective_state == "offline"

    _transcript(reg, "sess-a", NOW - timedelta(minutes=1))
    state = _resolved(reg)
    assert (state.effective_state, state.is_active, state.is_quiet) == ("working", True, False)
    assert reg.active_sessions(_pid(reg), "kai-cto", now=NOW) == {"sess-a"}


def test_an_old_transcript_does_not_age_a_fresh_heartbeat(reg: RoomRegistry) -> None:
    reg.record_session(_pid(reg), "kai-cto", "sess-a", now=NOW)
    _transcript(reg, "sess-a", NOW - timedelta(hours=9))
    assert reg.load().sessions[0].last_heartbeat_at == format_iso(NOW)


def test_a_transcript_does_not_reopen_a_closed_session(reg: RoomRegistry) -> None:
    pid = _pid(reg)
    reg.record_session(pid, "kai-cto", "sess-a", now=NOW - timedelta(hours=6))
    reg.close_session(pid, "kai-cto", "sess-a", now=NOW - timedelta(hours=5))
    _transcript(reg, "sess-a", NOW)
    assert _resolved(reg).is_active is False


def test_a_session_id_cannot_widen_the_transcript_search(reg: RoomRegistry) -> None:
    reg.record_session(_pid(reg), "kai-cto", "*", now=NOW - timedelta(hours=6))
    _transcript(reg, "someone-else", NOW)
    assert _resolved(reg).is_active is False


def test_closed_is_told_from_lost_and_from_never(reg: RoomRegistry) -> None:
    pid = _pid(reg)
    assert _resolved(reg).ended is None

    reg.record_session(pid, "kai-cto", "sess-a", now=NOW - timedelta(hours=6))
    assert _resolved(reg).ended == "lost"

    reg.record_session(pid, "kai-cto", "sess-b", now=NOW - timedelta(hours=5))
    reg.close_session(pid, "kai-cto", "sess-b", now=NOW - timedelta(minutes=1))
    assert _resolved(reg).ended == "closed"

    reg.record_session(pid, "kai-cto", "sess-c", now=NOW)
    assert _resolved(reg).ended is None


def test_adopting_enters_an_unknown_session_once_and_leaves_a_closed_one(
    reg: RoomRegistry,
) -> None:
    pid = _pid(reg)
    assert reg.refresh_heartbeat(pid, "kai-cto", "sess-a", now=NOW) is None
    assert reg.refresh_heartbeat("prj_unknown", "kai-cto", "sess-a", adopt=True, now=NOW) is None
    assert reg.refresh_heartbeat(pid, "kai-cto", "sess-a", adopt=True, now=NOW)
    assert reg.refresh_heartbeat(pid, "kai-cto", "sess-a", adopt=True, now=NOW)
    assert len(reg.load().sessions) == 1

    reg.close_session(pid, "kai-cto", "sess-a", now=NOW)
    assert reg.refresh_heartbeat(pid, "kai-cto", "sess-a", adopt=True, now=NOW) is None
    assert reg.load().sessions[0].status == "closed"


def _pack(root: Path, where: str, states: dict[str, str]) -> AvatarRef:
    pack = root / where
    for rel in states.values():
        (pack / rel).parent.mkdir(parents=True, exist_ok=True)
        (pack / rel).write_bytes(PNG)
    lines = "".join(f"  {k}: {v}\n" for k, v in states.items())
    (pack / "avatar.yaml").write_text(f"format: raster\nstates:\n{lines}", encoding="utf-8")
    return AvatarRef(format="custom", path=where)


def test_every_state_of_a_picture_pack_names_a_servable_file(tmp_path: Path) -> None:
    avatar = _pack(
        tmp_path,
        "agent-memory/advisors/avatars/kai-cto",
        {"idle": "poses/idle.png", "working": "poses/working.png"},
    )
    answer = _serialize_avatar("kai-cto", tmp_path, avatar)
    poses = answer["avatar"]["poses"]
    assert answer["avatar_error"] is None
    assert set(poses) == set(CANONICAL_STATES)
    assert poses["working"] == poses["thinking"] == "poses/working.png"
    assert poses["waiting"] == "poses/idle.png"


@pytest.mark.parametrize("damage", ["outside", "missing", "no-pack", "bad-yaml"])
def test_a_pack_that_cannot_be_shown_says_so(tmp_path: Path, damage: str) -> None:
    home = "agent-memory/advisors/avatars/kai-cto"
    avatar = _pack(tmp_path, "elsewhere" if damage == "outside" else home, {"idle": "idle.png"})
    if damage == "missing":
        (tmp_path / home / "idle.png").unlink()
    elif damage == "no-pack":
        (tmp_path / home / "avatar.yaml").unlink()
    elif damage == "bad-yaml":
        (tmp_path / home / "avatar.yaml").write_text("states: [", encoding="utf-8")
    answer = _serialize_avatar("kai-cto", tmp_path, avatar)
    assert answer["avatar"]["poses"] is None
    assert answer["avatar_error"]["code"] == "avatar_damaged"


def test_an_svg1_avatar_has_no_poses(tmp_path: Path) -> None:
    assert _serialize_avatar("kai-cto", tmp_path, AvatarRef())["avatar"]["poses"] is None


@pytest.mark.parametrize("doc, least", [("SKILL.md", 20), ("references/look-upgrade.md", 2)])
def test_every_command_the_skill_shows_is_one_the_cli_accepts(doc: str, least: int) -> None:
    from engine.__main__ import _build_parser

    text = (REPO / "skills" / "advisor-board" / doc).read_text(encoding="utf-8")
    blocks = "\n".join(re.findall(r"```bash\n(.*?)```", text, re.DOTALL)).replace("\\\n", " ")
    commands = [ln for ln in blocks.splitlines() if ln.startswith("python3 -m engine ")]
    assert len(commands) > least
    parser = _build_parser()
    for line in commands:
        line = re.sub(r"<<'EOF'.*", "", line).replace("[--public]", "--public")
        argv = shlex.split(re.sub(r"<([\w-]+)>", r"\1", line), comments=True)[3:]
        try:
            parser.parse_args(argv)
        except SystemExit as exc:
            if not exc.code:
                continue  # --help
            pytest.fail(f"the skill shows a command the CLI rejects: {line}")
