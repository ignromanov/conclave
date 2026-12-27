"""enginelib.board.code_root — whether a folder may stand as a project's code root (Spec 126, 5.3).

A script with no `needs` and the built-ins are given the code root without a grant, so a folder
that holds more than the one project must not pass for it: a session can be opened anywhere.
"""
from __future__ import annotations

import os
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import Protocol

# Folders of the system, of homes and of temporary files. A code folder may lie in one of them,
# but must neither be one nor hold one.
_SHARED = (
    "/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc", "/dev", "/proc", "/sys", "/boot", "/run",
    "/var", "/opt", "/srv", "/root", "/home", "/mnt", "/media", "/tmp", "/var/tmp",
    "/private", "/private/etc", "/private/var", "/private/tmp", "/var/folders", "/System",
    "/Library", "/Applications", "/Users", "/Volumes",
)


class _Entry(Protocol):
    data_root: str
    code_root: str | None


def _resolved(path: Path) -> Path | None:
    try:
        return path.resolve()
    except (OSError, RuntimeError):  # a link that loops
        return None


def _links_to(code: Path, data: Path) -> bool:
    """Whether DATA is a direct child of the folder, itself or through a link there."""
    if data.parent == code:
        return True
    try:
        with os.scandir(code) as entries:
            return any(e.is_symlink() and _resolved(Path(e.path)) == data for e in entries)
    except OSError:
        return False


def _sibling_clone(code: Path, data: Path) -> bool:
    """A repository cloned beside the DATA repository, with no DATA of its own."""
    return (
        code.parent == data.parent
        and (code / ".git").exists()
        and not (code / ".conclave").exists()
    )


def why_not(data_root: Path, code: Path, projects: Iterable[_Entry]) -> str:
    """Why `code` is not taken as the code root of the project at `data_root`, or nothing.
    `projects` are the ones the room knows; all paths are compared with links followed."""
    data, code = data_root.resolve(), code.resolve()
    if code == Path(code.anchor):
        return "it is the root of the disk"
    if Path.home().resolve().is_relative_to(code):
        return "it is or holds the home folder"
    shared = (_resolved(Path(p)) for p in (*_SHARED, tempfile.gettempdir()))
    if any(folder and folder.is_relative_to(code) for folder in shared):
        return "it is or holds a folder of the system or of temporary files"
    own = _links_to(code, data)
    if not own and not _sibling_clone(code, data):
        return "the project's data is not in it, and it is not a repository beside the data"
    for entry in projects:
        theirs = _resolved(Path(entry.data_root))
        if theirs is None or theirs == data or not theirs.is_dir():
            continue
        if theirs.is_relative_to(code):
            return "it holds the data of another project the room knows"
        said = [Path(entry.code_root)] if entry.code_root else []
        if theirs.name == ".conclave":
            said.append(theirs.parent)
        for folder in filter(None, map(_resolved, said)):
            # A recorded folder that is not theirs by the same rule takes nothing from others.
            if not folder.is_dir() or not folder.is_relative_to(code):
                continue
            if not (_links_to(folder, theirs) or _sibling_clone(folder, theirs)):
                continue
            # The same folder for both: the one whose data is in it has the better claim.
            if folder != code or not own:
                return "it holds the code of another project the room knows"
    return ""
