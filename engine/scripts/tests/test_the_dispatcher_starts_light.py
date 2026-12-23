"""Building the parser imports every noun's adapter, so one adapter that imports a heavy
library at module level charges it to every `engine` call — each hook, each lifecycle step and
each of the suite's CLI tests. `cmd/duty.py` did that with pydantic: 0.34 s of CPU per call
against 0.11 s without it.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SCRIPTS_ROOT = Path(__file__).resolve().parents[1]


def test_an_ordinary_call_does_not_import_pydantic():
    proc = subprocess.run(
        [sys.executable, "-X", "importtime", "-m", "engine", "mention", "--help"],
        cwd=SCRIPTS_ROOT, capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    imported = {ln.rsplit("|", 1)[-1].strip() for ln in proc.stderr.splitlines() if "|" in ln}
    assert "engine.cmd.duty" in imported, "the import trace is empty — this test sees nothing"
    assert "pydantic" not in imported, (
        "a cmd module imports pydantic at module level — move the import into the verb that uses it"
    )
