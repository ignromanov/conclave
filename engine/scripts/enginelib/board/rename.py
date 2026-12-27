"""enginelib.board.rename — what `advisor rename` does to the boards (Spec 123, Spec 126).

Everything under `boards/` is HISTORY in `enginelib.rename`'s sense: what is named for the advisor
moves, the fields that hold an id are rewritten wherever they are (an advisor's comments and
reactions hang on other boards too), and what somebody wrote — titles, bodies, comments, speech,
scripts — stays as written. The CONFIG treatment, every whole token, would rewrite that text.

Nothing here writes. `grants.json` is neither read nor changed: a permission names the script file,
so a sticker that asks for access asks again under the new name, unless the same text already holds
access there.

An open room writes its cache and what the operator has seen back under the old id. When nothing
but such files is left of it, they are a leftover to clear, not a board of its own.
"""
from __future__ import annotations

import contextlib
import json
import os
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from enginelib.board.files import validated
from enginelib.board.live import ScriptSource
from enginelib.board.live_cache import source_key
from enginelib.lock import lock_path_for, with_lock

_RUNTIME = (".session.json", ".viewer.json", ".events.jsonl")


@dataclass(frozen=True)
class BoardFileChange:
    src: Path
    dst: Path
    text: str | None  # the new content, `None` when it stays
    details: tuple[str, ...]


@dataclass
class BoardRename:
    changes: list[BoardFileChange] = field(default_factory=list)  # in the order to move them
    #: Script files, by their new names, that ask for access and so need it allowed again.
    access: list[str] = field(default_factory=list)
    #: Cache files written back under the old id, with a newer one under the new id already.
    drops: list[Path] = field(default_factory=list)
    #: Nothing of the old id is left but such cache files.
    only_leftovers: bool = False


def refuse_links(boards_dir: Path, data_root: Path) -> None:
    """A link among the boards would take a write or a move somewhere else, or be left behind."""
    def refuse(path: Path) -> None:
        raise ValueError(f"{path} is a link: put the file itself there first, nothing was written")

    above = data_root
    for part in boards_dir.relative_to(data_root).parts:
        above = above / part
        if above.is_symlink() and not above.resolve().is_relative_to(data_root.resolve()):
            raise ValueError(
                f"{above} is a link that leads out of the data folder: put the folder itself "
                "there first, nothing was written"
            )
    if boards_dir.is_symlink() or not boards_dir.resolve().is_relative_to(data_root.resolve()):
        refuse(boards_dir)
    for folder, dirs, names in os.walk(boards_dir):  # does not follow links
        for name in sorted([*dirs, *names]):
            if os.path.islink(os.path.join(folder, name)):
                refuse(Path(folder, name))


def _locked_board(boards_dir: Path, parts: tuple[str, ...]) -> Path | None:
    """The tracked board whose lock guards this file, whether or not that board exists."""
    if parts[0] == "scripts" or parts[-1].startswith("."):
        return None
    if parts[0] != ".runtime":
        return boards_dir.joinpath(*parts) if parts[-1].endswith(".json") else None
    stem = parts[-1]
    for end in (*_RUNTIME, ".json"):
        if stem.endswith(end):
            stem = stem.removesuffix(end)
            break
    if stem.startswith("project."):
        return boards_dir / "project" / f"{stem.removeprefix('project.')}.json"
    return boards_dir / f"{stem}.json"


@contextlib.contextmanager
def board_locks(boards_dir: Path, files: Mapping[Path, str | None], old: str, new: str) -> Iterator[None]:
    """Hold the store's lock of every board, so that no write of an open room is lost.

    A store verb holds one board's lock and never asks for a second, and the order here is fixed,
    so holding them all at once cannot deadlock.
    """
    boards = {boards_dir / f"{old}.json", boards_dir / f"{new}.json"}
    for path in files:
        board = _locked_board(boards_dir, path.relative_to(boards_dir).parts)
        if board is not None:
            boards.add(board)
    with contextlib.ExitStack() as held:
        for board in sorted(boards):
            held.enter_context(with_lock(lock_path_for(board)))
        yield


def _destination(parts: tuple[str, ...], old: str, new: str) -> tuple[str, ...]:
    """Where a file of the boards folder belongs after the rename. Exact names, never tokens: a
    script of a colleague may well be called after this advisor."""
    if parts == (f"{old}.json",):
        return (f"{new}.json",)
    if len(parts) > 2 and parts[:2] == ("scripts", old):
        return ("scripts", new, *parts[2:])
    if len(parts) == 2 and parts[0] == ".runtime" and parts[1] in [old + end for end in _RUNTIME]:
        return (".runtime", new + parts[1][len(old):])
    if parts == (".runtime", "live", f"{old}.json"):
        return (".runtime", "live", f"{new}.json")
    return parts


def _is_cache(parts: tuple[str, ...], old: str) -> bool:
    """What an open room writes by itself."""
    return parts in ((".runtime", "live", f"{old}.json"), (".runtime", f"{old}.viewer.json"))


def _dicts(value: Any) -> Iterator[dict[str, Any]]:
    if isinstance(value, list):
        yield from (entry for entry in value if isinstance(entry, dict))


def _key_of(source: dict[str, Any], file: str) -> str | None:
    try:
        return source_key(validated(ScriptSource, {**source, "file": file}))
    except ValueError:
        return None


class _Rewrite:
    def __init__(self, old: str, new: str) -> None:
        self.old, self.new = old, new
        #: Cache keys of script sources, before and after: the last value and its history follow.
        self.keys: dict[str, str] = {}
        self.access: set[str] = set()

    def author(self, record: Any, key: str, done: list[str]) -> None:
        if isinstance(record, dict) and record.get(key) == self.old:
            record[key] = self.new
            done.append(f"{key}: {self.old} → {self.new}")

    def item(self, item: Any, own_board: bool, done: list[str]) -> None:
        """An item, or anything else in an event that records who did it."""
        if not isinstance(item, dict):
            return
        by = item.get("by")
        mine = by in (self.old, self.new) or (own_board and not by and item.get("author") != "user")
        self.author(item, "by", done)
        for entry in [*_dicts(item.get("comments")), *_dicts(item.get("reactions"))]:
            self.author(entry, "by", done)
        source = item.get("source")
        if mine and isinstance(source, dict):
            self.source(source, done)

    def source(self, source: dict[str, Any], done: list[str]) -> None:
        folder, _, name = str(source.get("file", "")).partition("/")
        if folder not in (self.old, self.new) or not name:
            return
        before = _key_of(source, f"{self.old}/{name}")
        after = _key_of(source, f"{self.new}/{name}")
        if before and after:
            self.keys[before] = after
        if folder == self.old:
            source["file"] = f"{self.new}/{name}"
            done.append(f"source.file: {self.old}/{name} → {self.new}/{name}")
        # Also for a source that names the new id already: the run that finishes an interrupted
        # rename finds the board rewritten and still has to say what to allow.
        needs = source.get("needs")
        if isinstance(needs, dict) and any(needs.values()):
            self.access.add(f"{self.new}/{name}")

    def board(self, data: dict[str, Any], own_board: bool, done: list[str]) -> None:
        """A tracked or a session board, personal or shared."""
        self.author(data, "advisor", done)
        self.author(data.get("summary"), "by", done)
        for item in _dicts(data.get("items")):
            self.item(item, own_board, done)

    def events(self, text: str, own_board: bool, done: list[str]) -> str:
        lines = text.split("\n")
        for i, line in enumerate(lines):
            try:
                record = json.loads(line)
            except (ValueError, RecursionError):
                continue  # the board's readers skip it too
            if not isinstance(record, dict):
                continue
            found: list[str] = []
            for part in ("snapshot", "before", "details"):
                self.item(record.get(part), own_board, found)
            if found:
                lines[i] = json.dumps(record, ensure_ascii=False)
                done += found
        return "\n".join(lines)

    def cache(self, data: dict[str, Any], done: list[str]) -> None:
        items = data.get("items")
        for entry in _dicts(list(items.values()) if isinstance(items, dict) else None):
            key = entry.get("source_key")
            if isinstance(key, str) and key in self.keys:
                entry["source_key"] = self.keys[key]
                done.append("source_key of a moved script")


def _dumped(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def plan_boards(
    boards_dir: Path, files: Mapping[Path, str | None], old: str, new: str
) -> BoardRename:
    """What to move and rewrite among `files`, the content of everything under `boards_dir`.

    `ValueError` for a board that names the advisor and cannot be read or written back,
    `FileExistsError` when the new id has a board already.
    """
    rewrite = _Rewrite(old, new)
    found: list[BoardFileChange] = []
    caches: list[tuple[Path, Path, str | None]] = []
    for path, text in sorted(files.items()):
        parts = path.relative_to(boards_dir).parts
        dst = boards_dir.joinpath(*_destination(parts, old, new))
        own = len(parts) <= 2 and parts[-1].split(".")[0] in (old, new)
        done: list[str] = []
        after: str | None = None
        if parts[0] == "scripts" or parts[-1].startswith("."):
            pass  # a script is moved and never edited
        elif parts[:2] == (".runtime", "live"):
            caches.append((path, dst, text))  # needs the keys of every board first
            continue
        elif parts[-1].endswith(".events.jsonl") and text is not None:
            after = rewrite.events(text, own, done)
        elif parts[-1].endswith(".json"):
            try:
                data = json.loads(text) if text is not None else None
            except (ValueError, RecursionError):
                data = None
            if isinstance(data, dict):
                rewrite.board(data, own, done)
                after = _dumped(data)
            elif text is None or old in text or dst != path:
                raise ValueError(f"cannot read {path}: repair it first, nothing was written")
        if dst != path or done:
            found.append(BoardFileChange(path, dst, after if done else None, tuple(done)))
    for path, dst, text in caches:
        done = []
        try:
            data = json.loads(text) if text is not None else None
        except (ValueError, RecursionError):
            data = None  # a cache that cannot be read only costs a run
        after = None
        if isinstance(data, dict):
            rewrite.cache(data, done)
            after = _dumped(data) if done else None
        if dst != path or done:
            found.append(BoardFileChange(path, dst, after, tuple(done)))

    for change in found:
        try:
            (change.text or "").encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError(
                f"cannot write {change.src} back: it holds half of a character pair; "
                "repair it first, nothing was written"
            ) from None

    moving = [change.src for change in found if change.src != change.dst]
    only_cache = all(_is_cache(src.relative_to(boards_dir).parts, old) for src in moving)
    drops: list[Path] = []
    if only_cache:
        drops = [c.src for c in found if c.src != c.dst and c.dst in files]
        found = [c for c in found if c.src not in drops]

    # The tracked board moves last. So while anything of the old id is left to move, a tracked
    # board under the new id is somebody else's and never half of this rename.
    own_board = boards_dir / f"{new}.json"
    found.sort(key=lambda change: change.dst == own_board)
    if own_board in files and not only_cache:
        raise FileExistsError(
            f'--to "{new}" already has a board ({own_board}): two boards cannot be merged.\n'
            "Nothing was written."
        )
    leftovers = bool(moving) and only_cache and all(c.src != c.dst for c in found)
    return BoardRename(found, sorted(rewrite.access), drops, leftovers)
