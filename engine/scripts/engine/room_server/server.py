"""engine/room_server/server.py — loopback 127.0.0.1 HTTP API, CSRF guard, SSE & jailed static."""
from __future__ import annotations

import json
import mimetypes
import queue
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import yaml

from engine.avatar_render import SHIPPED_KIT, render_advisor_svg
from engine.live import access
from engine.room_server.refresher import LiveRefresher
from engine.room_server.security import (
    LOOPBACK_HOSTS,
    is_valid_host,
    is_valid_origin,
    resolve_jailed_asset,
    validate_csrf,
)
from engine.room_server.watcher import FileChangeWatcher
from enginelib import advisors
from enginelib.board import (
    BoardDamagedError,
    BoardItem,
    BoardStore,
    TerritoryError,
    format_iso,
    utc_now,
)
from enginelib.board.avatar import load_manifest, resolve_pose
from enginelib.board.files import explain, validated
from enginelib.board.grants import GrantBook
from enginelib.board.live import Needs, ScriptSource
from enginelib.board.live_cache import about_value
from enginelib.board.personality_avatar import (
    find_personality_path,
    resolve_advisor_avatar_readonly,
    resolve_custom_layers,
)
from enginelib.board.project_store import ProjectBoardStore
from enginelib.board.registry import ProjectEntry, RoomRegistry, ensure_project_meta
from enginelib.board.state import CANONICAL_STATES, STATE_COLORS, resolve_station_state
from enginelib.board.validators import validate_advisor_slug

#: `/api/projects/<pid>/boards/<advisor>…` or `/api/projects/<pid>/board…` (the shared one).
_BOARD_ROUTE_RE = re.compile(
    r"^/api/projects/(?P<pid>[^/]+)/(?:boards/(?P<advisor>[^/]+)|board)(?P<rest>(?:/[^/]+)*)$"
)
_AVATAR_ASSET_RE = re.compile(r"^/assets/avatars/([^/]+)/([^/]+)/(.+)$")
_SVG1_KIT_ASSET_RE = re.compile(r"^/assets/svg1-kit/(.+)$")

_AVATAR_ALLOWED_EXTS = frozenset({".png", ".webp", ".jpg", ".jpeg", ".svg", ".yaml"})
_UI_ALLOWED_EXTS = frozenset({".html", ".js", ".mjs", ".css", ".svg", ".png", ".webp", ".json", ".woff2"})

_MAX_BODY_BYTES = 256 * 1024
_USER_ITEM_FIELDS = ("title", "body", "checklist", "color")

_CSP_HEADER = (
    "default-src 'self'; img-src 'self' data: blob:; "
    "connect-src 'self'; object-src 'none'; frame-ancestors 'none'"
)
#: An SVG opened on its own is a document: nothing in it may load or run.
_SVG_CSP_HEADER = "default-src 'none'; style-src 'unsafe-inline'; sandbox"


_STATUS_CODES = {
    400: "invalid",
    403: "forbidden",
    404: "not_found",
    409: "board_damaged",
    413: "too_large",
    500: "failed",
}


def _problem(code: str, detail: str) -> dict[str, str]:
    """What went wrong, for a UI that words it in the reader's language: a code, then the facts."""
    return {"code": code, "detail": detail}


class _HttpError(Exception):
    def __init__(self, code: int, message: str) -> None:
        self.code = code
        super().__init__(message)


@dataclass(frozen=True)
class _Route:
    project: ProjectEntry
    store: BoardStore
    key: str
    advisor: str | None  # None on the shared board
    rest: tuple[str, ...]


class RoomServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler_cls: type[BaseHTTPRequestHandler],
        *,
        registry: RoomRegistry,
        watcher: FileChangeWatcher,
        csrf_token: str,
        project_only: Path | None,
        ui_dir: Path,
        svg1_kit_dir: Path,
    ) -> None:
        self.registry = registry
        self.watcher = watcher
        self.csrf_token = csrf_token
        self.project_only = project_only
        self.ui_dir = ui_dir
        self.svg1_kit_dir = svg1_kit_dir
        self.shown = access.Shown()
        # Before the bind: a failed one calls `server_close`.
        self.refresher = LiveRefresher(lambda: _projects_for_server(self), watcher)
        super().__init__(server_address, handler_cls)
        self.refresher.start()

    def server_close(self) -> None:
        self.refresher.stop()
        self.watcher.stop()
        super().server_close()


def _projects_for_server(server: RoomServer) -> list[ProjectEntry]:
    if server.project_only is not None:
        meta = ensure_project_meta(server.project_only)
        data_root = str(server.project_only.resolve())
        recorded = next(
            (p.code_root for p in server.registry.list_projects() if p.data_root == data_root),
            None,
        )
        return [
            ProjectEntry(
                project_id=meta.project_id,
                name=server.project_only.parent.name,
                data_root=str(server.project_only.resolve()),
                code_root=recorded,
                registered_at=format_iso(utc_now()),
                last_seen_at=format_iso(utc_now()),
            )
        ]
    return server.registry.list_projects()


def _find_project(server: RoomServer, project_id: str) -> ProjectEntry | None:
    return next((p for p in _projects_for_server(server) if p.project_id == project_id), None)


def _station_ids(data_root: Path) -> list[str]:
    """Who stands in the room: everyone with a board, and every hire with a persona."""
    hired = advisors.registry_advisors(data_root / ".claude" / "skills")
    with_persona = {a for a in hired if find_personality_path(a, data_root).is_file()}
    return sorted(with_persona.union(BoardStore(data_root).list_boards()))


def _avatars_dir(data_root: Path, advisor_id: str) -> Path:
    """What `/assets/avatars/<pid>/<advisor>/…` serves."""
    return data_root / "agent-memory" / "advisors" / "avatars" / advisor_id


def _pack_poses(advisor_id: str, data_root: Path, pack_path: str) -> dict[str, str]:
    """`state -> path under /assets/avatars/<pid>/<advisor>/` for all 16 states, fallbacks applied."""
    jail = _avatars_dir(data_root, advisor_id)
    pack_dir = data_root / pack_path  # an absolute pack path wins the join
    manifest = load_manifest(pack_dir)
    if manifest.format == "modular_svg":
        raise ValueError(f"{pack_path}: a pack needs pose files, not a recipe")
    poses: dict[str, str] = {}
    for state in CANONICAL_STATES:
        _state, rel = resolve_pose(manifest, state)
        target = (pack_dir / rel).resolve()
        if not target.is_relative_to(jail.resolve()):
            raise ValueError(f"pose {rel} is outside agent-memory/advisors/avatars/{advisor_id}/")
        served = target.relative_to(jail.resolve()).as_posix()
        if resolve_jailed_asset(jail, served, allowed_exts=_AVATAR_ALLOWED_EXTS) is None:
            raise ValueError(f"pose file is missing or is not an image: {rel}")
        poses[state] = served
    return poses


def _serialize_avatar(advisor_id: str, data_root: Path, avatar: Any) -> dict[str, Any]:
    payload = avatar.model_dump(mode="json", exclude={"error"})
    problems: list[str] = []
    resolved = resolve_custom_layers(advisor_id, data_root, avatar, problems=problems)
    payload["custom_layers"] = [
        {
            "layer": spec.layer,
            "mode": spec.mode,
            "file": spec.file,
            "states": spec.states,
            "svg": svg,
        }
        for spec, svg in resolved
    ]
    payload["poses"] = None
    pack_error = ""
    if avatar.format == "custom":
        try:
            payload["poses"] = _pack_poses(advisor_id, data_root, avatar.path or "")
        except (OSError, ValueError, yaml.YAMLError) as exc:
            pack_error = explain(exc) if isinstance(exc, ValueError) else str(exc)
    error = None
    if pack_error:
        error = _problem("avatar_damaged", pack_error)
    elif avatar.error:
        error = _problem("avatar_damaged", avatar.error)
    elif problems:
        error = _problem("avatar_layer_skipped", "; ".join(problems))
    return {"avatar": payload, "avatar_error": error}


def _last_board_update(items: list[Any]) -> str | None:
    return max((it.updated_at for it in items if it.updated_at), default=None)


def _items_payload(view: Any) -> dict[str, Any]:
    """The part a personal and a shared board have in common."""
    dumped = view.model_dump(
        mode="json",
        include={"theme", "items", "positions", "default_session_ttl_hours"},
    )
    return {
        **dumped,
        "damaged": _problem("board_damaged", view.damaged) if view.damaged else None,
        "counts": {
            "permanent": sum(1 for it in view.items if it.scope == "permanent"),
            "session": sum(1 for it in view.items if it.scope == "session"),
            "user_stickies": view.user_sticky_count,
            "archived": view.archived_count,
            "expired_unread": view.expired_unread_count,
        },
        "last_board_update_at": _last_board_update(view.items),
    }


def _load_pruned(store: BoardStore, key: str) -> Any:
    """Expired notes are counted before the board is shown, or nobody learns they burned."""
    try:
        store.prune_expired(key)
    except BoardDamagedError:
        pass  # load_merged reports it
    return store.load_merged(key)


def _station_payload(
    proj: ProjectEntry, advisor: str, sessions: list[Any], refresher: LiveRefresher
) -> dict[str, Any]:
    root = Path(proj.data_root)
    avatar, card = resolve_advisor_avatar_readonly(advisor, root)
    store = BoardStore(root)
    view = _load_pruned(store, advisor)
    resolved = resolve_station_state(
        [s for s in sessions if s.project_id == proj.project_id and s.advisor == advisor],
        view.state,
        hold=view.hold,
        now=utc_now(),
    )
    return {
        "project_id": proj.project_id,
        "team_name": proj.name,
        "advisor": advisor,
        "name": card.get("Name") or advisor,
        "role": card.get("Role") or "",
        "emoji": card.get("Emoji") or "",
        "state": {
            "effective_state": resolved.effective_state,
            "auto_state": resolved.auto_state,
            "source": resolved.source,
            "speech": resolved.speech,
            "is_active": resolved.is_active,
            "is_quiet": resolved.is_quiet,
            "quiet_minutes": resolved.quiet_minutes,
            "session_count": resolved.active_session_count,
            "last_heartbeat_at": resolved.last_heartbeat_at,
            "state_updated_at": resolved.state_updated_at,
            "ended": resolved.ended,
        },
        **_items_payload(view),
        "live": refresher.live_views(proj.project_id, store, advisor, view.items),
        **_serialize_avatar(advisor, root, avatar),
        "error": None,
    }


def _project_board_payload(proj: ProjectEntry, refresher: LiveRefresher) -> dict[str, Any]:
    store = ProjectBoardStore(Path(proj.data_root), proj.project_id)
    view = _load_pruned(store, store.project_id)
    payload = _items_payload(view)
    payload["live"] = refresher.live_views(proj.project_id, store, store.project_id, view.items)
    payload["summary"] = (
        {"body": "", "by": "", "updated_at": None}
        if payload["damaged"]
        else store.summary().model_dump(mode="json")
    )
    return {"project_id": proj.project_id, **payload, "error": None}


def _build_room_payload(server: RoomServer) -> dict[str, Any]:
    sessions = server.registry.load().sessions
    teams: list[dict[str, Any]] = []
    stations: list[dict[str, Any]] = []

    for proj in _projects_for_server(server):
        root = Path(proj.data_root)
        team: dict[str, Any] = {
            "project_id": proj.project_id,
            "name": proj.name,
            "data_root": proj.data_root,
            "available": root.is_dir(),
            "project_board": None,
        }
        teams.append(team)
        if not team["available"]:
            continue
        # One at a time: whatever is wrong with one board stays on that board.
        try:
            team["project_board"] = _project_board_payload(proj, server.refresher)
        except (OSError, ValueError) as exc:
            team["project_board"] = {
                "project_id": proj.project_id,
                "error": _problem("failed", explain(exc)),
            }
        for adv in _station_ids(root):
            try:
                stations.append(_station_payload(proj, adv, sessions, server.refresher))
            except (OSError, ValueError) as exc:
                stations.append(
                    {
                        "project_id": proj.project_id,
                        "team_name": proj.name,
                        "advisor": adv,
                        "name": adv,
                        "error": _problem("failed", explain(exc)),
                    }
                )
    return {
        "state_colors": STATE_COLORS,
        "teams": teams,
        "stations": stations,
    }


def _placeholder_html(csrf: str) -> bytes:
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'/>"
        f"<meta name='conclave-csrf' content='{csrf}'/>"
        "<title>Conclave Corkboard Room</title></head>"
        "<body><h1>Conclave Corkboard Room API ready</h1>"
        "<p>Pre-built UI bundle not found at engine/assets/room_ui/ yet.</p>"
        "</body></html>"
    ).encode()


class _RoomRequestHandler(BaseHTTPRequestHandler):
    server: RoomServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def handle(self) -> None:
        # Browsers open spare connections and reset the unused ones, while the request line is
        # still being read, outside `_guarded`. A client that left is not a server error.
        try:
            super().handle()
        except ConnectionError:
            self.close_connection = True

    def _bound_port(self) -> int:
        return int(self.server.server_address[1])

    def _check_host(self) -> bool:
        if not is_valid_host(self.headers.get("Host"), self._bound_port()):
            self._refuse(403, "invalid Host header")
            return False
        return True

    def _check_mutation_auth(self) -> bool:
        if not is_valid_origin(self.headers.get("Origin"), self._bound_port()):
            self._refuse(403, "missing or mismatched Origin header")
            return False
        if not validate_csrf(self.server.csrf_token, self.headers.get("X-Conclave-CSRF")):
            self._refuse(403, "invalid CSRF token")
            return False
        return True

    def _check_same_origin(self) -> None:
        """A GET of our own page sends no Origin; a foreign page sends its own, or says so."""
        origin = self.headers.get("Origin")
        if origin is not None and not is_valid_origin(origin, self._bound_port()):
            raise _HttpError(403, "mismatched Origin header")
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            raise _HttpError(403, "cross-site request")

    def _read_json(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            raise _HttpError(400, "invalid Content-Length") from None
        if length > _MAX_BODY_BYTES:
            raise _HttpError(413, f"body exceeds {_MAX_BODY_BYTES} bytes")
        if length <= 0:
            return {}
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except ValueError:
            raise _HttpError(400, "body is not valid JSON") from None
        if not isinstance(data, dict):
            raise _HttpError(400, "JSON body must be an object")
        return data

    def _refuse(self, status: int, detail: str, code: str | None = None) -> None:
        self._send_json(status, {"error": _problem(code or _STATUS_CODES[status], detail)})

    def _send_json(self, code: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(code, "application/json; charset=utf-8", body, no_store=True)

    def _send_bytes(
        self, code: int, content_type: str, body: bytes, *, no_store: bool = False
    ) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        svg = content_type.startswith("image/svg")
        self.send_header("Content-Security-Policy", _SVG_CSP_HEADER if svg else _CSP_HEADER)
        if no_store:
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _guarded(self, handle: Callable[[str], None], *, mutation: bool) -> None:
        """Run a handler; every refusal and failure becomes a JSON answer, never a dropped line."""
        if not self._check_host() or (mutation and not self._check_mutation_auth()):
            return
        try:
            handle(unquote(urlparse(self.path).path))
        except _HttpError as exc:
            self._refuse(exc.code, str(exc))
        except access.AccessRefused as exc:
            self._refuse(exc.status, str(exc), exc.code)
        except TerritoryError as exc:
            self._refuse(403, str(exc), "territory")
        except BoardDamagedError as exc:
            self._refuse(409, str(exc))
        except KeyError as exc:
            self._refuse(404, str(exc.args[0]) if exc.args else "not found")
        except (ValueError, TypeError) as exc:
            self._refuse(400, explain(exc))
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (OSError, RuntimeError) as exc:
            self._refuse(500, str(exc))

    def _project(self, project_id: str) -> ProjectEntry:
        proj = _find_project(self.server, project_id)
        if proj is None or not Path(proj.data_root).is_dir():
            raise _HttpError(404, "project not found")
        return proj

    def _board_route(self, route: str) -> _Route | None:
        """Resolve a board URL to its store. An advisor nobody hired has no board to open."""
        m = _BOARD_ROUTE_RE.match(route)
        if m is None:
            return None
        proj = self._project(m["pid"])
        root = Path(proj.data_root)
        rest = tuple(m["rest"].split("/")[1:])
        if m["advisor"] is None:
            store = ProjectBoardStore(root, proj.project_id)
            return _Route(proj, store, store.project_id, None, rest)
        advisor = validate_advisor_slug(m["advisor"])
        if advisor not in _station_ids(root):
            raise _HttpError(404, "advisor not found")
        return _Route(proj, BoardStore(root), advisor, advisor, rest)

    def do_GET(self) -> None:  # noqa: N802
        self._guarded(self._get, mutation=False)

    def do_POST(self) -> None:  # noqa: N802
        self._guarded(self._post, mutation=True)

    def do_PATCH(self) -> None:  # noqa: N802
        self._guarded(self._patch, mutation=True)

    def do_DELETE(self) -> None:  # noqa: N802
        self._guarded(self._delete, mutation=True)

    def _get(self, route: str) -> None:
        if route == "/api/room":
            self._send_json(200, _build_room_payload(self.server))
            return
        if route == "/api/events":
            # An open stream is an open page, and an open page makes sources run.
            self._check_same_origin()
            self._handle_sse()
            return

        board = self._board_route(route)
        if board is not None:
            self._get_board(board)
            return

        m = _AVATAR_ASSET_RE.match(route)
        if m:
            rel = m.group(3)
            proj = self._project(m.group(1))
            slug = validate_advisor_slug(m.group(2))
            jail = _avatars_dir(Path(proj.data_root), slug)
            resolved = resolve_jailed_asset(jail, rel, allowed_exts=_AVATAR_ALLOWED_EXTS)
            if resolved is None:
                self._refuse(404, "asset not found")
                return
            ctype = mimetypes.guess_type(resolved.name)[0] or "application/octet-stream"
            self._send_bytes(200, ctype, resolved.read_bytes())
            return

        m = _SVG1_KIT_ASSET_RE.match(route)
        if m:
            rel = m.group(1)
            resolved = resolve_jailed_asset(
                self.server.svg1_kit_dir,
                rel,
                allowed_exts=frozenset({".js", ".mjs", ".md", ".html"}),
                check_raster_magic=False,
            )
            if resolved is None:
                self._refuse(404, "kit asset not found")
                return
            ctype = mimetypes.guess_type(resolved.name)[0] or "application/javascript"
            self._send_bytes(200, ctype, resolved.read_bytes())
            return

        if route.startswith("/api/"):
            raise _HttpError(404, "not found")
        self._serve_spa(route)

    def _get_board(self, r: _Route) -> None:
        if r.rest == ("archive",):
            events = r.store.read_archive(r.key)
            self._send_json(200, {"events": [ev.model_dump(mode="json") for ev in events]})
        elif r.rest == ("avatar.svg",) and r.advisor:
            qs = parse_qs(urlparse(self.path).query)
            svg = render_advisor_svg(
                r.advisor,
                r.store.data_root,
                state=(qs.get("state") or ["working"])[0],
                grid=(qs.get("grid") or ["0"])[0] in ("1", "true", "yes"),
            )
            self._send_bytes(200, "image/svg+xml; charset=utf-8", svg.encode("utf-8"))
        elif len(r.rest) == 3 and r.rest[0] == "items" and r.rest[2] == "source":
            self._check_same_origin()  # a script is for our own page to read
            since = parse_qs(urlparse(self.path).query).get("since", [""])[0]
            self._send_json(200, self._source_view(r, since))
        elif r.rest:
            raise _HttpError(404, "not found")
        else:
            sessions = self.server.registry.load().sessions
            self._send_json(
                200,
                _station_payload(r.project, r.advisor, sessions, self.server.refresher)
                if r.advisor
                else _project_board_payload(r.project, self.server.refresher),
            )

    def _data_sticker(self, r: _Route) -> tuple[BoardItem, Any, Any]:
        """The item of a grant route, and whom it runs for."""
        found = self.server.refresher.lookup(r.project.project_id, r.key, r.rest[1])
        if found is None:
            raise _HttpError(404, "data sticker not found")
        if isinstance(found, dict):
            raise access.AccessRefused(400, found["code"], found["detail"])
        item, source, subject = found
        # The runner refuses it too: a grant here would allow nothing.
        if isinstance(source, ScriptSource) and item.by not in ("", subject.advisor):
            raise access.AccessRefused(
                400, "bad_source", f"the sticker of {item.by} cannot run this script"
            )
        return item, source, subject

    def _source_view(self, r: _Route, since: str) -> dict[str, Any]:
        try:
            _item, source, subject = self._data_sticker(r)
            return access.describe(subject, source, self.server.shown, since)
        except access.AccessRefused as exc:
            project = r.project.project_id
            file = self.server.refresher.script_file(project, r.key, r.rest[1])
            if file is None or GrantBook().last(project, r.project.data_root, file) is None:
                raise
            return access.unshown(file, exc)

    def _allow(self, r: _Route) -> None:
        body = self._read_json()
        sha256 = body.get("sha256")
        if not isinstance(sha256, str):
            raise _HttpError(400, "sha256 must be a string")
        asked = body.get("needs")
        if not isinstance(asked, dict):
            raise _HttpError(400, "needs must be an object")
        needs = validated(Needs, asked)
        _item, source, subject = self._data_sticker(r)
        try:
            file = access.allow(subject, source, sha256, needs)
        except BoardDamagedError as exc:
            raise access.AccessRefused(500, "grants_damaged", str(exc)) from None
        self.server.refresher.access_changed(subject.project_id, file, withdrawn=False)
        self._send_json(200, {"granted": True})

    def _withdraw(self, r: _Route) -> None:
        # Taking back needs no runnable sticker and no readable script: only the file's name.
        shown = self._read_json().get("file")
        if not isinstance(shown, str):
            raise _HttpError(400, "file must be a string")
        project = r.project.project_id
        file = self.server.refresher.script_file(project, r.key, r.rest[1])
        if file is None:
            self._data_sticker(r)  # says what is wrong: no such sticker, or one that cannot run
            raise access.AccessRefused(400, "builtin", "a built-in needs no grant")
        if file != shown:
            raise access.AccessRefused(409, "source_changed", "the sticker now runs another script")
        try:
            GrantBook().revoke(project, r.project.data_root, file)
        except BoardDamagedError as exc:
            raise access.AccessRefused(500, "grants_damaged", str(exc)) from None
        self.server.refresher.access_changed(project, file, withdrawn=True)
        self._send_json(200, {"granted": False})

    def _serve_spa(self, route: str) -> None:
        ui_dir = self.server.ui_dir
        if route not in ("/", "/index.html"):
            rel = route.lstrip("/")
            resolved = resolve_jailed_asset(
                ui_dir, rel, allowed_exts=_UI_ALLOWED_EXTS, check_raster_magic=False
            )
            if resolved is not None:
                ctype = mimetypes.guess_type(resolved.name)[0] or "application/octet-stream"
                self._send_bytes(200, ctype, resolved.read_bytes())
                return

        index_file = ui_dir / "index.html"
        if index_file.is_file():
            html = index_file.read_text(encoding="utf-8")
            meta = f'<meta name="conclave-csrf" content="{self.server.csrf_token}">'
            if "</head>" in html:
                html = html.replace("</head>", f"{meta}</head>", 1)
            else:
                html = meta + html
            self._send_bytes(200, "text/html; charset=utf-8", html.encode("utf-8"))
            return
        self._send_bytes(
            200, "text/html; charset=utf-8", _placeholder_html(self.server.csrf_token)
        )

    def _handle_sse(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        q = self.server.watcher.subscribe()
        try:
            self.wfile.write(b": connected\n\n")
            self.wfile.flush()
            while True:
                try:
                    ev = q.get(timeout=15.0)
                    data = json.dumps(ev, ensure_ascii=False)
                    msg = f"id: {ev['id']}\nevent: {ev['event']}\ndata: {data}\n\n"
                    self.wfile.write(msg.encode("utf-8"))
                    self.wfile.flush()
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.server.watcher.unsubscribe(q)

    def _mutable(self, route: str) -> _Route:
        board = self._board_route(route)
        if board is None:
            raise _HttpError(404, "not found")
        return board

    def _post(self, route: str) -> None:
        r = self._mutable(route)
        if r.rest == ("viewed",):
            self._send_json(200, r.store.mark_viewed(r.key).model_dump(mode="json"))
        elif r.rest == ("items",):
            body = self._read_json()
            ts = format_iso(utc_now())
            item = validated(
                BoardItem,
                {
                    "color": "sky",
                    **{k: body[k] for k in _USER_ITEM_FIELDS if body.get(k) is not None},
                    "id": "",
                    "scope": body.get("scope", "permanent"),
                    "author": "user",
                    "kind": body.get("kind", "sticky"),
                    "created_at": ts,
                    "updated_at": ts,
                },
            )
            at = None
            if body.get("x") is not None and body.get("y") is not None:
                at = (float(body["x"]), float(body["y"]))
            stored, _warnings = r.store.pin_item(r.key, item, at=at, actor="user")
            self._send_json(201, stored.model_dump(mode="json"))
        elif len(r.rest) == 3 and r.rest[0] == "items" and r.rest[2] == "comments":
            text = self._read_json().get("body")
            if not isinstance(text, str):
                raise _HttpError(400, "body must be a string")
            # From this server's cache, never from the request.
            about = about_value(r.store, r.key, r.rest[1])
            comment = r.store.add_comment(
                r.key, r.rest[1], by="user", body=text, actor="user", about=about
            )
            self._send_json(201, comment.model_dump(mode="json"))
        elif len(r.rest) == 3 and r.rest[0] == "items" and r.rest[2] == "reactions":
            emoji = str(self._read_json().get("emoji") or "")
            reacted = r.store.react(r.key, r.rest[1], emoji, by="user", actor="user")
            self._send_json(201, reacted.model_dump(mode="json"))
        elif len(r.rest) == 3 and r.rest[0] == "items" and r.rest[2] == "refresh":
            if not self.server.refresher.request(r.project.project_id, r.key, r.rest[1]):
                raise _HttpError(404, "data sticker not found")
            self._send_json(202, {"queued": True})
        elif len(r.rest) == 3 and r.rest[0] == "items" and r.rest[2] == "grant":
            self._allow(r)
        else:
            raise _HttpError(404, "not found")

    def _patch(self, route: str) -> None:
        r = self._mutable(route)
        body = self._read_json()
        if r.rest == ("layout",):
            patches = body.get("patches")
            if not isinstance(patches, list):
                raise _HttpError(400, "patches must be a list")
            moved, warnings = r.store.place_items(r.key, patches, actor="user")
            self._send_json(
                200,
                {
                    "positions": {k: v.model_dump(mode="json") for k, v in moved.items()},
                    "warnings": warnings,
                },
            )
        elif len(r.rest) == 2 and r.rest[0] == "items":
            unknown = set(body) - set(_USER_ITEM_FIELDS)
            if unknown:
                raise _HttpError(400, f"cannot change: {', '.join(sorted(unknown))}")
            updated = r.store.edit_item(r.key, r.rest[1], body, actor="user")
            self._send_json(200, updated.model_dump(mode="json"))
        elif len(r.rest) == 4 and (r.rest[0], r.rest[2]) == ("items", "comments"):
            text = body.get("body")
            if not isinstance(text, str):
                raise _HttpError(400, "body must be a string")
            changed = r.store.edit_comment(
                r.key, r.rest[1], r.rest[3], by="user", body=text, actor="user"
            )
            self._send_json(200, changed.model_dump(mode="json"))
        else:
            raise _HttpError(404, "not found")

    def _delete(self, route: str) -> None:
        r = self._mutable(route)
        if len(r.rest) == 2 and r.rest[0] == "items":
            removed = r.store.unpin_item(r.key, r.rest[1], actor="user")
            self._send_json(200, {"deleted": removed.id})
        elif len(r.rest) == 3 and r.rest[0] == "items" and r.rest[2] == "grant":
            self._withdraw(r)
        elif len(r.rest) == 4 and (r.rest[0], r.rest[2]) == ("items", "comments"):
            gone = r.store.remove_comment(r.key, r.rest[1], r.rest[3], by="user", actor="user")
            self._send_json(200, {"deleted": gone.id})
        elif len(r.rest) == 4 and (r.rest[0], r.rest[2]) == ("items", "reactions"):
            left = r.store.react(r.key, r.rest[1], r.rest[3], by="user", on=False, actor="user")
            self._send_json(200, left.model_dump(mode="json"))
        else:
            raise _HttpError(404, "not found")


def create_server(
    host: str = "127.0.0.1",
    port: int = 8420,
    *,
    room_home_dir: Path | None = None,
    project_only: Path | None = None,
    ui_dir: Path | None = None,
    svg1_kit_dir: Path | None = None,
) -> RoomServer:
    """Create the loopback-only ThreadingHTTPServer for the Corkboard Room."""
    if host not in LOOPBACK_HOSTS:
        raise ValueError(f"room server must bind strictly to loopback, got {host!r}")
    code_root = Path(__file__).resolve().parents[4]  # repo root
    registry = RoomRegistry(home=room_home_dir)
    watcher = FileChangeWatcher(registry, project_only=project_only)
    watcher.start()
    resolved_ui = ui_dir if ui_dir is not None else code_root / "engine" / "assets" / "room_ui"
    resolved_kit = svg1_kit_dir if svg1_kit_dir is not None else SHIPPED_KIT.parent
    return RoomServer(
        (host, port),
        _RoomRequestHandler,
        registry=registry,
        watcher=watcher,
        csrf_token=secrets.token_urlsafe(32),
        project_only=project_only,
        ui_dir=resolved_ui,
        svg1_kit_dir=resolved_kit,
    )
