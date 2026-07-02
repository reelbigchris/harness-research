#!/usr/bin/env python3
"""Thin MCP adapter (Layer 2a spike) — gives Claude Code a way to drive the
Windows VM and the CentOS VM, and records every action into a runnable
deterministic script.

Credentials come from env vars (WINRM_* / SSH_*) and stay in THIS process. The
agent calls tools; it never sees the secrets. Connections are lazy, so you only
need creds for the resources you actually use.

Smoke-test without an agent:  python mcp_server.py --selftest
Otherwise Claude Code launches it over stdio (see README).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mcp.server.fastmcp import FastMCP  # noqa: E402

from resource_access import win, centos, OpHandle  # noqa: E402
from resource_access.recorder import ScriptRecorder  # noqa: E402

HERE = Path(__file__).resolve().parent
RUN_ID = os.environ.get("RUN_ID") or "session"
recorder = ScriptRecorder(HERE / "generated" / f"{RUN_ID}.py", package_dir=HERE)

# Live registry of long-running ops, so the agent can refer to them by id.
HANDLES: dict[str, OpHandle] = {}

mcp = FastMCP("resource-access")


# ── Windows tools ────────────────────────────────────────────────────────
@mcp.tool()
def win_run_ps(script: str) -> str:
    """Run a PowerShell snippet on the Windows VM; returns rc + output."""
    result = win().run_ps(script)
    recorder.record(f"win().run_ps(r'''{script}''')")
    return str(result)


@mcp.tool()
def win_run_cmd(command: str) -> str:
    """Run a cmd.exe command line on the Windows VM."""
    result = win().run_cmd(command)
    recorder.record(f"win().run_cmd(r'''{command}''')")
    return str(result)


@mcp.tool()
def win_run_python(script_path: str, args: list[str] | None = None) -> str:
    """Run an on-box Python script: python <script_path> <args>."""
    result = win().run_python(script_path, args)
    recorder.record(f"win().run_python({script_path!r}, {args!r})")
    return str(result)


@mcp.tool()
def win_list_dir(path: str) -> str:
    """List a directory on the Windows VM."""
    result = win().list_dir(path)
    recorder.record(f"win().list_dir({path!r})")
    return str(result)


@mcp.tool()
def win_kill(pid: int) -> str:
    """Force-kill a process by PID on the Windows VM."""
    result = win().kill(pid)
    recorder.record(f"win().kill({pid})")
    return str(result)


# ── CentOS tools ─────────────────────────────────────────────────────────
@mcp.tool()
def centos_run(command: str) -> str:
    """Run a shell command on the CentOS VM and block for its result."""
    result = centos().run(command)
    recorder.record(f"centos().run(r'''{command}''')")
    return str(result)


@mcp.tool()
def centos_iperf_server(port: int = 5201) -> str:
    """Start a backgrounded iperf server. Returns an op id for status/output/kill."""
    h = centos().iperf_server(port=port)
    HANDLES[h.id] = h
    recorder.record_raw(f"h_{h.id} = centos().iperf_server(port={port})")
    return f"started {h}  (op id: {h.id})"


@mcp.tool()
def centos_iperf_client(target: str, port: int = 5201, duration: int = 10) -> str:
    """Start a backgrounded iperf client against `target`. Returns an op id."""
    h = centos().iperf_client(target, port=port, duration=duration)
    HANDLES[h.id] = h
    recorder.record_raw(
        f"h_{h.id} = centos().iperf_client({target!r}, port={port}, duration={duration})"
    )
    return f"started {h}  (op id: {h.id})"


# ── op lifecycle (CentOS long-running) ───────────────────────────────────
@mcp.tool()
def op_status(op_id: str) -> str:
    """Check whether a backgrounded op is 'running' or 'exited'."""
    h = _handle(op_id)
    recorder.record(f"centos().status(h_{op_id})")
    return centos().status(h)


@mcp.tool()
def op_output(op_id: str, tail: int | None = None) -> str:
    """Return captured output of a backgrounded op (optionally last `tail` lines)."""
    h = _handle(op_id)
    recorder.record(f"centos().output(h_{op_id}, tail={tail!r})")
    return centos().output(h, tail=tail)


@mcp.tool()
def op_kill(op_id: str) -> str:
    """Terminate a backgrounded op."""
    h = _handle(op_id)
    recorder.record(f"centos().kill(h_{op_id})")
    return str(centos().kill(h))


def _handle(op_id: str) -> OpHandle:
    if op_id not in HANDLES:
        raise ValueError(f"unknown op id: {op_id} (known: {list(HANDLES)})")
    return HANDLES[op_id]


# ── smoke test ───────────────────────────────────────────────────────────
def _selftest() -> int:
    if os.environ.get("WINRM_HOST"):
        print("[windows]", win().run_cmd("whoami"))
    if os.environ.get("SSH_HOST"):
        print("[centos]", centos().run("hostname && cat /etc/redhat-release"))
    if not os.environ.get("WINRM_HOST") and not os.environ.get("SSH_HOST"):
        print("Set WINRM_HOST and/or SSH_HOST to test a resource.")
    return 0


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        raise SystemExit(_selftest())
    mcp.run()  # stdio transport for Claude Code
