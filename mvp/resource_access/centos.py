"""CentOS host driver over SSH (paramiko).

Mirrors the Windows driver's call/return shape, and adds a real lifecycle for
long-running commands (iperf especially): start() backgrounds a process and
returns an OpHandle; status/output/kill drive it afterward. That handle model
is exactly what the broker's op lifecycle will formalize later.
"""

from __future__ import annotations

import os
import shlex
import uuid

import paramiko

from .common import Result, OpHandle


class CentosHost:
    def __init__(
        self,
        host: str,
        username: str,
        *,
        password: str | None = None,
        key_filename: str | None = None,
        port: int = 22,
        iperf_bin: str = "iperf3",
    ) -> None:
        self.host = host
        self.username = username
        self.iperf_bin = iperf_bin
        self._client = paramiko.SSHClient()
        self._client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        self._client.connect(
            host,
            port=port,
            username=username,
            password=password,
            key_filename=key_filename,
        )

    @classmethod
    def from_env(cls) -> "CentosHost":
        """Build from SSH_* environment variables (spike credential path)."""
        return cls(
            host=os.environ["SSH_HOST"],
            username=os.environ["SSH_USER"],
            password=os.environ.get("SSH_PASS"),
            key_filename=os.environ.get("SSH_KEY"),
            port=int(os.environ.get("SSH_PORT", "22")),
            iperf_bin=os.environ.get("IPERF_BIN", "iperf3"),
        )

    # ── call/return ──────────────────────────────────────────────────────
    def run(self, command: str) -> Result:
        """Run a command and block for its result."""
        _stdin, stdout, stderr = self._client.exec_command(command)
        rc = stdout.channel.recv_exit_status()
        out = stdout.read().decode("utf-8", "replace")
        err = stderr.read().decode("utf-8", "replace")
        return Result(stdout=out, stderr=err, rc=rc)

    # ── long-running lifecycle ───────────────────────────────────────────
    def start(self, command: str, *, kind: str = "cmd") -> OpHandle:
        """Launch `command` in the background; return a handle to manage it."""
        op_id = uuid.uuid4().hex[:8]
        logfile = f"/tmp/ra_{op_id}.log"
        launcher = f"nohup {command} > {shlex.quote(logfile)} 2>&1 & echo $!"
        r = self.run(launcher)
        if not r.ok or not r.stdout.strip():
            raise RuntimeError(f"failed to launch: {r}")
        pid = int(r.stdout.strip().split()[-1])
        return OpHandle(id=op_id, host=self.host, kind=kind, pid=pid,
                        logfile=logfile, command=command)

    def status(self, h: OpHandle) -> str:
        """'running' or 'exited'."""
        r = self.run(f"kill -0 {h.pid} 2>/dev/null && echo running || echo exited")
        return r.stdout.strip()

    def output(self, h: OpHandle, *, tail: int | None = None) -> str:
        """Captured stdout+stderr of the backgrounded process so far."""
        if tail:
            return self.run(f"tail -n {int(tail)} {shlex.quote(h.logfile)}").stdout
        return self.run(f"cat {shlex.quote(h.logfile)}").stdout

    def kill(self, h: OpHandle) -> Result:
        """TERM then KILL the process."""
        return self.run(
            f"kill {h.pid} 2>/dev/null; sleep 0.3; kill -9 {h.pid} 2>/dev/null; echo done"
        )

    # ── iperf convenience ────────────────────────────────────────────────
    def iperf_server(self, *, port: int = 5201, extra: str = "") -> OpHandle:
        cmd = f"{self.iperf_bin} -s -p {int(port)} {extra}".strip()
        return self.start(cmd, kind="iperf-server")

    def iperf_client(self, target: str, *, port: int = 5201,
                     duration: int = 10, extra: str = "") -> OpHandle:
        cmd = (f"{self.iperf_bin} -c {shlex.quote(target)} -p {int(port)} "
               f"-t {int(duration)} {extra}").strip()
        return self.start(cmd, kind="iperf-client")

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "CentosHost":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
