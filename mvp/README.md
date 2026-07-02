# MVP — agent → Windows + CentOS VMs, with auto-recorded deterministic scripts

The smallest thing that solves your actual conundrum:
1. Claude Code can drive the Windows Server 2012 R2 VM (WinRM) and the CentOS 7
   VM (SSH, incl. long-running `iperf`).
2. Every action is auto-recorded into a **runnable Python script** that needs no AI.

It deliberately skips the sandbox/broker/policy layers (those are additive —
see `../GROUND_TRUTH.md` §6 and `../design/DESIGN.md` §6). But it already keeps
the one principle that matters: **the agent never sees credentials** — they live
in the MCP server process. Connections are lazy, so you only need creds for the
resources you actually touch.

## Why pypsrp / paramiko, not the interactive CLIs
`evil-winrm-py` is an interactive WinRM/PSRP client; scripting its shell is
brittle and yields nothing reusable. `pypsrp` (Windows) and `paramiko` (SSH)
speak the same protocols as clean function calls, so deterministic scripting
falls out for free.

## 1. Install
```bash
cd mvp
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

## 2. Set credentials (stay in your shell/env, not in git)
```bash
# Windows (WinRM)
export WINRM_HOST=10.0.12.34
export WINRM_USER='Administrator'
export WINRM_PASS='...'
export WINRM_AUTH=ntlm          # 2012 R2 workgroup + local admin: usually ntlm
export WINRM_SSL=0              # 1 if HTTPS/5986
# export WINRM_PORT=5985
# export WIN_ALLOWED_SCRIPTS='collect_telemetry.py,reset_link.py'

# CentOS (SSH) — password OR key
export SSH_HOST=10.0.12.50
export SSH_USER='root'
export SSH_PASS='...'          # or:  export SSH_KEY=~/.ssh/id_rsa
# export SSH_PORT=22
# export IPERF_BIN=iperf3       # set to 'iperf' if you run iperf2
```

## 3. Smoke-test the connections (no agent yet)
```bash
python mcp_server.py --selftest
```
Tests whichever of Windows/CentOS you set env for. If this works, the hard part
is done.

## 4. Register the server with Claude Code
From the `mvp` directory (so it inherits your env), at project scope:
```bash
claude mcp add resources -s project -- "$(pwd)/.venv/bin/python" "$(pwd)/mcp_server.py"
```
Then start `claude` from this directory. Tools the agent gets:

| Tool | Does |
|---|---|
| `win_run_ps`, `win_run_cmd` | PowerShell / cmd on Windows |
| `win_run_python` | run an on-box script (allowlist-checked) |
| `win_list_dir`, `win_kill` | list a dir / kill a PID |
| `centos_run` | blocking shell command on CentOS |
| `centos_iperf_server`, `centos_iperf_client` | start backgrounded iperf, returns an **op id** |
| `op_status`, `op_output`, `op_kill` | drive a backgrounded op by id |

> Creds are read from the env of the process that launches the server, so start
> `claude` from the shell where you exported them. (Keyring replaces this later —
> GROUND_TRUTH §6.)

## 5. Use it, then collect your script
Every call the agent makes is appended to:
```
mvp/generated/<RUN_ID>.py       # RUN_ID defaults to "session"
```
Set `export RUN_ID=link-reset-test` before launching to name the file per task.
Long-running ops are recorded as handle variables (`h_ab12 = centos().iperf_server(...)`)
so the script can drive them just like the agent did.

The generated file is **standalone and runnable**:
```bash
python generated/link-reset-test.py     # reproduces the actions, no AI
```
Edit it — add assertions, add a wait between iperf start and `op_output` — and it
becomes a component test. That's the whole scaffold-then-hand-off loop, working
on day one.

## What this is NOT (yet)
- No network sandbox / netns / ghostunnel — the agent process can still reach the LAN.
- No policy engine — `WIN_ALLOWED_SCRIPTS` is the only guard, marking where policy
  will slot in.
- Single session per host; no device command catalog yet.

These are additive hardening steps, not prerequisites to getting value.
