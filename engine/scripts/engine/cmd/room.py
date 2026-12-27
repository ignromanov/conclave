"""engine/cmd/room.py — adapter for `engine room <verb>` (Spec 123)."""
from __future__ import annotations

import json
import os
import signal
import sys
from pathlib import Path
from typing import Any

from enginelib import advisors, paths
from enginelib.board.registry import RoomRegistry, ensure_project_meta
from enginelib.board.validators import validate_advisor_slug


def _interrupt(signum: int, frame: object) -> None:
    raise KeyboardInterrupt


def _end_on_sigterm() -> None:
    """Let SIGTERM unwind like Ctrl+C, so that running scripts and probe files are cleared."""
    signal.signal(signal.SIGTERM, _interrupt)


def _register(args: Any) -> int:
    args._runlog_verb = "room-register"
    data_root = Path(args.path) if args.path else paths.repo_root()
    entry = RoomRegistry().register_project(data_root)
    print(json.dumps(entry.model_dump(mode="json"), indent=2, ensure_ascii=False))
    return 0


def _relink(args: Any) -> int:
    args._runlog_verb = "room-relink"
    entry = RoomRegistry().relink_project(args.project_id, Path(args.path))
    print(json.dumps(entry.model_dump(mode="json"), indent=2, ensure_ascii=False))
    return 0


def _unregister(args: Any) -> int:
    args._runlog_verb = "room-unregister"
    removed = RoomRegistry().unregister_project(args.project_id)
    if not removed:
        print(f"project not found: {args.project_id}", file=sys.stderr)
        return 1
    print(f"unregistered: {args.project_id}")
    return 0


def _projects(args: Any) -> int:
    args._runlog_verb = "room-projects"
    projects = RoomRegistry().list_projects()
    if args.json:
        print(json.dumps([p.model_dump(mode="json") for p in projects], indent=2, ensure_ascii=False))
    else:
        for p in projects:
            print(f"{p.project_id}\t{p.name}\t{p.data_root}")
    return 0


def _serve(args: Any) -> int:
    from engine.room_server.server import create_server

    args._runlog_verb = "room-serve"
    project_only = paths.repo_root() if args.project_only else None
    server = create_server(host="127.0.0.1", port=args.port, project_only=project_only)
    bound_host, bound_port = server.server_address[:2]
    host_str = bound_host.decode("ascii") if isinstance(bound_host, bytes) else bound_host
    _end_on_sigterm()
    try:
        # Inside the try: who waits for this line may send SIGTERM right after reading it.
        print(f"Conclave Corkboard Room: http://{host_str}:{bound_port}", flush=True)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def _link(args: Any) -> int:
    args._runlog_verb = "room-link"
    advisor = validate_advisor_slug(args.advisor or os.environ.get("ADVISOR_NAME") or "")
    root = paths.repo_root()
    if advisor not in advisors.with_meta(advisors.registry_advisors(root / ".claude" / "skills")):
        raise ValueError(f"no advisor {advisor!r} in this project")
    project_id = ensure_project_meta(root).project_id
    print(f"http://127.0.0.1:{args.port}/#focus={project_id}/{advisor}")
    return 0


def _sandbox_check(args: Any) -> int:
    from engine.live.sandbox import sandbox_check

    args._runlog_verb = "room-sandbox-check"
    _end_on_sigterm()
    checks = sandbox_check()
    for check in checks:
        if check.ok:
            print(f"ok      {check.name}")
        else:
            print(f"{'FAILED' if check.checked else 'not checked'}  {check.name}: {check.why}")
            if check.seen:
                print(f"        seen: {check.seen}")
    failed = not all(check.ok for check in checks)
    if failed:
        print("Agent scripts will not run until every line says ok.")
    return 1 if failed else 0


def register(sub: Any) -> None:
    p = sub.add_parser("room", help="Multi-team Corkboard Room commands (Spec 123).")
    vsub = p.add_subparsers(dest="room_verb", required=True)

    reg = vsub.add_parser("register", help="Register a Conclave project DATA root.")
    reg.add_argument("--path", default="", help="Path to project .conclave directory.")
    reg.set_defaults(func=_register)

    rl = vsub.add_parser("relink", help="Update a moved project's path keeping project_id.")
    rl.add_argument("project_id")
    rl.add_argument("--path", required=True)
    rl.set_defaults(func=_relink)

    ur = vsub.add_parser("unregister", help="Remove a project from the local room registry.")
    ur.add_argument("project_id")
    ur.set_defaults(func=_unregister)

    pr = vsub.add_parser("projects", help="List registered projects (teams).")
    pr.add_argument("--json", action="store_true")
    pr.set_defaults(func=_projects)

    ln = vsub.add_parser("link", help="Print the address of one board, without the wall of others.")
    ln.add_argument("--advisor", default="", help="Whose board (default: ADVISOR_NAME).")
    ln.add_argument("--port", type=int, default=8420, help="The port `room serve` runs on.")
    ln.set_defaults(func=_link)

    sc = vsub.add_parser(
        "sandbox-check", help="Check that the sandbox agent scripts run in holds on this machine."
    )
    sc.set_defaults(func=_sandbox_check)

    sv = vsub.add_parser("serve", help="Serve the local Corkboard Room on 127.0.0.1.")
    sv.add_argument("--port", type=int, default=8420)
    sv.add_argument("--project-only", action="store_true")
    sv.set_defaults(func=_serve)
