"""Tests for Task 4: `engine board`, `engine avatar`, and `engine room` CLI adapters."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from enginelib.board.duration import format_iso
from enginelib.board.registry import RoomRegistry, ensure_project_meta
from tests.cmd.helpers import run_engine


def _setup_project(tmp_path: Path, *, advisor: str = "kai-cto", role: str = "CTO") -> tuple[Path, Path]:
    data_root = tmp_path / "proj" / ".conclave"
    data_root.mkdir(parents=True, exist_ok=True)
    roster = data_root / "roster.yaml"
    if not roster.exists():
        roster.write_text("project:\n  name: Demo\n", encoding="utf-8")
    skill_dir = data_root / ".claude" / "skills" / f"conclave-{advisor}"
    (skill_dir / "memory").mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(f"---\nname: conclave-{advisor}\n---\n", encoding="utf-8")
    (skill_dir / "memory" / "personality.md").write_text(
        f"# {advisor}\n\n## Identity card\n\n"
        "| Field | Value |\n|---|---|\n"
        f"| **Name** | {advisor} |\n| **Role** | {role} |\n| **Color** | blue |\n",
        encoding="utf-8",
    )
    room_home = tmp_path / "room"
    return data_root, room_home


def _env(data_root: Path, room_home: Path, **extra: str) -> dict[str, str]:
    return {
        "CONCLAVE_AI_ROOT": str(data_root),
        "CONCLAVE_ROOM_HOME": str(room_home),
        **extra,
    }


def test_refuses_when_advisor_missing(tmp_path: Path) -> None:
    data_root, room_home = _setup_project(tmp_path)
    r = run_engine("board", "pin", "--body", "hi", env=_env(data_root, room_home, ADVISOR_NAME=""))
    assert r.returncode == 1
    assert "advisor" in r.stderr.lower()


def test_pin_prints_id_supports_stdin_heredoc_and_repeatable_items(tmp_path: Path) -> None:
    import os
    import subprocess
    import sys

    data_root, room_home = _setup_project(tmp_path)
    scripts_dir = Path(__file__).resolve().parents[2]
    proc_env = {**os.environ, **_env(data_root, room_home), "PYTHONPATH": str(scripts_dir)}
    r = subprocess.run(
        [
            sys.executable, "-m", "engine",
            "board", "pin",
            "--advisor", "kai-cto",
            "--kind", "checklist",
            "--title", "Front",
            "--body-file", "-",
            "--item", "[x] First",
            "--item", "[ ] Second",
        ],
        input="Price is $19.99\nLine two\n",
        capture_output=True,
        text=True,
        env=proc_env,
        check=False,
    )
    assert r.returncode == 0, r.stderr
    item_id = r.stdout.strip()
    assert item_id.startswith("itm_")

    r_edit = run_engine(
        "board",
        "edit",
        item_id,
        "--advisor",
        "kai-cto",
        "--check-item",
        "2=done",
        env=_env(data_root, room_home),
    )
    assert r_edit.returncode == 0, r_edit.stderr

    r_items = run_engine(
        "board", "items", "--advisor", "kai-cto", "--json", env=_env(data_root, room_home)
    )
    assert r_items.returncode == 0, r_items.stderr
    items = json.loads(r_items.stdout)
    assert len(items) == 1
    assert items[0]["body"].startswith("Price is $19.99")
    assert [e["done"] for e in items[0]["checklist"]] == [True, True]


def test_promote_demote_purge_and_peer_read_filtering(tmp_path: Path) -> None:
    data_root, room_home = _setup_project(tmp_path, advisor="velum-cdpo", role="Privacy")
    env = _env(data_root, room_home)

    r_pin = run_engine(
        "board",
        "pin",
        "--advisor",
        "velum-cdpo",
        "--title",
        "Internal",
        "--body",
        "draft note",
        "--hidden-from-peers",
        env=env,
    )
    assert r_pin.returncode == 0, r_pin.stderr
    hid_id = r_pin.stdout.strip()

    # Peer read hides hidden item
    r_peer = run_engine(
        "board",
        "read",
        "--advisor",
        "velum-cdpo",
        "--json",
        env=_env(data_root, room_home, ADVISOR_NAME="other-adv"),
    )
    assert r_peer.returncode == 0, r_peer.stderr
    assert json.loads(r_peer.stdout)["items"] == []

    # Promote refused without --public
    r_refuse = run_engine("board", "promote", hid_id, "--advisor", "velum-cdpo", env=env)
    assert r_refuse.returncode == 1

    r_prom = run_engine("board", "promote", hid_id, "--advisor", "velum-cdpo", "--public", env=env)
    assert r_prom.returncode == 0, r_prom.stderr

    r_dem = run_engine("board", "demote", hid_id, "--advisor", "velum-cdpo", "--ttl", "3d", env=env)
    assert r_dem.returncode == 0, r_dem.stderr

    r_purge = run_engine(
        "board", "purge", hid_id, "--advisor", "velum-cdpo", "--reason", "cleanup test", env=env
    )
    assert r_purge.returncode == 0, r_purge.stderr


def test_avatar_init_writes_avatar_yaml_and_pointer_and_backfill_fills_missing(
    tmp_path: Path,
) -> None:
    data_root, room_home = _setup_project(tmp_path, advisor="kai-cto", role="CTO")
    recipe_file = tmp_path / "kai.yaml"
    recipe_file.write_text(
        "recipe:\n  outfit: long-trench\n  prop: compass\n  accent: '#2f5d8c'\n",
        encoding="utf-8",
    )
    r_init = run_engine(
        "avatar", "init", "--advisor", "kai-cto", "--recipe", str(recipe_file),
        env=_env(data_root, room_home),
    )
    assert r_init.returncode == 0, r_init.stderr
    av_path = Path(r_init.stdout.strip())
    assert av_path.name == "avatar.yaml"
    assert av_path.is_file()
    persona = data_root / ".claude" / "skills" / "conclave-kai-cto" / "memory" / "personality.md"
    assert "memory/avatar.yaml" in persona.read_text(encoding="utf-8")

    # Add second advisor without avatar.yaml and backfill
    _setup_project(tmp_path, advisor="lumen-cro", role="Growth")
    r_bf = run_engine("avatar", "backfill", env=_env(data_root, room_home))
    assert r_bf.returncode == 0, r_bf.stderr
    assert json.loads(r_bf.stdout)["created"] == ["lumen-cro"]


def test_room_register_relink_projects_unregister(tmp_path: Path) -> None:
    data_root, room_home = _setup_project(tmp_path)
    env = _env(data_root, room_home)
    r_reg = run_engine("room", "register", "--path", str(data_root), env=env)
    assert r_reg.returncode == 0, r_reg.stderr
    pid = json.loads(r_reg.stdout)["project_id"]

    moved = tmp_path / "proj-moved" / ".conclave"
    moved.parent.mkdir(parents=True)
    data_root.rename(moved)

    r_rl = run_engine("room", "relink", pid, "--path", str(moved), env=env)
    assert r_rl.returncode == 0, r_rl.stderr
    assert json.loads(r_rl.stdout)["data_root"] == str(moved.resolve())

    r_list = run_engine("room", "projects", "--json", env=env)
    assert len(json.loads(r_list.stdout)) == 1

    r_un = run_engine("room", "unregister", pid, env=env)
    assert r_un.returncode == 0, r_un.stderr


def test_board_command_refreshes_session_heartbeat(tmp_path: Path) -> None:
    data_root, room_home = _setup_project(tmp_path)
    meta = ensure_project_meta(data_root)
    reg = RoomRegistry(home=room_home)
    old_time = datetime.now(UTC) - timedelta(hours=1)
    reg.register_project(data_root, now=old_time)
    reg.record_session(meta.project_id, "kai-cto", "sess_live", auto_state="working", now=old_time)

    r = run_engine(
        "board",
        "state",
        "waiting",
        "--advisor",
        "kai-cto",
        "--speech",
        "Waiting on operator",
        env=_env(data_root, room_home, CLAUDE_CODE_SESSION_ID="sess_live"),
    )
    assert r.returncode == 0, r.stderr
    sess = reg.load().sessions[0]
    assert sess.last_heartbeat_at != format_iso(old_time)
