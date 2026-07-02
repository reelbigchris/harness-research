"""Shared value types used across drivers."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Result:
    """Uniform call/return result for every operation."""
    stdout: str
    stderr: str
    rc: int

    @property
    def ok(self) -> bool:
        return self.rc == 0

    def __str__(self) -> str:
        head = f"rc={self.rc}"
        body = self.stdout or ""
        if self.stderr:
            body += ("\n[stderr]\n" + self.stderr)
        return f"{head}\n{body}".rstrip()


@dataclass
class OpHandle:
    """A long-running remote operation (backgrounded process)."""
    id: str
    host: str
    kind: str          # e.g. "iperf-server", "iperf-client", "cmd"
    pid: int
    logfile: str
    command: str

    def __str__(self) -> str:
        return f"<op {self.id} {self.kind} pid={self.pid} on {self.host}>"
