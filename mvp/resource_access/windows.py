"""Windows host driver over WinRM/PSRP (the protocol evil-winrm-py speaks).

Uses pypsrp directly rather than driving the interactive evil-winrm-py shell,
so every action is a clean call/return -> trivially scriptable and testable.

Policy is intentionally NOT here (that belongs in the broker later). The only
guard present is an optional script allowlist, included to show where policy
will slot in — leave it None to disable.
"""

from __future__ import annotations

import os

from pypsrp.client import Client

from .common import Result


class WinHost:
    """A single WinRM session to a Windows host.

    Credentials live inside this object (i.e. inside whatever process holds it
    — the MCP server or a script), never in the agent's prompt or environment.
    """

    def __init__(
        self,
        host: str,
        username: str,
        password: str,
        *,
        port: int | None = None,
        ssl: bool = False,
        auth: str = "ntlm",
        cert_validation: bool = False,
        allowed_scripts: list[str] | None = None,
    ) -> None:
        self.host = host
        self.username = username
        self._allowed_scripts = allowed_scripts
        self._client = Client(
            host,
            username=username,
            password=password,
            ssl=ssl,
            port=port,
            auth=auth,
            cert_validation=cert_validation,
        )

    # ── construction helper ──────────────────────────────────────────────
    @classmethod
    def from_env(cls) -> "WinHost":
        """Build from WINRM_* environment variables (spike credential path).

        Optional WIN_ALLOWED_SCRIPTS is a comma-separated list of script
        basenames; if set, run_python() refuses anything not listed.
        """
        allow = os.environ.get("WIN_ALLOWED_SCRIPTS")
        return cls(
            host=os.environ["WINRM_HOST"],
            username=os.environ["WINRM_USER"],
            password=os.environ["WINRM_PASS"],
            port=int(os.environ["WINRM_PORT"]) if os.environ.get("WINRM_PORT") else None,
            ssl=os.environ.get("WINRM_SSL", "").lower() in ("1", "true", "yes"),
            auth=os.environ.get("WINRM_AUTH", "ntlm"),
            allowed_scripts=[s.strip() for s in allow.split(",")] if allow else None,
        )

    # ── operations ───────────────────────────────────────────────────────
    def run_ps(self, script: str) -> Result:
        """Run a PowerShell snippet."""
        output, streams, had_errors = self._client.execute_ps(script)
        stderr = "\n".join(str(e) for e in streams.error) if had_errors else ""
        return Result(stdout=output or "", stderr=stderr, rc=1 if had_errors else 0)

    def run_cmd(self, command: str) -> Result:
        """Run a cmd.exe command line, returning stdout/stderr/rc."""
        stdout, stderr, rc = self._client.execute_cmd(command)
        return Result(stdout=stdout or "", stderr=stderr or "", rc=rc)

    def run_python(self, script_path: str, args: list[str] | None = None) -> Result:
        """Run one of the on-box Python scripts: `python <script_path> <args>`.

        If an allowlist was configured, the script basename must be in it.
        """
        base = os.path.basename(script_path.replace("\\", "/"))
        if self._allowed_scripts is not None and base not in self._allowed_scripts:
            return Result(stdout="", stderr=f"script not allowlisted: {base}", rc=126)
        argline = " ".join(_quote(a) for a in (args or []))
        return self.run_cmd(f'python "{script_path}" {argline}'.rstrip())

    def list_dir(self, path: str) -> Result:
        """List a directory (name, length, last write time)."""
        ps = (
            f"Get-ChildItem -LiteralPath '{path}' | "
            "Select-Object Name,Length,LastWriteTime | Format-Table -AutoSize | Out-String"
        )
        return self.run_ps(ps)

    def kill(self, pid: int) -> Result:
        """Force-kill a process by PID."""
        return self.run_ps(f"Stop-Process -Id {int(pid)} -Force")

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "WinHost":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def _quote(arg: str) -> str:
    return arg if arg and all(c not in arg for c in ' "\t') else '"' + arg.replace('"', '\\"') + '"'
