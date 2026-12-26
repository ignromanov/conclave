"""Tests for Task 1: duration parsing, validators, durable/.runtime store, layout, viewer, purge."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from enginelib.board import (
    BoardItem,
    BoardStore,
    ChecklistEntry,
    duration_to_hours,
    format_iso,
    parse_duration,
)


def _now() -> datetime:
    return datetime(2026, 12, 22, 12, 0, 0, tzinfo=UTC)


def _make_item(
    *,
    item_id: str = "",
    scope: str = "session",
    author: str = "agent",
    kind: str = "sticky",
    title: str = "Note",
    body: str = "Hello",
    checklist: list[ChecklistEntry] | None = None,
    hidden_from_peers: bool = False,
    now: datetime | None = None,
    expires_at: str | None = None,
) -> BoardItem:
    ts = format_iso(now or _now())
    return BoardItem(
        id=item_id,
        scope=scope,  # type: ignore[arg-type]
        author=author,  # type: ignore[arg-type]
        kind=kind,  # type: ignore[arg-type]
        title=title,
        body=body,
        checklist=checklist,
        hidden_from_peers=hidden_from_peers,
        created_at=ts,
        updated_at=ts,
        expires_at=expires_at,
    )


def test_parse_duration_hours_days_weeks_and_rejects_never() -> None:
    assert parse_duration("6h") == timedelta(hours=6)
    assert parse_duration("7d") == timedelta(days=7)
    assert parse_duration("4w") == timedelta(weeks=4)
    assert duration_to_hours("2w") == 336
    assert parse_duration("365d") == timedelta(days=365)
    for bad in ("never", "0h", "-3d", "10m", "bogus", ""):
        with pytest.raises(ValueError):
            parse_duration(bad)


def test_runtime_gitignore_created_even_in_existing_repo(tmp_path: Path) -> None:
    # Existing project already has a root .gitignore without .runtime/
    existing_gi = tmp_path / ".gitignore"
    existing_gi.write_text("agent-memory/gh-cache/\n", encoding="utf-8")

    store = BoardStore(tmp_path)
    store.ensure_board("kai-cto")

    runtime_gi = store.runtime_dir / ".gitignore"
    assert runtime_gi.is_file()
    assert runtime_gi.read_text(encoding="utf-8").strip() == "*"
    assert existing_gi.read_text(encoding="utf-8") == "agent-memory/gh-cache/\n"


def test_permanent_position_is_in_git_file_session_position_is_not(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    perm, _ = store.pin_item("kai-cto", _make_item(scope="permanent", title="Keep"), now=_now())
    sess, _ = store.pin_item("kai-cto", _make_item(scope="session", title="Burn"), now=_now())

    store.place("kai-cto", perm.id, {"x": 520, "y": 380, "rotation": -1.5, "z": 5})
    tracked = store.durable_path("kai-cto").read_text(encoding="utf-8")
    store.place("kai-cto", sess.id, {"x": 1000, "y": 380})

    assert store.durable_path("kai-cto").read_text(encoding="utf-8") == tracked
    assert perm.id in tracked and sess.id not in tracked
    merged = store.load_merged("kai-cto", now=_now())
    assert (merged.positions[perm.id].x, merged.positions[perm.id].z) == (520, 5)
    assert merged.positions[sess.id].x == 1000


def test_edit_and_theme_record_before_snapshots(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    item, _ = store.pin_item("kai-cto", _make_item(title="v1", body="old text"), now=_now())
    updated = store.edit_item(
        "kai-cto",
        item.id,
        {"title": "v2", "body": "new text"},
        now=_now() + timedelta(minutes=5),
    )
    assert updated.body == "new text"
    store.set_theme("kai-cto", surface="whiteboard", motto="New motto", now=_now() + timedelta(minutes=6))

    archive = store.read_archive("kai-cto")
    edit_ev = next(ev for ev in archive if ev.event == "edit")
    assert edit_ev.before is not None
    assert edit_ev.before["body"] == "old text"
    theme_ev = next(ev for ev in archive if ev.event == "theme")
    assert theme_ev.before is not None
    assert theme_ev.before["theme"]["surface"] == "plain"


def test_hidden_from_peers_forbidden_on_permanent_and_promote_requires_public(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    with pytest.raises(ValueError, match="hidden_from_peers"):
        store.pin_item(
            "velum-cdpo",
            _make_item(scope="permanent", hidden_from_peers=True),
            now=_now(),
        )

    sess, _ = store.pin_item(
        "velum-cdpo",
        _make_item(scope="session", title="Private", body="draft", hidden_from_peers=True),
        now=_now(),
    )
    with pytest.raises(ValueError, match="--public"):
        store.promote_item("velum-cdpo", sess.id, make_public=False, now=_now())

    promoted = store.promote_item("velum-cdpo", sess.id, make_public=True, now=_now())
    assert promoted.scope == "permanent"
    assert promoted.hidden_from_peers is False
    assert promoted.expires_at is None


def test_peer_archive_filters_hidden_items(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    hidden, _ = store.pin_item(
        "velum-cdpo",
        _make_item(scope="session", title="Secret note", body="internal", hidden_from_peers=True),
        now=_now(),
    )
    pub, _ = store.pin_item(
        "velum-cdpo",
        _make_item(scope="session", title="Public note", body="ok", hidden_from_peers=False),
        now=_now(),
    )
    store.unpin_item("velum-cdpo", hidden.id, now=_now())
    store.unpin_item("velum-cdpo", pub.id, now=_now())

    peer_archive = store.read_archive("velum-cdpo", include_hidden=False)
    peer_ids = {ev.item_id for ev in peer_archive}
    assert hidden.id not in peer_ids
    assert pub.id in peer_ids


def test_purge_scrubs_active_and_archive_leaving_tombstone(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    item, _ = store.pin_item(
        "velum-cdpo",
        _make_item(scope="session", title="Oops", body="sensitive-email@example.com"),
        now=_now(),
    )
    store.edit_item("velum-cdpo", item.id, {"body": "still-sensitive"}, now=_now())
    store.place("velum-cdpo", item.id, {"x": 10, "y": 20})

    store.purge_item("velum-cdpo", item.id, reason="accidental PII", now=_now())
    assert store.list_items("velum-cdpo", now=_now()) == []

    raw_events = store.events_path("velum-cdpo").read_text(encoding="utf-8")
    assert "sensitive-email@example.com" not in raw_events
    assert "still-sensitive" not in raw_events
    archive = store.read_archive("velum-cdpo")
    assert archive[-1].event == "purge"
    assert archive[-1].reason == "accidental PII"


def test_prune_tracks_expired_unread_and_mark_viewed_resets(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    t0 = _now()
    store.pin_item(
        "lumen-cro",
        _make_item(
            scope="session",
            title="Weekend note",
            body="Check metrics",
            now=t0,
            expires_at=format_iso(t0 + timedelta(hours=24)),
        ),
        now=t0,
    )
    expired = store.prune_expired("lumen-cro", now=t0 + timedelta(hours=25))
    assert len(expired) == 1
    assert store.load_merged("lumen-cro", now=t0 + timedelta(hours=25)).expired_unread_count == 1

    store.mark_viewed("lumen-cro", now=t0 + timedelta(hours=26))
    assert store.load_merged("lumen-cro", now=t0 + timedelta(hours=26)).expired_unread_count == 0


def test_secret_guard_and_svg_prevalidator_reject_unsafe_inputs(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    fake_token = "sk-" + "A" * 24
    with pytest.raises(ValueError, match="secret"):
        store.pin_item("kai-cto", _make_item(body=f"key={fake_token}"), now=_now())

    with pytest.raises(ValueError, match="invalid sketch_svg"):
        store.pin_item(
            "kai-cto",
            _make_item(
                kind="sketch_svg",
                body='<svg viewBox="0 0 100 100"><script>alert(1)</script></svg>',
            ),
            now=_now(),
        )

    ok_svg, _ = store.pin_item(
        "kai-cto",
        _make_item(
            kind="sketch_svg",
            body='<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 40"><rect width="80" height="20"/></svg>',
        ),
        now=_now(),
    )
    assert ok_svg.kind == "sketch_svg"


def test_soft_limits_warn_without_blocking_and_replace_updates_in_place(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    last_id = ""
    warnings: list[str] = []
    for i in range(8):
        it, warnings = store.pin_item(
            "kai-cto",
            _make_item(scope="session", title=f"Note {i}", body="x"),
            now=_now(),
        )
        last_id = it.id
    assert any("soft limit" in w for w in warnings)

    replaced, _ = store.pin_item(
        "kai-cto",
        _make_item(scope="session", title="Updated", body="y"),
        replace_id=last_id,
        now=_now(),
    )
    assert replaced.id == last_id
    assert replaced.title == "Updated"


def test_promote_demote_and_one_based_check_item(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    cl_item, _ = store.pin_item(
        "kai-cto",
        _make_item(
            scope="session",
            kind="checklist",
            title="Priorities",
            checklist=[
                ChecklistEntry(text="First", done=False),
                ChecklistEntry(text="Second", done=False),
            ],
        ),
        now=_now(),
    )
    with pytest.raises(ValueError, match="out of range"):
        store.edit_item("kai-cto", cl_item.id, {"check_items": [(0, True)]}, now=_now())

    toggled = store.edit_item("kai-cto", cl_item.id, {"check_items": [(2, True)]}, now=_now())
    assert toggled.checklist is not None
    assert [e.done for e in toggled.checklist] == [False, True]

    prom = store.promote_item("kai-cto", cl_item.id, now=_now())
    assert prom.scope == "permanent"
    assert prom.expires_at is None

    dem = store.demote_item("kai-cto", cl_item.id, ttl_hours=72, now=_now())
    assert dem.scope == "session"
    assert dem.expires_at is not None


def test_a_log_line_nested_past_the_parser_is_skipped(tmp_path: Path) -> None:
    store = BoardStore(tmp_path)
    item, _ = store.pin_item(
        "kai-cto",
        BoardItem(id="", title="t", created_at=format_iso(_now()), updated_at=format_iso(_now())),
    )
    store.unpin_item("kai-cto", item.id)
    before = store.read_archive("kai-cto")
    with store.events_path("kai-cto").open("a", encoding="utf-8") as log:
        log.write("[" * 100_000 + "\n")

    assert store.read_archive("kai-cto") == before
