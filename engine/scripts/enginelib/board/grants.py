"""enginelib.board.grants — what the operator allowed a script beyond the default sandbox.

A grant covers one project at one DATA root, one script file, the hash of its bytes and the exact
set of its needs (Spec 126, 5.4). The project id alone would not do: it is read from a file in git,
so another folder can carry it. The book lives in the room's home, outside every repository, so nothing
that comes through git can grant itself access. It allows nothing on doubt: a book that cannot
be read, is damaged or has another version is empty to a reader, and no writer replaces it.

The names no script may ever read or set are listed here too, for `engine.live.sandbox`, which
holds a run to them.
"""
from __future__ import annotations

import os
import re
import unicodedata
from itertools import product
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from enginelib.board.files import BoardDamagedError, atomic_write_json, read_model
from enginelib.board.live import Needs
from enginelib.board.registry import room_home
from enginelib.lock import lock_path_for, with_lock

_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
# At least two labels, the last one not a number: that leaves out `10.1` and `0x7f.0x1`.
_HOST = re.compile(rf"(?:{_LABEL}\.)+(?=[A-Za-z]){_LABEL}")
# Names of this machine and its neighbours: a script there could reach the room itself.
_LOCAL_ENDINGS = (".localhost", ".local", ".localdomain")
_SECRET = re.compile(r"[A-Z][A-Z0-9_]*")
# Variables that change what `srt`, its shell, the loader or an interpreter do.
STEERING = (
    "PATH", "HOME", "LANG", "BASH_ENV", "ENV", "SHELLOPTS", "BASHOPTS", "TMPDIR", "PYTHONPATH"
)
STEERING_PREFIXES = ("LD_", "DYLD_", "NODE_", "SRT_", "BASH_FUNC_", "CLAUDE_")
# Keys and settings in the home folder, by exact name: the sandbox cannot hide every hidden
# name there, since interpreters and `srt` live in some of them. A grant is held to more.
_PRIVATE_IN_HOME = (
    ".ssh", ".claude", ".config", ".aws", ".claude.json", ".git-credentials", ".gitconfig",
    ".netrc", ".npmrc", ".pypirc", ".gnupg", ".docker", ".kube", "Library/Keychains",
)
# Never readable inside any folder, grant or not; `never_read_name` says the same of one path.
# `.git/config`, and that of a submodule, can hold a token in a remote URL.
NEVER_READ = (
    "**/.env*", "**/*.pem", "**/*.key", "**/.git/config", "**/.git/modules/**/config",
    "**/.claude/settings*.json",
)


def never_read_name(path: Path) -> bool:
    parts = [part.casefold() for part in path.parts]
    name, parent = (["", "", *parts])[-1], (["", "", *parts])[-2]
    return (
        any(part.startswith(".env") for part in parts)
        or name.endswith((".pem", ".key"))
        or (parent == ".git" and name == "config")
        or (name == "config" and (".git", "modules") in zip(parts, parts[1:], strict=False))
        or (parent == ".claude" and name.startswith("settings") and name.endswith(".json"))
    )


def _leads_to_never_read(path: Path) -> bool:
    """Whether the path is, or is inside, `.git`, or is a `.claude` folder itself: opened as it
    stands, it would hold never-read files where `NEVER_READ` does not look. Other paths inside
    `.claude` are fine: a worktree can live there."""
    parts = [part.casefold() for part in path.parts]
    return ".git" in parts or parts[-1:] == [".claude"]


def private_roots(home: Path) -> list[Path]:
    """The folders and files of keys and settings, whether or not they exist."""
    named = [home / name for name in _PRIVATE_IN_HOME] + [room_home()]
    if claude := os.environ.get("CLAUDE_CONFIG_DIR", "").strip():
        named.append(Path(claude))
    return named


def _any_case(path: Path) -> Path:
    """The path as a disk that ignores letter case and accent spelling would compare it."""
    return Path(unicodedata.normalize("NFC", str(path)).casefold())


def second_spelling(path: Path) -> bool:
    """Whether a resolved path holds or is inside what names macOS files a second time: under
    `/System/Volumes` or by number under `/.vol`. Resolving does not fold these, so no rule
    written against the usual path would cover them."""
    asked, volumes = _any_case(path), Path("/system/volumes")
    return (
        asked.is_relative_to(volumes)
        or volumes.is_relative_to(asked)
        or asked.is_relative_to("/.vol")
    )


class Grant(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a field this engine does not know may narrow it

    project_id: str
    data_root: str = ""  # resolved; a record without one matches no project
    file: str
    sha256: str
    needs: Needs
    granted_at: str
    text: str  # the granted script, to show what changed; it decides nothing


class _Book(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1]
    grants: list[Grant]


def check_needs(needs: Needs) -> None:
    """Raise `ValueError` for needs that no grant may give.

    This judges what was written, without a project root: a relative read path only has to stay
    inside the project, and is checked again once resolved against it. A refused host or name is
    not repeated in the message, since it may be a secret put in the wrong place.
    """
    for number, host in enumerate(needs.network, 1):
        if not _is_host(host):
            raise ValueError(
                f"network entry {number} is not the name of one outside host, "
                "like api.example.com"
            )
    for number, name in enumerate(needs.secrets, 1):
        if not _SECRET.fullmatch(name):
            raise ValueError(f"secret {number} is not a variable name like API_TOKEN")
        if name in STEERING or name.startswith(STEERING_PREFIXES):
            raise ValueError(f"secret {name} would change how a program runs")
    for path in needs.read:
        if why := _refused_read(path):
            raise ValueError(f"read path {path!r} {why}")


def _is_host(host: str) -> bool:
    return (
        len(host) <= 253
        and _HOST.fullmatch(host) is not None
        and not host.lower().endswith(_LOCAL_ENDINGS)
    )


def _refused_read(path: str) -> str:
    """Why this read path may not be granted, or an empty string."""
    if not path or not path.isprintable() or set("*?[]") & set(path):
        return "is empty or holds a wildcard or a control character"
    never = "names a file that is never readable"
    holds = "is a folder of files that are never readable, or is inside one"
    if never_read_name(Path(path)):
        return never
    if _leads_to_never_read(Path(path)):
        return holds
    if not path.startswith(("/", "~")):
        return "climbs out of the project" if ".." in path.split("/") else ""
    if path.startswith("~") and path != "~" and not path.startswith("~/"):
        return "names another user's home"
    try:
        spelled = Path(path).expanduser()
        resolved = spelled.resolve()
        home = Path.home().resolve()
        hidden = [entry for entry in home.iterdir() if entry.name.startswith(".")]
        private = [
            _any_case(Path(os.path.realpath(p))) for p in [*private_roots(home), *hidden]
        ]
    except (OSError, RuntimeError):
        return "cannot be resolved"
    if never_read_name(resolved):
        return never
    if _leads_to_never_read(resolved):
        return holds
    asked, folded_home = _any_case(resolved), _any_case(home)
    if any(wide.is_relative_to(asked) for wide in (Path("/"), folded_home)):
        return "is or holds the home folder"
    if second_spelling(resolved):
        return "is a second spelling of the disk, or holds one"
    # As written and as resolved: a hidden name may be a link, or be reached through one.
    written = _any_case(Path(os.path.normpath(spelled)))
    roots = (_any_case(Path.home()), folded_home)
    for form, root in product((written, asked), roots):
        if form != root and form.is_relative_to(root):
            first = form.relative_to(root).parts[0]
            if first.startswith(".") or first == "library":
                return "is a hidden name of the home folder, or in its Library"
    if any(asked.is_relative_to(p) or p.is_relative_to(asked) for p in private):
        return "is, holds or is inside a folder of keys or settings"
    return ""


def same_needs(one: Needs, other: Needs) -> bool:
    """Whether two ask for the same, in whatever order it is written."""
    return all(
        set(getattr(one, field)) == set(getattr(other, field))
        for field in ("network", "secrets", "read")
    )


def _is_of(grant: Grant, project_id: str, data_root: Path | str, file: str) -> bool:
    return bool(grant.data_root) and (grant.project_id, grant.data_root, grant.file) == (
        project_id, str(Path(data_root).resolve()), file
    )


class GrantBook:
    """`grants.json` in the room's home, at most one grant for each script of each project folder.

    `give` and `revoke` read and write under one lock, so engines working at once lose neither.
    Both raise `BoardDamagedError` over a book they cannot read. The file is private from its
    first byte: the writer makes its temporary file that way.
    """

    def __init__(self, home: Path | None = None) -> None:
        self.path = (Path(home) if home is not None else room_home()) / "grants.json"

    def allows(
        self, project_id: str, data_root: Path | str, file: str, sha256: str, needs: Needs
    ) -> bool:
        """Whether exactly these bytes with exactly these needs were granted, and still may be."""
        grant = self.last(project_id, data_root, file)
        if grant is None or grant.sha256 != sha256 or not same_needs(grant.needs, needs):
            return False
        try:
            check_needs(needs)  # a link on a read path may have moved since the grant
        except ValueError:
            return False
        return True

    def last(self, project_id: str, data_root: Path | str, file: str) -> Grant | None:
        """The grant of this script as it was given, whether or not the script still matches."""
        try:
            grants = self._read()
        except BoardDamagedError:
            return None
        found = [g for g in grants if _is_of(g, project_id, data_root, file)]
        return found[-1] if found else None

    def give(self, grant: Grant) -> None:
        """Keep this grant in place of any earlier one of the same script in the same folder."""
        check_needs(grant.needs)
        with with_lock(lock_path_for(self.path)):
            kept = [
                g for g in self._read()
                if not _is_of(g, grant.project_id, grant.data_root, grant.file)
            ]
            self._write([*kept, grant])

    def revoke(self, project_id: str, data_root: Path | str, file: str) -> bool:
        """Take the grant back; `False` when there was none."""
        with with_lock(lock_path_for(self.path)):
            grants = self._read()
            kept = [g for g in grants if not _is_of(g, project_id, data_root, file)]
            if len(kept) == len(grants):
                return False
            self._write(kept)
        return True

    def _read(self) -> list[Grant]:
        book = read_model(self.path, _Book)
        return book.grants if book else []

    def _write(self, grants: list[Grant]) -> None:
        book = _Book(version=1, grants=grants).model_dump(mode="json")
        atomic_write_json(self.path, book, durable=True)  # a revoke has to stay
