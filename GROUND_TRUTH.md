# Ground Truth — Sandboxed Agent + Resource-Access Environment

Status: **living document**. This is the basis for design decisions and specs.
Keep it current; when a decision changes, update the decision log at the bottom
rather than silently editing history.

Last updated: 2026-07-01

---

## 1. Problem statement

**Specific (now):** Give an AI agent (currently Claude Code, on Ubuntu 24.04)
constrained access to:
- a Windows Server 2012 R2 VM (reached today via `evil-winrm-py`, admin creds),
- a CentOS 7 VM (runs `iperf`),
- and, through those, a set of **hardware devices**.

The agent must be able to do genuinely useful things (run a handful of Python
scripts, list dirs, kill hung processes, run device commands) while being
**unable** to harm the hardware devices — directly or indirectly.

**Broader (durable):** A reusable environment that (a) confines the agent, and
(b) exposes clean, authenticated **interfaces** to external resources (VMs,
devices, network services). The *same interfaces*, minus the confinement, are
what deterministic component-test scripts need. So the environment is really a
**resource-access layer** shared by two consumers:
- an **agent** (development + exploratory testing),
- **deterministic scripts** (automated component testing).

The agent is scaffolding used to *discover* automation; the endpoint is scripts
that need no AI.

---

## 2. Goals / Non-goals

**Goals**
- Protect the hardware devices from harmful agent actions (direct or indirect).
- One infrastructure serving both the agent and deterministic scripts ("don't
  build it twice").
- Usable by the whole team, including testers with little/no dev experience.
- A clear path from agent-assisted exploration → durable deterministic scripts.
- Don't close doors on a future hosted service (see §11), but don't design it yet.

**Non-goals (for now)**
- Prompt-injection defense is **not** a priority (acknowledged as real, but not
  the driver).
- An audit trail is **not** required.
- The hosted-service design space is explicitly **out of scope** for this phase.

---

## 3. Threat model

- **Primary asset:** the hardware devices, which are reached *through* the VMs
  and software the agent touches.
- **Primary threat:** the agent doing something it shouldn't — a destructive
  mistake — against a device, directly or indirectly via a VM/software.
- **Secondary concerns:** network-configuration changes, data loss.
- **Not in scope:** prompt injection; untrusted model vendor; compliance/audit.
- **Social driver:** must be defensible to a skeptical team lead. Assurances
  must be structural ("the packets have nowhere to go"), not advisory ("we told
  it not to").
- **Recoverability:** (TBD — how precious/recoverable are the VMs and devices?)

---

## 4. Core architectural principles

### 4.1 Two boundaries, doing different jobs
1. **OS sandbox** (bubblewrap/nsjail): protects the *host* — filesystem to the
   project dir, restricted network egress. Does **not** by itself protect the
   devices.
2. **Operation allowlist** (broker/tool layer): the wall that actually protects
   the devices. The agent may invoke only enumerated operations.

Do not sell the OS sandbox as device protection. It is host hygiene + defense in
depth.

### 4.2 The allowlist is only real if it can't be bypassed
The agent must **never hold credentials** and must have **no network
reachability** to the VMs/devices. A separate **broker** holds creds + owns the
connections and exposes only allowlisted operations. Then it doesn't matter what
tools the agent has (incl. Bash) — there is no route to a device except through
the broker's enumerated operations.

### 4.3 Layering (policy lives in the broker, on purpose)
```
Layer 0  library        Raw capability. Sessions, credential injection,
                        per-device drivers/profiles, command-catalog DATA
                        access. NO policy — it can do anything.
Layer 1  BROKER service Layer 0 + POLICY ENGINE (allow/confirm/deny catalog)
                        + auth + remote transport (HTTP+JSON) + session
                        lifecycle. THE enforcement point. Runs OUTSIDE the
                        sandbox. (Future hosted service is this, evolved.)
Layer 2a MCP adapter    Thin. Exposes the small fixed tool surface to Claude
                        Code.
Layer 2b det. scripts   Trusted → import Layer 0 directly (bypass policy),
                        or call the broker API. Policy is for the AGENT,
                        not for vetted scripts.
```
Trust is expressed by **which door you use**: agent → broker (policy enforced);
vetted script → Layer 0 (policy bypassed, by design).

---

## 5. Network / process topology (DECIDED)

- **Broker runs OUTSIDE the sandbox** (host network namespace). Holds creds and
  all connections to VMs/devices.
- **Agent runs INSIDE a private network namespace** that can reach **only**:
  1. the **broker** (localhost), and
  2. the **mTLS proxy** (ghostunnel → corporate LLM service).
- The sandboxed agent **cannot route to** the Windows/CentOS/device IPs at all.
- Complexity of this topology is accepted; we'll find ways to manage it.
- bubblewrap vs nsjail: **open** (both support net namespaces). Leaning toward
  whichever is more ergonomic for a persistent, multi-user broker + per-run agent
  wrapper.

---

## 6. Credentials (DECIDED direction)

- Today: creds live in humans' heads; **shared, not per-user**.
- Direction: wrapper prompts for creds at startup → stored in a keyring
  (`keyctl` / kernel keyring works and avoids the PuTTY/other-keychain issues).
- Creds are loaded into the **broker only** — never exported into the agent's
  shell or MCP environment.
- A future **agent-specific limited Windows account** (vs. the current admin
  account) is desired as **defense in depth** (belt = server-side limited
  account; suspenders = broker allowlist). Make the case to the team.

---

## 7. Resources (initial set)

| Resource        | Access today        | Role                                    |
|-----------------|---------------------|-----------------------------------------|
| Windows 2012 R2 | evil-winrm-py, admin| Runs Python scripts that talk to devices; runs a team-built CLI exe |
| CentOS 7        | ssh                 | Runs `iperf` (network utility)          |
| Hardware devices| via Windows scripts + a command interface | The protected asset |

Notes:
- Windows Python scripts **communicate with the hardware devices**.
- Devices also expose a **command interface** with a finite, **non-composable**
  set of commands (no shell, no chaining).

---

## 8. Device command model (DECIDED shape)

Thousands of commands; they **vary per device**; discovering/analyzing a device's
command set is itself an agent use case. Therefore:

- **Do NOT** model one MCP tool per command (won't fit context; varies per device).
- Fixed, small, data-driven tool surface (search + invoke pattern):
  - `device_list_commands(device, filter)` — paginated/filtered names + summaries.
  - `device_search_commands(device, query)` — find by query.
  - `device_describe_command(device, name)` — args/schema/help for one command.
  - `device_run_command(device, name, args)` — the single execution path.
- **Discovery is safe by construction:** list/search/describe are read-only;
  listing a command ≠ running it. No policy needed for exploration.

### 8.1 Command catalog = second durable artifact
- `device_run_command` consults a **per-device command catalog** classifying each
  command: `allow` / `confirm` / `deny` / `unknown`.
- **Existing asset:** there is already a **database of commands** from devices with
  **human-applied classification attributes**. Claude has built a **classifier**
  on that data that **performs decently as a starting point**.
- Classification is **fairly but not perfectly** derivable → human ratification
  stays in the loop. The agent can *propose* classifications; humans confirm.
- Rough magnitude: **~<10% of commands are "dangerous."**

### 8.2 Policy is tri-state; runtime interprets `confirm`
- Policy decision ∈ `{allow, deny, confirm}`.
- Interactive agent → `confirm` = prompt the human.
- (Future) unattended → `confirm` = **deny unless the run's config pre-authorizes**
  that command. (Keeps one catalog serving both worlds; nothing dangerous runs
  silently headless.)

---

## 9. Sessions & operation lifecycle (DECIDED requirements)

- Support **multiple concurrent sessions to the same resource** (e.g. several ssh
  sessions to one VM; iperf client + server).
- Operations aren't all call/return. Long-running/killable ops (esp. `iperf`) need
  a lifecycle: `start() -> handle`, `status(handle)`, `kill(handle)`.
- Named/pooled sessions must be in **Layer 0 from day one** (painful to retrofit).

---

## 10. Per-run configuration (DECIDED direction)

- A per-run config file (YAML/TOML) declares **this run's resource set** (which
  VMs/devices, connection params, session limits).
- Users may run against **different sets** → config is **per run**, not global.
- Wrapper reads config → prompts for the creds those resources need → starts the
  broker → launches the agent (Claude Code) with the MCP adapter pointed at that
  config.
- Same config format is consumable by deterministic scripts.
- Testers **pick** a config; they don't author one from scratch.

---

## 11. Scope decision: interactive now, hosted later

- **Now:** interactive agent use (Claude Code). Local broker on the host next to a
  sandboxed agent.
- **Later (doors open, NOT designed now):** a hosted service that spins up a broker
  from provided config/creds, runs deterministic scripts, and reports results back
  to testers. Treated as validation pressure on the layering (forces networked
  broker, config+creds spin-up, import-clean Layer 0) — but its design space is
  deferred.

---

## 12. Technology choices

| Concern            | Choice / lean            | Status   |
|--------------------|--------------------------|----------|
| Agent runtime      | Claude Code              | Current  |
| OS sandbox         | bubblewrap **or** nsjail | Open     |
| mTLS proxy to LLM  | ghostunnel (lean)        | Likely   |
| Corporate LLM      | OpenAI + Anthropic APIs behind an **mTLS proxy** | Fact |
| Broker wire proto  | HTTP + JSON              | Decided (no strong counter-pref) |
| Credential store   | keyring via `keyctl`     | Likely   |
| Layer 0 language   | Python                   | Decided  |

---

## 13. Agent → deterministic-script trajectory

- Agent explores/executes via the broker; **the broker logs the underlying
  Layer-0 calls**.
- That log is a **draft of the deterministic script** (same library calls).
- Bridge: AI figures it out → log becomes script → script runs with no AI.

---

## 14. Open questions (to resolve before/within design)

1. **Device metadata for classification:** how much structure the device command
   interfaces expose (get/set, read/write, categories, help text) — drives how
   much of the catalog is derived vs. hand-curated. *(Partial answer: existing
   classified DB + decent classifier exist; still "fairly, not perfectly"
   classifiable.)*
2. **bubblewrap vs nsjail** for the two roles (persistent broker-adjacent wrapper
   vs. per-run agent confinement).
3. **VM/device recoverability** (how precious; snapshot/rebuild time) — calibrates
   how aggressive the allowlist defaults must be.
4. **Default policy posture** for unknown commands (default-deny vs.
   query-allow/mutate-confirm), given the classifier's accuracy.
5. **Exact packaging** of Layer 0 so it's trivially usable standalone on a
   separate, identically-configured Ubuntu VM where deterministic scripts run.

---

## 15. Decision log

| Date       | Decision                                                        |
|------------|-----------------------------------------------------------------|
| 2026-07-01 | Asset = hardware devices, reached through VMs/software.         |
| 2026-07-01 | Two boundaries: OS sandbox (host) vs. operation allowlist (device). |
| 2026-07-01 | Broker outside sandbox; agent in private netns reaching only broker + ghostunnel. |
| 2026-07-01 | Agent never holds creds or VM/device network reachability.      |
| 2026-07-01 | Layering: Layer 0 library / broker (policy) / MCP adapter / scripts. Policy in broker; trusted scripts bypass via Layer 0. |
| 2026-07-01 | Device tools = list/search/describe/run (search+invoke), not one-tool-per-command. |
| 2026-07-01 | Per-device command catalog is a durable artifact; tri-state policy {allow, confirm, deny}. |
| 2026-07-01 | Allowlist of whole operations preferred over filtering PowerShell / full shell. |
| 2026-07-01 | Scope: interactive now; hosted service deferred, doors kept open. |
| 2026-07-01 | Broker wire protocol = HTTP + JSON.                             |
| 2026-07-01 | Sessions: multiple concurrent per resource; lifecycle start/status/kill. |
| 2026-07-01 | MVP spike landed in `mvp/`: Layer-0 Windows (pypsrp) + CentOS/iperf (paramiko) drivers, thin combined MCP server, auto-recording of agent actions into runnable deterministic scripts. No sandbox/policy yet (additive). Drives evil-winrm-py's protocol directly rather than the interactive CLI. |
