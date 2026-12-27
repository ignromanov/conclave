"""enginelib.board.files — atomic writes, and reads that tell "missing" from "damaged".

Every reader here used to answer an unreadable file with an empty model, and the next write
then replaced the real content with that emptiness. A missing file is `None`; a file that
exists and does not parse or validate is a `BoardDamagedError`, and its bytes stay put.
"""
from __future__ import annotations

import contextlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

ModelT = TypeVar("ModelT", bound=BaseModel)


class BoardDamagedError(ValueError):
    """A board file exists but cannot be read; nothing may be written over it."""

    def __init__(self, path: Path, reason: str) -> None:
        self.path = Path(path)
        self.reason = reason
        super().__init__(
            f"{path} is unreadable ({reason}) — nothing was written; repair or restore that file"
        )


class TerritoryError(ValueError):
    """The caller may not change this item or board."""


def explain(exc: Exception) -> str:
    """One line per failure, without echoing the rejected value (it may be a secret)."""
    if isinstance(exc, ValidationError):
        return "; ".join(
            f"{'.'.join(str(p) for p in err['loc']) or 'value'}: {err['msg']}"
            for err in exc.errors(include_input=False, include_url=False)[:3]
        )
    if isinstance(exc, json.JSONDecodeError):
        return f"not JSON: {exc.msg} at line {exc.lineno}"
    return f"{type(exc).__name__}: {exc}" if isinstance(exc, OSError) else str(exc)


def validated(model: type[ModelT], data: dict[str, Any]) -> ModelT:
    """Validate a full record. `model_copy(update=…)` skips validation, so nothing on disk uses it."""
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        raise ValueError(explain(exc)) from None


def read_model(path: Path, model: type[ModelT]) -> ModelT | None:
    """`None` when absent; `BoardDamagedError` when present but unreadable."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise BoardDamagedError(path, explain(exc)) from None
    try:
        return model.model_validate(json.loads(text))
    except (ValueError, RecursionError) as exc:
        raise BoardDamagedError(path, explain(exc)) from None


def atomic_write_text(target: Path, content: str, *, durable: bool = False) -> None:
    """Replace `target` whole. `durable` also waits for the disk, so that a power cut cannot
    bring the old content back."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            if durable:
                fh.flush()
                os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    if durable:  # the new name is kept by the folder
        # The change is made by now, so a failure here must not report it as not made.
        with contextlib.suppress(OSError):
            folder = os.open(target.parent, os.O_RDONLY)
            try:
                os.fsync(folder)
            finally:
                os.close(folder)


def atomic_write_json(target: Path, payload: dict[str, Any], *, durable: bool = False) -> None:
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    atomic_write_text(target, text, durable=durable)
