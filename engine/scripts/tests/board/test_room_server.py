"""Tests for Task 6: loopback HTTP server, CSRF guard, layout isolation, jailed static & SSE."""
from __future__ import annotations

import hashlib
import json
import socket
import struct
import threading
import urllib.error
import urllib.request
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

import pytest

from engine.live import runner, sandbox
from engine.live.builtins import BUILTINS, Builtin
from engine.room_server import create_server
from engine.room_server.security import resolve_jailed_asset
from engine.room_server.watcher import FileChangeWatcher
from enginelib.board import BoardItem, BoardStore, format_iso, utc_now
from enginelib.board.live import NumberResult, read_source
from enginelib.board.live_cache import LiveCache
from enginelib.board.personality_avatar import find_avatar_yaml_path
from enginelib.board.project_store import ProjectBoardStore
from enginelib.board.registry import RoomRegistry


def _make_project(tmp_path: Path, name: str = "Demo") -> tuple[Path, Path]:
    data_root = tmp_path / "proj" / ".conclave"
    data_root.mkdir(parents=True)
    (data_root / "roster.yaml").write_text(f"project:\n  name: {name}\n", encoding="utf-8")
    sk = data_root / ".claude" / "skills" / "conclave-kai-cto"
    (sk / "memory").mkdir(parents=True)
    (sk / "SKILL.md").write_text("---\nname: conclave-kai-cto\n---\n", encoding="utf-8")
    (sk / "memory" / "personality.md").write_text(
        "# Kai\n\n## Identity card\n\n| Field | Value |\n|---|---|\n"
        "| **Name** | Kai |\n| **Role** | CTO |\n| **Color** | blue |\n",
        encoding="utf-8",
    )
    room_home = tmp_path / "room"
    return data_root, room_home


def _start(tmp_path: Path):
    data_root, room_home = _make_project(tmp_path)
    reg = RoomRegistry(home=room_home)
    entry = reg.register_project(data_root)
    srv = create_server("127.0.0.1", 0, room_home_dir=room_home)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, t, port, entry.project_id, data_root, room_home


def _req(url: str, *, method: str = "GET", headers: dict[str, str] | None = None, data: dict | None = None):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    hdrs = dict(headers or {})
    if body is not None:
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


def test_refuses_non_loopback_and_bad_origin_or_csrf(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="loopback"):
        create_server("0.0.0.0", 0, room_home_dir=tmp_path / "room")

    srv, t, port, pid, _root, _home = _start(tmp_path)
    try:
        base = f"http://127.0.0.1:{port}"
        code, _ = _req(f"{base}/api/projects/{pid}/boards/kai-cto/items", method="POST", data={"body": "x"})
        assert code == 403
        code, _ = _req(
            f"{base}/api/projects/{pid}/boards/kai-cto/items",
            method="POST",
            headers={"Origin": base, "X-Conclave-CSRF": "wrong"},
            data={"body": "x"},
        )
        assert code == 403
    finally:
        srv.shutdown()
        srv.server_close()


def test_room_reads_avatar_without_mutating_on_get_and_user_crud(tmp_path: Path) -> None:
    srv, _t, port, pid, data_root, _home = _start(tmp_path)
    try:
        base = f"http://127.0.0.1:{port}"
        code, html = _req(f"{base}/")
        assert code == 200
        assert "conclave-csrf" in html

        code, raw = _req(f"{base}/api/room")
        assert code == 200
        room = json.loads(raw)
        assert len(room["stations"]) == 1
        assert room["stations"][0]["avatar"]["persisted"] is False
        assert "last_board_update_at" in room["stations"][0]
        assert room["stations"][0]["items"] == []
        assert not find_avatar_yaml_path("kai-cto", data_root).exists()

        # Live composed avatar SVG route
        code, svg_text = _req(f"{base}/api/projects/{pid}/boards/kai-cto/avatar.svg?state=working&grid=1")
        assert code == 200
        assert "<svg" in svg_text
        assert 'data-qa-grid="true"' in svg_text

        # Agent item cannot be edited/deleted via HTTP
        store = BoardStore(data_root)
        ts = format_iso(utc_now())
        ag_item, _ = store.pin_item(
            "kai-cto",
            BoardItem(id="", scope="session", author="agent", kind="sticky", title="Agent", body="hi", created_at=ts, updated_at=ts),
        )
        code, raw = _req(f"{base}/api/room")
        st = json.loads(raw)["stations"][0]
        assert st["last_board_update_at"] == ts
        assert st["items"][0]["created_at"] == ts
        assert st["items"][0]["updated_at"] == ts
        auth = {"Origin": base, "X-Conclave-CSRF": srv.csrf_token}
        code, _ = _req(f"{base}/api/projects/{pid}/boards/kai-cto/items/{ag_item.id}", method="PATCH", headers=auth, data={"body": "hack"})
        assert code == 403
        code, _ = _req(f"{base}/api/projects/{pid}/boards/kai-cto/items/{ag_item.id}", method="DELETE", headers=auth)
        assert code == 403

        # User sticky CRUD; a user note is permanent, so its place is in the tracked file
        code, raw = _req(
            f"{base}/api/projects/{pid}/boards/kai-cto/items",
            method="POST",
            headers=auth,
            data={"title": "Op", "body": "check this", "color": "mint"},
        )
        assert code == 201
        user_id = json.loads(raw)["id"]

        code, _ = _req(
            f"{base}/api/projects/{pid}/boards/kai-cto/layout",
            method="PATCH",
            headers=auth,
            data={"patches": [{"id": user_id, "x": 700, "y": 540, "z": 3}]},
        )
        assert code == 200
        assert store.load_merged("kai-cto").positions[user_id].x == 700
        assert '"x": 700' in store.durable_path("kai-cto").read_text(encoding="utf-8")

        code, _ = _req(f"{base}/api/projects/{pid}/boards/kai-cto/viewed", method="POST", headers=auth)
        assert code == 200

        code, _ = _req(f"{base}/api/projects/{pid}/boards/kai-cto/items/{user_id}", method="DELETE", headers=auth)
        assert code == 200
    finally:
        srv.shutdown()
        srv.server_close()


def test_static_jail_blocks_traversal_and_bad_magic_bytes(tmp_path: Path) -> None:
    jail = tmp_path / "jail"
    jail.mkdir()
    (jail / "fake.png").write_bytes(b"not-a-png")
    (tmp_path / "secret.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 10)
    assert resolve_jailed_asset(jail, "../secret.png", allowed_exts=frozenset({".png"})) is None
    assert resolve_jailed_asset(jail, "fake.png", allowed_exts=frozenset({".png"})) is None


def test_sse_emits_on_avatar_yaml_session_and_layout_rewrite(tmp_path: Path) -> None:
    data_root, room_home = _make_project(tmp_path)
    reg = RoomRegistry(home=room_home)
    reg.register_project(data_root)
    watcher = FileChangeWatcher(reg, interval_s=10.0)
    q = watcher.subscribe()

    store = BoardStore(data_root)
    store.set_expressive_state("kai-cto", "eureka")
    changed = watcher.poll_once()
    assert any("session.json" in c for c in changed)
    ev = q.get_nowait()
    assert ev["event"] == "board_updated"

    av_path = find_avatar_yaml_path("kai-cto", data_root)
    av_path.write_text("schema_version: 1\nformat: modular_svg\n", encoding="utf-8")
    changed2 = watcher.poll_once()
    assert any("avatar.yaml" in c for c in changed2)

    layer_file = av_path.parent / "avatar-layers" / "cape.svg"
    layer_file.parent.mkdir(parents=True, exist_ok=True)
    layer_file.write_text("<g><path d='M0 0 L10 10'/></g>", encoding="utf-8")
    changed3 = watcher.poll_once()
    assert any("cape.svg" in c for c in changed3)


# ── Task 12: what the approved room needs from the API ───────────────────────


@pytest.fixture
def room(tmp_path: Path):
    srv, _t, port, pid, data_root, _home = _start(tmp_path)
    base = f"http://127.0.0.1:{port}"
    auth = {"Origin": base, "X-Conclave-CSRF": srv.csrf_token}

    def call(method: str, path: str, data: dict | None = None):
        code, raw = _req(f"{base}{path}", method=method, headers=auth, data=data)
        return code, json.loads(raw)

    yield SimpleNamespace(
        srv=srv, base=base, auth=auth, pid=pid, root=data_root, call=call,
        board=f"/api/projects/{pid}/boards/kai-cto", shared=f"/api/projects/{pid}/board",
        store=BoardStore(data_root),
    )
    srv.shutdown()
    srv.server_close()


def _pin(store: BoardStore, title: str = "Agent", **fields) -> str:
    ts = format_iso(fields.pop("now", utc_now()))
    item = BoardItem(id="", title=title, created_at=ts, updated_at=ts, **fields)
    return store.pin_item("kai-cto", item)[0].id


def test_room_payload_has_everything_the_wall_draws(room) -> None:
    item_id = _pin(room.store, body="full text", scope="permanent")
    room.store.set_theme("kai-cto", surface="chalkboard", frame="oak")
    room.store.set_expressive_state("kai-cto", "waiting", "Which one?")
    ProjectBoardStore(room.root).set_summary(by="kai-cto", body="We ship on Friday.")

    code, payload = room.call("GET", "/api/room")
    assert code == 200
    st = payload["stations"][0]
    assert st["items"][0]["body"] == "full text"
    assert st["items"][0]["comments"] == []
    assert item_id in st["positions"]
    assert (st["theme"]["surface"], st["theme"]["frame"]) == ("chalkboard", "oak")
    assert st["theme"]["figure"]["w"] == 400
    assert st["state"]["effective_state"] == "waiting"
    assert st["state"]["speech"] == "Which one?"
    assert st["state"]["state_updated_at"]
    assert (st["damaged"], st["avatar_error"], st["error"]) == (None, None, None)
    assert "preview_items" not in st
    assert not {"locale", "stamp_labels"} & set(payload)  # wording belongs to the UI
    assert payload["teams"][0]["project_board"]["summary"]["body"] == "We ship on Friday."


def test_layout_patch_moves_user_note_and_refuses_agent_item_figure_and_mixed_batch(room) -> None:
    agent_id = _pin(room.store, scope="permanent")
    _, note = room.call("POST", f"{room.board}/items", {"body": "mine"})
    good = {"id": note["id"], "x": 700, "y": 500}
    before = room.store.load_merged("kai-cto").positions

    for batch in ([{"id": agent_id, "x": 1, "y": 1}], [{"id": "figure", "x": 1, "y": 1}],
                  [good, {"id": agent_id, "x": 1, "y": 1}]):
        code, answer = room.call("PATCH", f"{room.board}/layout", {"patches": batch})
        assert (code, answer["error"]["code"]) == (403, "territory")
    assert room.store.load_merged("kai-cto").positions == before

    code, _ = room.call("PATCH", f"{room.board}/layout", {"patches": [good]})
    assert code == 200
    assert room.store.load_merged("kai-cto").positions[note["id"]].x == 700
    code, _ = room.call("PATCH", f"{room.board}/layout", {"patches": [{**good, "x": 5000}]})
    assert code == 400


def test_no_http_route_changes_theme(room) -> None:
    room.store.ensure_board("kai-cto")
    before = room.store.durable_path("kai-cto").read_bytes()
    for method in ("POST", "PATCH", "DELETE"):
        for path in (f"{room.board}/theme", room.board, f"{room.shared}/theme", room.shared):
            code, _ = room.call(method, path, {"surface": "kraft", "theme": {"surface": "kraft"}})
            assert code == 404, (method, path)
    assert room.store.durable_path("kai-cto").read_bytes() == before


def test_operator_comment_requires_csrf_and_only_own_is_removed(room) -> None:
    item_id = _pin(room.store)
    path = f"{room.board}/items/{item_id}/comments"
    code, _ = _req(f"{room.base}{path}", method="POST", data={"body": "hi"})
    assert code == 403
    code, mine = room.call("POST", path, {"body": "Looks right"})
    assert code == 201 and mine["by"] == "user"
    theirs = room.store.add_comment("kai-cto", item_id, by="lumen-cro", body="Not to me")
    assert room.call("DELETE", f"{path}/{theirs.id}")[0] == 403
    assert room.call("DELETE", f"{path}/{mine['id']}")[0] == 200
    assert [c.id for c in room.store.list_items("kai-cto")[0].comments] == [theirs.id]


def test_shared_board_takes_operator_notes_and_comments(room) -> None:
    code, note = room.call("POST", f"{room.shared}/items", {"body": "Dinner at eight"})
    assert code == 201
    code, _ = room.call("POST", f"{room.shared}/items/{note['id']}/comments", {"body": "or nine"})
    assert code == 201
    code, board = room.call("GET", room.shared)
    assert code == 200
    assert board["items"][0]["comments"][0]["body"] == "or nine"
    assert room.call("DELETE", f"{room.shared}/items/{note['id']}")[0] == 200


def test_operator_reacts_corrects_a_comment_and_points_at_a_place(room) -> None:
    code, note = room.call("POST", f"{room.board}/items", {"title": "Here", "x": 800, "y": 500})
    assert code == 201
    path = f"{room.board}/items/{note['id']}"
    spot = room.call("GET", room.board)[1]["positions"][note["id"]]
    assert (spot["x"], spot["y"]) == (800, 500)
    assert room.call("POST", f"{room.board}/items", {"title": "x", "x": "a", "y": 1})[0] == 400

    assert room.call("POST", f"{path}/reactions", {"emoji": "🎉"})[1]["reactions"][0]["by"] == "user"
    assert room.call("POST", f"{path}/reactions", {"emoji": "nope"})[0] == 400
    assert room.call("DELETE", f"{path}/reactions/{quote('🎉')}")[1]["reactions"] == []

    mine = room.call("POST", f"{path}/comments", {"body": "Frday"})[1]
    code, fixed = room.call("PATCH", f"{path}/comments/{mine['id']}", {"body": "Friday"})
    assert (code, fixed["body"]) == (200, "Friday")
    theirs = room.store.add_comment("kai-cto", note["id"], by="lumen-cro", body="Not yours")
    assert room.call("PATCH", f"{path}/comments/{theirs.id}", {"body": "x"})[0] == 403


def test_every_response_carries_csp_and_svg_is_sandboxed(room) -> None:
    for path in ("/", "/api/room", f"{room.board}/avatar.svg", "/assets/svg1-kit/svg1-kit.js"):
        with urllib.request.urlopen(f"{room.base}{path}", timeout=10) as resp:
            policy = resp.headers["Content-Security-Policy"]
        assert policy, path
        assert ("sandbox" in policy) == path.endswith(".svg")


def test_bad_json_and_bad_slug_on_every_mutation_return_4xx(room) -> None:
    def raw(method: str, path: str, body: bytes) -> int:
        req = urllib.request.Request(
            f"{room.base}{path}", data=body, headers=room.auth, method=method
        )
        try:
            return urllib.request.urlopen(req, timeout=5).status
        except urllib.error.HTTPError as exc:
            return exc.code

    item_id = _pin(room.store)
    for method, tail in (("POST", "/items"), ("POST", f"/items/{item_id}/comments"),
                         ("PATCH", "/layout"), ("PATCH", f"/items/{item_id}")):
        assert raw(method, room.board + tail, b"{nope") == 400, tail
        assert raw(method, room.board + tail, b"[1]") == 400, tail
    for method, tail in (("POST", "/items"), ("POST", "/viewed"), ("PATCH", "/layout"),
                         ("PATCH", "/items/x"), ("DELETE", "/items/x")):
        assert raw(method, f"/api/projects/{room.pid}/boards/Bad_Slug{tail}", b"{}") == 400, tail
        assert raw(method, f"/api/projects/{room.pid}/boards/nobody-cto{tail}", b"{}") == 404, tail
    assert not room.store.durable_path("nobody-cto").exists()
    assert raw("POST", f"{room.board}/items", b" " * (256 * 1024 + 1)) == 413


def test_patch_accepts_only_content_fields(room) -> None:
    _, note = room.call("POST", f"{room.board}/items", {"body": "mine"})
    path = f"{room.board}/items/{note['id']}"
    assert room.call("PATCH", path, {"author": "agent"})[0] == 400
    assert room.call("PATCH", path, {"color": "zzz"})[0] == 400
    code, changed = room.call("PATCH", path, {"body": "ours", "color": "rose"})
    assert (code, changed["body"], changed["color"]) == (200, "ours", "rose")


def test_viewed_does_not_emit_board_updated(room) -> None:
    _pin(room.store)
    watcher = FileChangeWatcher(room.srv.registry, interval_s=10.0)
    assert room.call("POST", f"{room.board}/viewed")[0] == 200
    assert watcher.poll_once() == []


def test_note_expired_before_first_view_is_counted_unread(room) -> None:
    old = utc_now() - timedelta(days=5)
    _pin(room.store, title="Burned", now=old, expires_at=format_iso(old + timedelta(days=1)))
    _, payload = room.call("GET", "/api/room")
    assert payload["stations"][0]["counts"]["expired_unread"] == 1
    room.call("POST", f"{room.board}/viewed")
    _, payload = room.call("GET", "/api/room")
    assert payload["stations"][0]["counts"]["expired_unread"] == 0


def test_one_bad_station_leaves_the_rest_of_the_room(room) -> None:
    skill = room.root / ".claude" / "skills" / "conclave-lumen-cro"
    (skill / "memory").mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: conclave-lumen-cro\n---\n", encoding="utf-8")
    (skill / "memory" / "personality.md").write_text("# Lumen\n", encoding="utf-8")
    (skill / "memory" / "avatar.yaml").write_text(
        "format: modular_svg\nrecipe:\n  hair: mohawk-xxl\n", encoding="utf-8"
    )
    room.store.ensure_board("lumen-cro")
    room.store.durable_path("lumen-cro").write_text("<<<<<<< HEAD\n{}", encoding="utf-8")
    _pin(room.store, title="Fine")

    code, payload = room.call("GET", "/api/room")
    assert code == 200
    by_id = {s["advisor"]: s for s in payload["stations"]}
    assert by_id["lumen-cro"]["damaged"]["code"] == "board_damaged"
    assert "lumen-cro.json" in by_id["lumen-cro"]["damaged"]["detail"]
    assert by_id["lumen-cro"]["avatar_error"]["code"] == "avatar_damaged"
    assert "hair" in by_id["lumen-cro"]["avatar_error"]["detail"]
    assert by_id["lumen-cro"]["avatar"]["recipe"] is None  # the room shows an outline
    assert by_id["kai-cto"]["items"][0]["title"] == "Fine"
    assert (by_id["kai-cto"]["damaged"], by_id["kai-cto"]["avatar_error"]) == (None, None)
    code, answer = room.call("POST", f"/api/projects/{room.pid}/boards/lumen-cro/items", {"body": "x"})
    assert code == 409 and answer["error"]["code"] == "board_damaged"


def test_kit_is_served_from_the_engine_not_the_spec_folder(room) -> None:
    assert "ops/specs" not in str(room.srv.svg1_kit_dir)
    code, js = _req(f"{room.base}/assets/svg1-kit/svg1-kit.js")
    assert code == 200 and "renderModularSvg" in js


def test_browser_resetting_an_unused_connection_is_not_an_error(room, monkeypatch) -> None:
    errors: list[object] = []
    released = threading.Event()
    shutdown_request = room.srv.shutdown_request

    def shutdown_and_signal(request) -> None:
        shutdown_request(request)
        released.set()

    monkeypatch.setattr(room.srv, "handle_error", lambda _request, client: errors.append(client))
    monkeypatch.setattr(room.srv, "shutdown_request", shutdown_and_signal)
    with socket.create_connection(room.srv.server_address[:2], timeout=5) as conn:
        conn.sendall(b"GET /")  # the request line never finishes
        # Linger 0: closing sends RST, as a browser does when it drops a connection.
        conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    assert released.wait(5)
    assert errors == []


def _data_sticker(data_root: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    fake = Builtin(
        "fake", "Fake", "fake", "15m", lambda subject, args: NumberResult(show="number", value=7)
    )
    monkeypatch.setitem(BUILTINS, "fake", fake)
    ts = format_iso(utc_now())
    item = BoardItem(
        id="", scope="permanent", kind="card", title="t",
        source={"type": "builtin", "name": "fake"}, created_at=ts, updated_at=ts,
    )
    stored, _ = BoardStore(data_root).pin_item("kai-cto", item)
    return stored.id


def test_room_carries_live_and_refresh_sends_an_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    srv, t, port, pid, root, _home = _start(tmp_path)
    try:
        item_id = _data_sticker(root, monkeypatch)
        base = f"http://127.0.0.1:{port}"
        board = f"{base}/api/projects/{pid}/boards/kai-cto"
        auth = {"Origin": base, "X-Conclave-CSRF": srv.csrf_token}

        code, body = _req(f"{base}/api/room")
        assert code == 200
        room = json.loads(body)
        assert room["stations"][0]["live"][item_id]["status"] == "pending"
        assert room["teams"][0]["project_board"]["live"] == {}

        refresh = f"{board}/items/{item_id}/refresh"
        assert _req(refresh, method="POST", headers={"Origin": base})[0] == 403
        assert _req(f"{board}/items/itm_none/refresh", method="POST", headers=auth)[0] == 404

        with urllib.request.urlopen(f"{base}/api/events", timeout=5) as events:
            assert events.readline() == b": connected\n"
            code, body = _req(refresh, method="POST", headers=auth)
            assert (code, json.loads(body)) == (202, {"queued": True})
            while (line := events.readline()) != b"event: data_updated\n":
                assert line, "the event stream closed"
            event = json.loads(events.readline().removeprefix(b"data: "))

        assert (event["project_id"], event["board"], event["item_id"]) == (pid, "kai-cto", item_id)
        assert event["live"]["result"]["value"] == 7
        code, body = _req(board)
        assert json.loads(body)["live"][item_id] == event["live"]
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=2)


def test_refresh_of_the_shared_board_and_of_another_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    srv, t, port, pid, root, _home = _start(tmp_path)
    try:
        mine = _data_sticker(root, monkeypatch)
        shared = ProjectBoardStore(root, pid)
        ts = format_iso(utc_now())
        item = BoardItem(
            id="", scope="permanent", kind="card", title="t",
            source={"type": "builtin", "name": "fake"}, created_at=ts, updated_at=ts,
        )
        ours, _ = shared.pin_item(pid, item, by="kai-cto")
        other_root, _other_home = _make_project(tmp_path / "other")
        other = srv.registry.register_project(other_root)
        base = f"http://127.0.0.1:{port}"
        auth = {"Origin": base, "X-Conclave-CSRF": srv.csrf_token}

        def refresh(project: str, board: str, item_id: str) -> int:
            url = f"{base}/api/projects/{project}/{board}/items/{item_id}/refresh"
            return _req(url, method="POST", headers=auth)[0]

        assert refresh(pid, "board", ours.id) == 202
        assert refresh(pid, "board", mine) == 404
        assert refresh(other.project_id, "board", ours.id) == 404
        assert refresh(other.project_id, "boards/kai-cto", mine) == 404
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=2)


def test_a_comment_on_the_shared_board_keeps_the_value_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    srv, t, port, pid, root, _home = _start(tmp_path)
    try:
        _data_sticker(root, monkeypatch)
        shared = ProjectBoardStore(root, pid)
        ts = format_iso(utc_now())
        item = BoardItem(
            id="", scope="permanent", kind="card", title="t",
            source={"type": "builtin", "name": "fake"}, created_at=ts, updated_at=ts,
        )
        stored, _ = shared.pin_item(pid, item, by="kai-cto")
        result = NumberResult(show="number", value=5, as_of="2026-12-26T04:41:12+00:00")
        LiveCache(shared, pid).good(stored.id, read_source(stored), result, utc_now())
        base = f"http://127.0.0.1:{port}"
        url = f"{base}/api/projects/{pid}/board/items/{stored.id}/comments"
        auth = {"Origin": base, "X-Conclave-CSRF": srv.csrf_token}

        code, body = _req(url, method="POST", headers=auth, data={"body": "five?"})

        assert (code, json.loads(body)["about"]) == (201, "5, 2026-12-26T04:41Z")
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=2)


def test_the_browser_cannot_set_a_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    srv, t, port, pid, root, _home = _start(tmp_path)
    try:
        item_id = _data_sticker(root, monkeypatch)
        base = f"http://127.0.0.1:{port}"
        items = f"{base}/api/projects/{pid}/boards/kai-cto/items"
        auth = {"Origin": base, "X-Conclave-CSRF": srv.csrf_token}
        source = {"type": "builtin", "name": "ci"}

        code, body = _req(items, method="POST", headers=auth, data={"body": "x", "source": source})
        assert (code, json.loads(body)["source"]) == (201, None)

        code, _ = _req(
            f"{items}/{item_id}", method="PATCH", headers=auth, data={"source": source}
        )
        assert code == 400
        kept = next(it for it in BoardStore(root).list_items("kai-cto") if it.id == item_id)
        assert kept.source == {"type": "builtin", "name": "fake"}
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=2)


def test_a_comment_keeps_what_the_sticker_showed_and_the_browser_cannot_say(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    srv, t, port, pid, root, _home = _start(tmp_path)
    try:
        item_id = _data_sticker(root, monkeypatch)
        store = BoardStore(root)
        _measure(store, item_id)
        note = _pin(store)
        base = f"http://127.0.0.1:{port}"
        items = f"{base}/api/projects/{pid}/boards/kai-cto/items"
        auth = {"Origin": base, "X-Conclave-CSRF": srv.csrf_token}
        said = {"body": "why so many?", "about": "made up by the page"}

        code, body = _req(f"{items}/{item_id}/comments", method="POST", headers=auth, data=said)
        assert (code, json.loads(body)["about"]) == (201, "74 tasks (6 p1), 2026-12-26T04:41Z")
        code, body = _req(f"{items}/{note}/comments", method="POST", headers=auth, data=said)
        assert (code, json.loads(body)["about"]) == (201, "")
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=2)


def _measure(store: BoardStore, item_id: str) -> None:
    item = next(it for it in store.list_items("kai-cto") if it.id == item_id)
    result = NumberResult(
        show="number", value=74, unit="tasks", was=70, note="6 p1",
        as_of="20261226T044112+00:00",
    )
    LiveCache(store, "kai-cto").good(item_id, read_source(item), result, utc_now())


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({}, 200),
        ({"Origin": "own", "Sec-Fetch-Site": "same-origin"}, 200),
        ({"Origin": "http://evil.invalid"}, 403),
        ({"Origin": "null"}, 403),
        ({"Sec-Fetch-Site": "cross-site"}, 403),
    ],
)
def test_a_foreign_page_cannot_open_the_event_stream(tmp_path: Path, headers, status) -> None:
    srv, t, port, _pid, _root, _home = _start(tmp_path)
    try:
        base = f"http://127.0.0.1:{port}"
        sent = {k: base if v == "own" else v for k, v in headers.items()}
        request = urllib.request.Request(f"{base}/api/events", headers=sent)
        try:
            with urllib.request.urlopen(request, timeout=5) as resp:
                got = resp.status
                assert resp.readline() == b": connected\n"
        except urllib.error.HTTPError as exc:
            got = exc.code
        assert got == status
        assert srv.watcher.subscriber_count() == (1 if status == 200 else 0)
    finally:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=2)


# ── Spec 126, 5.4: the operator reads a script and gives or withdraws its access ──────────

_NEEDS = {"network": ["api.example.com"], "secrets": [], "read": ["notes"]}
_BODY = "print('{\"show\": \"number\", \"value\": 1}')\n"


@pytest.fixture
def asking(room, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """A room with one script sticker. The sandbox is a stand-in: these tests are about the grant."""
    monkeypatch.setenv("CONCLAVE_ROOM_HOME", str(tmp_path / "room"))
    monkeypatch.setattr(runner, "run_sandboxed", lambda *a, **k: '{"show": "number", "value": 1}')
    (room.root / "notes").mkdir()
    script = room.store.boards_dir / "scripts" / "kai-cto" / "ci.py"
    script.parent.mkdir(parents=True)
    script.write_text(_BODY, encoding="utf-8")
    book = tmp_path / "room" / "grants.json"

    def hang(needs=None, *, store=room.store, key="kai-cto", **fields) -> str:
        ts = format_iso(utc_now())
        source = {"type": "script", "file": "kai-cto/ci.py", "needs": _NEEDS if needs is None else needs}
        item = BoardItem(id="", scope="permanent", kind="card", title="CI", source=source,
                         created_at=ts, updated_at=ts, **fields)
        return store.pin_item(key, item, by=fields.get("by"), max_permanent=99)[0].id

    item = hang()
    url = f"{room.board}/items/{item}"

    def sha() -> str:
        return hashlib.sha256(script.read_bytes()).hexdigest()

    def allow(needs=_NEEDS, digest: str | None = None, path: str = url):
        return room.call("POST", f"{path}/grant", {"sha256": digest or sha(), "needs": needs})

    def view(board: str = room.board, item_id: str = item) -> dict:
        assert room.srv.refresher.wait_idle(5)
        return room.call("GET", board)[1]["live"][item_id]

    def withdraw(file: str = "kai-cto/ci.py"):
        return room.call("DELETE", f"{url}/grant", {"file": file})

    return SimpleNamespace(**vars(room), script=script, book=book, item=item, url=url, hang=hang,
                           sha=sha, allow=allow, view=view, withdraw=withdraw)


def test_source_shows_what_the_script_asks_and_where_its_paths_lead(asking) -> None:
    code, got = asking.call("GET", f"{asking.url}/source")
    assert code == 200
    assert (got["text"], got["sha256"], got["needs"]) == (_BODY, asking.sha(), _NEEDS)
    assert (got["granted"], got["had_grant"], got["changed"], got["before"]) == (False, False, None, None)
    assert (got["file"], got["advisor"]) == ("kai-cto/ci.py", "kai-cto")
    assert got["reads"] == [{"said": "notes", "leads": str((asking.root / "notes").resolve())}]
    assert not asking.book.exists()


def test_a_grant_needs_the_token_the_origin_and_our_own_page(asking) -> None:
    body = {"sha256": asking.sha(), "needs": _NEEDS}
    grant = f"{asking.base}{asking.url}/grant"
    assert _req(grant, method="POST", headers={"Origin": asking.base}, data=body)[0] == 403
    assert _req(grant, method="POST", headers={"X-Conclave-CSRF": asking.srv.csrf_token}, data=body)[0] == 403
    foreign = {**asking.auth, "Origin": "http://evil.example.com"}
    assert _req(grant, method="POST", headers=foreign, data=body)[0] == 403
    assert _req(grant, method="DELETE", headers={"Origin": asking.base})[0] == 403
    source = f"{asking.base}{asking.url}/source"
    assert _req(source, headers={"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert _req(source, headers={"Origin": "http://evil.example.com"})[0] == 403
    assert not asking.book.exists()


def test_a_stale_hash_or_other_needs_are_refused_and_nothing_is_stored(asking) -> None:
    for needs, digest in (
        (_NEEDS, "0" * 64),
        ({**_NEEDS, "network": []}, None),
        ({**_NEEDS, "secrets": ["API_TOKEN"]}, None),
    ):
        code, got = asking.allow(needs, digest)
        assert (code, got["error"]["code"]) == (409, "source_changed")
    seen = asking.sha()
    asking.script.write_text(_BODY + "# more\n", encoding="utf-8")
    assert asking.allow(digest=seen)[0] == 409
    assert not asking.book.exists()


def test_a_grant_keeps_the_bytes_just_read_and_runs_the_sticker(asking) -> None:
    code, got = asking.allow()
    assert (code, got) == (200, {"granted": True})
    [kept] = json.loads(asking.book.read_text(encoding="utf-8"))["grants"]
    assert (kept["text"], kept["sha256"], kept["needs"], kept["file"], kept["project_id"]) == (
        _BODY, asking.sha(), _NEEDS, "kai-cto/ci.py", asking.pid)
    assert asking.view()["status"] == "ok"
    assert asking.call("GET", f"{asking.url}/source")[1]["granted"] is True


def test_withdrawal_blocks_every_sticker_of_the_script_at_once(asking) -> None:
    shared = ProjectBoardStore(asking.root, asking.pid)
    twin = asking.hang(store=shared, key=asking.pid, by="kai-cto")
    assert asking.allow()[0] == 200
    assert asking.view()["status"] == "ok"
    assert asking.view(asking.shared, twin)["status"] == "ok"
    asking.srv.refresher.stop()  # no worker: what follows is what the request itself did
    assert asking.withdraw() == (200, {"granted": False})
    for board, item in ((asking.board, asking.item), (asking.shared, twin)):
        live = asking.call("GET", board)[1]["live"][item]
        assert (live["status"], live["reason"]["code"]) == ("blocked", "needs_grant")
    assert json.loads(asking.book.read_text(encoding="utf-8"))["grants"] == []


def test_a_sticker_of_the_shared_board_can_be_granted(asking) -> None:
    shared = ProjectBoardStore(asking.root, asking.pid)
    twin = asking.hang(store=shared, key=asking.pid, by="kai-cto")
    assert asking.allow(path=f"{asking.shared}/items/{twin}")[0] == 200
    assert asking.view(asking.shared, twin)["status"] == "ok"


def test_changes_are_told_against_the_last_grant_and_against_what_was_shown(asking) -> None:
    asking.allow()
    asking.script.write_text(_BODY + "# added\n", encoding="utf-8")
    got = asking.call("GET", f"{asking.url}/source")[1]
    assert (got["granted"], got["had_grant"], got["compared"]) == (False, True, "grant")
    assert "+# added" in got["changed"] and got["before"] == _NEEDS
    seen = got["sha256"]
    asking.script.write_text(_BODY + "# other\n", encoding="utf-8")
    got = asking.call("GET", f"{asking.url}/source?since={seen}")[1]
    assert got["compared"] == "shown"
    assert "-# added" in got["changed"] and "+# other" in got["changed"]
    # A change of line ends alone is a change too.
    asking.script.write_bytes(_BODY.replace("\n", "\r\n").encode())
    assert "\r" in asking.call("GET", f"{asking.url}/source")[1]["changed"]


@pytest.mark.parametrize("linked", ["file", "folder"])
def test_a_linked_script_is_not_found(asking, tmp_path: Path, linked: str) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "ci.py").write_text(_BODY, encoding="utf-8")
    asking.script.unlink()
    if linked == "file":
        asking.script.symlink_to(elsewhere / "ci.py")
    else:
        asking.script.parent.rmdir()
        asking.script.parent.symlink_to(elsewhere)
    assert asking.call("GET", f"{asking.url}/source")[0] == 404
    assert asking.call("POST", f"{asking.url}/grant", {"sha256": "0" * 64, "needs": _NEEDS})[0] == 404
    assert not asking.book.exists()


def test_what_may_not_be_granted_is_refused_with_its_own_code(asking, monkeypatch) -> None:
    def refused(item_id: str, needs=_NEEDS) -> str:
        code, got = asking.allow(needs, path=f"{asking.board}/items/{item_id}")
        assert code == 400, got
        return got["error"]["code"]

    assert refused(asking.hang({}), {}) == "no_needs"
    assert refused(asking.hang({"network": ["localhost"]}), {"network": ["localhost"]}) == "bad_needs"
    assert refused(asking.hang({"read": ["../out"]}), {"read": ["../out"]}) == "bad_needs"
    builtin = _data_sticker(asking.root, monkeypatch)
    assert refused(builtin) == "builtin"
    assert asking.call("GET", f"{asking.board}/items/{builtin}/source") == (
        200, {"builtin": "fake", "about": "fake"})
    theirs = asking.hang()
    board = asking.store.durable_path("kai-cto")
    saved = json.loads(board.read_text(encoding="utf-8"))
    next(it for it in saved["items"] if it["id"] == theirs)["by"] = "sage-cto"
    board.write_text(json.dumps(saved), encoding="utf-8")
    assert refused(theirs) == "bad_source"
    asking.script.write_bytes(b"print(1) # \xff\n")
    assert refused(asking.item) == "not_text"
    assert asking.call("GET", f"{asking.url}/source")[1]["error"]["code"] == "not_text"
    assert asking.call("GET", f"{asking.board}/items/itm_none/source")[0] == 404
    assert asking.call("GET", f"/api/projects/nope/boards/kai-cto/items/{asking.item}/source")[0] == 404
    code, got = asking.call("POST", f"{asking.url}/grant", {"sha256": 1, "needs": _NEEDS})
    assert (code, got["error"]["code"]) == (400, "invalid")
    assert not asking.book.exists()


@pytest.mark.parametrize(("name", "body", "said"), [
    ("ci.py", b"# coding: latin-1\nprint(1)\n", "coding"),
    ("ci.sh", b"echo 1\r\n", "LF line ends"),
])
def test_what_would_not_run_as_shown_is_neither_shown_nor_granted(asking, name, body, said) -> None:
    (asking.script.parent / name).write_bytes(body)
    board = asking.store.durable_path("kai-cto")
    saved = json.loads(board.read_text(encoding="utf-8"))
    next(it for it in saved["items"] if it["id"] == asking.item)["source"]["file"] = f"kai-cto/{name}"
    board.write_text(json.dumps(saved), encoding="utf-8")
    digest = hashlib.sha256(body).hexdigest()
    for code, got in (asking.call("GET", f"{asking.url}/source"), asking.allow(digest=digest)):
        assert (code, got["error"]["code"]) == (400, "not_as_shown"), got
        assert said in got["error"]["detail"]
    assert not asking.book.exists()


def _runs_another_file(asking, name: str = "other.py") -> None:
    (asking.script.parent / name).write_text(_BODY, encoding="utf-8")
    board = asking.store.durable_path("kai-cto")
    saved = json.loads(board.read_text(encoding="utf-8"))
    next(it for it in saved["items"] if it["id"] == asking.item)["source"]["file"] = f"kai-cto/{name}"
    board.write_text(json.dumps(saved), encoding="utf-8")


def test_a_withdrawal_names_the_file_that_was_shown(asking) -> None:
    assert asking.allow()[0] == 200
    _runs_another_file(asking)
    assert asking.allow()[0] == 200  # the other file has a grant too
    code, got = asking.withdraw("kai-cto/ci.py")
    assert (code, got["error"]["code"]) == (409, "source_changed")
    kept = json.loads(asking.book.read_text(encoding="utf-8"))["grants"]
    assert sorted(g["file"] for g in kept) == ["kai-cto/ci.py", "kai-cto/other.py"]
    assert asking.withdraw("kai-cto/other.py") == (200, {"granted": False})
    [left] = json.loads(asking.book.read_text(encoding="utf-8"))["grants"]
    assert left["file"] == "kai-cto/ci.py"


def test_a_withdrawal_that_names_no_file_withdraws_nothing(asking) -> None:
    assert asking.allow()[0] == 200
    for body in (None, {}, {"file": 1}):
        code, got = asking.call("DELETE", f"{asking.url}/grant", body)
        assert code == 400, got
    assert len(json.loads(asking.book.read_text(encoding="utf-8"))["grants"]) == 1


def test_a_damaged_book_is_said_and_left_alone(asking) -> None:
    asking.book.parent.mkdir(parents=True, exist_ok=True)
    asking.book.write_text("{broken", encoding="utf-8")
    for code, got in (asking.allow(), asking.withdraw()):
        assert (code, got["error"]["code"]) == (500, "grants_damaged")
    assert asking.book.read_text(encoding="utf-8") == "{broken"


def test_a_missing_sandbox_comes_with_the_command_that_installs_it(asking, monkeypatch) -> None:
    def missing(*a, **k):
        raise sandbox.RunRefused("sandbox_missing", "srt is not on PATH")

    monkeypatch.setattr(runner, "run_sandboxed", missing)
    asking.allow()
    reason = asking.view()["reason"]
    assert reason["code"] == "sandbox_missing"
    assert reason["install"] == f"npm i -g @anthropic-ai/sandbox-runtime@{sandbox.SRT_VERSION}"


def test_the_result_of_a_run_that_outlives_its_grant_is_dropped(asking, monkeypatch) -> None:
    started, release = threading.Event(), threading.Event()

    def slow(*a, **k):
        started.set()
        assert release.wait(5)
        return '{"show": "number", "value": 1}'

    monkeypatch.setattr(runner, "run_sandboxed", slow)
    asking.allow()
    assert started.wait(5)
    assert asking.withdraw()[0] == 200
    release.set()
    live = asking.view()
    assert (live["status"], live["result"], live["reason"]["code"]) == ("blocked", None, "needs_grant")


def test_a_read_path_through_a_link_cannot_be_granted(asking) -> None:
    seen = {**_NEEDS, "read": ["seen"]}
    (asking.root / "seen").symlink_to(asking.root / "notes")
    url = f"{asking.board}/items/{asking.hang(seen)}"
    for code, got in (asking.call("GET", f"{url}/source"), asking.allow(seen, path=url)):
        assert (code, got["error"]["code"]) == (400, "bad_needs")
        assert str((asking.root / "notes").resolve()) in got["error"]["detail"]
    assert not asking.book.exists()


@pytest.mark.parametrize(("broken", "code"), [
    ("gone", "not_found"), ("linked", "not_found"), ("bytes", "not_text"),
    ("no_needs", "no_needs"), ("bad_needs", "bad_needs"), ("bad_source", "bad_source"),
])
def test_a_grant_can_be_withdrawn_when_the_script_cannot_be_shown(
    asking, tmp_path: Path, broken: str, code: str
) -> None:
    assert asking.allow()[0] == 200
    asking.view()
    board = asking.store.durable_path("kai-cto")
    saved = json.loads(board.read_text(encoding="utf-8"))
    source = next(it for it in saved["items"] if it["id"] == asking.item)["source"]
    if broken == "gone":
        asking.script.unlink()
    elif broken == "linked":
        asking.script.rename(tmp_path / "moved.py")
        asking.script.symlink_to(tmp_path / "moved.py")
    elif broken == "bytes":
        asking.script.write_bytes(b"print(1) # \xff\n")
    elif broken == "no_needs":
        source["needs"] = {}
    elif broken == "bad_needs":
        source["needs"] = {"network": ["localhost"]}
    else:
        source["every"] = "never"
    board.write_text(json.dumps(saved), encoding="utf-8")
    status, got = asking.call("GET", f"{asking.url}/source")
    assert status == 200, got
    assert (got["file"], got["had_grant"], got["unshown"]["code"]) == ("kai-cto/ci.py", True, code)
    assert "text" not in got and "sha256" not in got
    assert asking.withdraw() == (200, {"granted": False})
    assert json.loads(asking.book.read_text(encoding="utf-8"))["grants"] == []
    assert asking.call("GET", f"{asking.url}/source")[0] != 200  # and with no grant, as before


def test_a_script_that_asks_for_nothing_has_nothing_to_show_for_a_grant(asking) -> None:
    status, got = asking.call("GET", f"{asking.board}/items/{asking.hang({})}/source")
    assert (status, got["error"]["code"]) == (400, "no_needs")
