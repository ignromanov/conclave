"""enginelib.board.rename — what `advisor rename` does to the boards (Spec 123, Spec 126).

Everything under `boards/` is HISTORY in `enginelib.rename`'s sense: what is named for the advisor
moves, the fields that hold an id are rewritten wherever they are (an advisor's comments and
reactions hang on other boards too), and what somebody wrote — titles, bodies, comments, speech,
scripts — stays as written. The CONFIG treatment, every whole token, would rewrite that text.

Nothing here writes. `grants.json` is neither read nor changed: a permission names the script file,
so a sticker that asks for access asks again under the new name.
"""
from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from enginelib.board.files import validated
from enginelib.board.live import ScriptSource
from enginelib.board.live_cache import source_key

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
            needs = source.get("needs")
            if isinstance(needs, dict) and any(needs.values()):
                self.access.add(source["file"])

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

    `ValueError` for a board that names the advisor and cannot be read, `FileExistsError` when the
    new id has a board already.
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

    # The tracked board moves last. So while anything of the old id is left to move, a tracked
    # board under the new id is somebody else's and never half of this rename.
    own_board = boards_dir / f"{new}.json"
    found.sort(key=lambda change: change.dst == own_board)
    if own_board in files and any(change.src != change.dst for change in found):
        raise FileExistsError(
            f'--to "{new}" already has a board ({own_board}): two boards cannot be merged.\n'
            "Nothing was written."
        )
    return BoardRename(found, sorted(rewrite.access))
