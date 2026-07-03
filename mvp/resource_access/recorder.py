"""Turns an agent session into a runnable deterministic script.

Every tool the agent calls is appended here as the equivalent access-layer call.
When the session ends you have a standalone .py that reproduces the same
actions with NO agent involved — the "AI scaffolds it, then hands off" bridge.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path


class ScriptRecorder:
    def __init__(self, out_path: str | Path, package_dir: str | Path) -> None:
        self.path = Path(out_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self._write_header(Path(package_dir).resolve())

    def _write_header(self, package_dir: Path) -> None:
        header = f'''#!/usr/bin/env python3
"""Auto-recorded from an agent session on {datetime.now().isoformat(timespec="seconds")}.

Runnable as-is: reproduces the agent's actions deterministically. `win()` and
`centos()` connect lazily from the same *_ENV vars, so you only need creds for
the resources actually used below. Edit freely — add assertions / waits to turn
this into a component test.
"""
import sys
sys.path.insert(0, {str(package_dir)!r})
from resource_access import win, centos  # noqa: F401

'''
        self.path.write_text(header)

    def record(self, call: str) -> None:
        """Append a value-returning call, wrapped so its result prints."""
        with self.path.open("a") as f:
            f.write(f"print({call})\n")

    def record_raw(self, line: str) -> None:
        """Append a verbatim statement (e.g. a handle assignment)."""
        with self.path.open("a") as f:
            f.write(line + "\n")
