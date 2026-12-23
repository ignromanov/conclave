"""engine/room_server/security.py — Host/Origin/CSRF checks and jailed static asset resolution."""
from __future__ import annotations

import hmac
from pathlib import Path

from enginelib.board.avatar import has_valid_raster_magic

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost"})


def is_valid_host(host_header: str | None, port: int) -> bool:
    if not host_header:
        return False
    raw = host_header.strip().lower()
    allowed = {f"127.0.0.1:{port}", f"localhost:{port}", "127.0.0.1", "localhost"}
    return raw in allowed


def is_valid_origin(origin_header: str | None, port: int) -> bool:
    if not origin_header:
        return False
    raw = origin_header.strip().lower().rstrip("/")
    return raw in {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}


def validate_csrf(expected: str, provided: str | None) -> bool:
    if not expected or not provided:
        return False
    return hmac.compare_digest(expected.encode("utf-8"), provided.encode("utf-8"))


def resolve_jailed_asset(
    jail_root: Path,
    relpath: str,
    *,
    allowed_exts: frozenset[str],
    check_raster_magic: bool = True,
) -> Path | None:
    """Resolve `relpath` strictly inside `jail_root`, checking extension and raster magic bytes."""
    if not relpath or relpath.startswith("/") or "\\" in relpath:
        return None
    parts = Path(relpath).parts
    if not parts or any(part in ("", ".", "..") for part in parts):
        return None
    root = Path(jail_root).resolve()
    target = (root / relpath).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        return None
    ext = target.suffix.lower()
    if ext not in allowed_exts:
        return None
    if check_raster_magic and ext in (".png", ".webp", ".jpg", ".jpeg"):
        if not has_valid_raster_magic(target):
            return None
    return target
