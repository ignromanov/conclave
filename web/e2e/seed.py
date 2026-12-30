"""Two throwaway projects for the end-to-end check. Usage: seed.py <empty folder>; prints their DATA roots."""
from __future__ import annotations

import json
import struct
import subprocess
import sys
import zlib
from datetime import timedelta
from pathlib import Path

from enginelib.board import BoardItem, BoardStore, format_iso, utc_now
from enginelib.board.registry import RoomRegistry

SKETCH = (
    '<svg viewBox="0 0 90 40"><defs><linearGradient id="sky"><stop offset="0" stop-color="#9e2b25"/>'
    '</linearGradient></defs><rect width="90" height="40" fill="url(#sky)"/></svg>'
)


def advisor(root: Path, slug: str, name: str, role: str) -> None:
    skill = root / ".claude" / "skills" / f"conclave-{slug}"
    (skill / "memory").mkdir(parents=True)
    (skill / "SKILL.md").write_text(f"---\nname: conclave-{slug}\n---\n", encoding="utf-8")
    (skill / "memory" / "personality.md").write_text(
        f"# {name}\n\n## Identity card\n\n| Field | Value |\n|---|---|\n"
        f"| **Name** | {name} |\n| **Role** | {role} |\n| **Color** | blue |\n",
        encoding="utf-8",
    )


def picture_avatar(root: Path, slug: str) -> None:
    """An avatar made of pictures, with one pose that has to serve every state."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    pack = root / "agent-memory" / "advisors" / "avatars" / slug
    pack.mkdir(parents=True)
    rows = (b"\0" + b"\x9e\x2b\x25" * 20) * 30
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 20, 30, 8, 2, 0, 0, 0))
    (pack / "idle.png").write_bytes(png + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))
    (pack / "avatar.yaml").write_text("format: raster\nstates:\n  idle: idle.png\n", encoding="utf-8")
    memory = root / ".claude" / "skills" / f"conclave-{slug}" / "memory"
    (memory / "avatar.yaml").write_text(
        f"format: custom\npath: agent-memory/advisors/avatars/{slug}\n", encoding="utf-8"
    )


def drawn_avatar(root: Path, slug: str) -> None:
    """An avatar of one SVG pose that names two moving parts."""
    pack = root / "agent-memory" / "advisors" / "avatars" / slug
    pack.mkdir(parents=True)
    (pack / "idle.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 360"><rect x="60" y="60" width="120" height="280" fill="#2b5d4e"/>'
        '<g id="do-blink-1" transform-origin="120 120"><circle cx="120" cy="120" r="14" fill="#fff"/></g>'
        '<g id="do-wave-1" transform-origin="180 180"><rect x="170" y="170" width="60" height="20" fill="#9e2b25"/></g></svg>',
        encoding="utf-8",
    )
    (pack / "avatar.yaml").write_text("format: svg\nstates:\n  idle: idle.svg\n", encoding="utf-8")
    memory = root / ".claude" / "skills" / f"conclave-{slug}" / "memory"
    (memory / "avatar.yaml").write_text(
        f"format: custom\npath: agent-memory/advisors/avatars/{slug}\n", encoding="utf-8"
    )


def snapshot(root: Path, slug: str, issues: int) -> None:
    """A GitHub snapshot as `gh-fetch` writes it: the `queue` sticker counts its issues."""
    items = [{"number": n, "title": f"Issue {n}", "labels": [{"name": "p1"}]} for n in range(1, issues + 1)]
    path = root / "agent-memory" / "gh-cache" / f"{slug}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f'---\ncaptured_at: "{utc_now():%Y-%m-%dT%H:%M:%SZ}"\n---\n\n```json\n{json.dumps(items)}\n```\n',
        encoding="utf-8",
    )


def data_stickers(root: Path, store: BoardStore, slug: str) -> None:
    """What the stickers read, and a `queue` and a `specs` sticker that read it."""
    snapshot(root, slug, 3)
    for number, status in enumerate(("approved", "approved", "proposed"), start=1):
        spec = root / "ops" / "specs" / f"00{number}-x" / "spec.md"
        spec.parent.mkdir(parents=True)
        spec.write_text(f"---\nstatus: {status}\n---\n\n# Spec {number}\n", encoding="utf-8")
    at = format_iso(utc_now())
    for name, title in (("queue", "Queue"), ("specs", "Specs")):
        store.pin_item(
            slug,
            BoardItem(
                id="", scope="permanent", kind="card", title=title,
                source={"type": "builtin", "name": name}, created_at=at, updated_at=at,
            ),
        )


#: A script that asks for more than the default: the room runs it only once the operator allows it.
DRAFTS = """import json, os
from pathlib import Path

specs = Path(os.environ["CONCLAVE_DATA"], "ops", "specs")
drafts = [p for p in specs.glob("*/spec.md") if "status: proposed" not in p.read_text()]
print(json.dumps({"show": "number", "value": len(drafts), "unit": "approved"}))
"""


def script_sticker(store: BoardStore, slug: str) -> None:
    script = store.boards_dir / "scripts" / slug / "drafts.py"
    script.parent.mkdir(parents=True)
    script.write_text(DRAFTS, encoding="utf-8")
    needs = {"network": ["api.example.com"], "secrets": ["EXAMPLE_TOKEN"], "read": ["ops/specs"]}
    at = format_iso(utc_now())
    store.pin_item(
        slug,
        BoardItem(
            id="", scope="permanent", kind="card", title="Drafts",
            source={"type": "script", "file": f"{slug}/drafts.py", "needs": needs},
            created_at=at, updated_at=at,
        ),
    )


def main(home: Path) -> None:
    registry = RoomRegistry(home=home / "room")
    out = []
    now = utc_now()
    for name in ("Alpha", "Beta"):
        root = home / name.lower() / ".conclave"
        root.mkdir(parents=True)
        (root / "roster.yaml").write_text(f"project:\n  name: {name}\n", encoding="utf-8")
        # The same advisor id lives in both projects: the room must not mix them up.
        advisor(root, "kai-cto", "Kai", "Engineering")
        advisor(root, "sage-cto", "Sage", "Architecture")
        if name == "Beta":
            picture_avatar(root, "sage-cto")
        else:
            drawn_avatar(root, "sage-cto")
        entry = registry.register_project(root)
        store = BoardStore(root)
        for title, kind, body, scope, age in (
            ("Plan", "checklist", f"{name} is on schedule", "session", 0),
            ("Sketch", "sketch_svg", SKETCH, "permanent", 0),
            ("Burned", "sticky", "Nobody read this", "session", 200),
        ):
            at = now - timedelta(hours=age)
            store.pin_item(
                "kai-cto",
                BoardItem(
                    id="", scope=scope, kind=kind, title=title, body=body,
                    checklist=[{"text": "Ship it", "done": True}] if kind == "checklist" else None,
                    created_at=format_iso(at), updated_at=format_iso(at),
                ),
                now=at,
            )
        if name == "Beta":
            data_stickers(root, store, "sage-cto")
            script_sticker(store, "sage-cto")
        for cmd in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "seed"]):
            subprocess.run(["git", *cmd], cwd=root, check=True)
        out.append({"root": str(root), "pid": entry.project_id})
    print(json.dumps(out))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
