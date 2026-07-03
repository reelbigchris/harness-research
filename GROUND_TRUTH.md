# Ground Truth — Sandboxed Agent + Resource-Access Environment

Status: **living document**. This is the basis for design decisions and specs.
Keep it current; when a decision changes, update the decision log at the bottom
rather than silently editing history.

Last updated: 2026-07-01

---

## 1. Problem statement

**The problem (general):** A **lab environment** of heterogeneous, unevenly-precious
resources — VMs of various OSes, irreplaceable **hardware**, **test equipment**
(signal generators, scopes, power supplies, …), network gear — and a way to let
AI agents interact with all of it **safely** *and* **at all**. "At all" is half
the problem: much lab pain is just **auth** (VISA resource strings, GPIB/LXI
addresses, instrument logins, keychain/PuTTY messes). So the environment is a
**resource-access layer** that (a) confines the agent, and (b) exposes clean,
authenticated **interfaces** to every resource kind — extensible via an open
**driver registry** (§7) as we're willing to take on more complexity.

The *same interfaces*, minus the confinement, are what deterministic
component-test scripts need. So the layer is shared by two consumers:
- an **agent** (development + exploratory testing),
- **deterministic scripts** (automated component testing).

The agent is scaffolding used to *discover* automation; the endpoint is scripts
that need no AI.

**The presenting case (what kicked this off):** an agent (Claude Code, on Ubuntu
24.04) driving a Windows Server 2012 R2 VM (`evil-winrm-py`, admin creds), a
CentOS 7 VM (`iperf` over ssh), and — through those — a set of **hardware
devices**. Do genuinely useful things (run scripts, list dirs, kill hung
processes, run device commands) while **unable** to harm the hardware, directly
or indirectly. This is now the **first concrete instance**, not the scope.

---

## 2. Goals / Non-goals

**Goals**
- Protect the precious, hard-to-recover resources (hardware, test equipment,
  live DUTs) from harmful agent actions — direct or indirect.
- Two goods, somewhat independent: **uniform authenticated access** ("at all",
  valuable even for benign resources) *and* **safety curation** (the allowlist,
  only for the dangerous stuff).
- **Extensible to new resource kinds** without re-architecting — an open driver
  registry, complexity added only when we choose to (§7).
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

- **Primary asset:** the **irreplaceable / hard-to-recover** resources (hardware
  devices, expensive test equipment, live DUTs), often reached *through* the VMs
  and software the agent touches.
- **Primary threat:** the agent making a destructive mistake against a precious
  resource, directly or indirectly via a VM/software.
- **Secondary concerns:** network-configuration changes, data loss.
- **Not in scope:** prompt injection; untrusted model vendor; compliance/audit.
- **Social driver:** must be defensible to a skeptical team lead. Assurances
  must be structural ("the packets have nowhere to go"), not advisory ("we told
  it not to").
- **Recoverability is the primary capability dial** (was a footnote; now a
  first-class axis). How much *raw* capability to expose is set per-resource by
  how recoverable it is:
  - snapshot-restorable VM → lean **permissive** (a shell is fine; roll back on
    a mistake) — this is where "do whatever, the libraries allow it" is *safe*;
  - irreplaceable hardware / live equipment that can damage a DUT → **curated
    catalog only**, default-deny on unknown.
  Secondary dials: **curation maturity** (unknown → confirm early, earns `allow`
  over time) and **read-vs-mutate** (discovery is safe by construction always).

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

### 4.3 Components (policy lives in the broker, on purpose)
Named components, no numbered-layer scheme.
```
access layer      Raw capability. Sessions, credential injection, per-device
(resource_access) drivers/profiles, command-catalog DATA access. NO policy —
                  it can do anything.
BROKER service    Access layer + POLICY ENGINE (allow/confirm/deny catalog)
                  + auth + remote transport (HTTP+JSON) + session lifecycle.
                  THE enforcement point. Runs OUTSIDE the sandbox. (Future
                  hosted service is this, evolved.)
MCP adapter       Thin. Exposes the small fixed tool surface to Claude Code.
scripts           Trusted → import the access layer directly (bypass policy),
                  or call the broker API. Policy is for the AGENT, not for
                  vetted scripts.
```
Trust is expressed by **which door you use**: agent → broker (policy enforced);
vetted script → access layer (policy bypassed, by design).

**Run-script has two doors (see spec §8):** the *agent's* own `run-script`
(during development, inside the sandbox) is a **broker client** — policy is
enforced, and the network namespace makes that structural (an in-sandbox script
physically cannot reach the access layer or a device). The access-layer direct
door exists only OUTSIDE the sandbox, for vetted scripts a human/CI runs. The
script is written against one injected `resources` handle so the same text works
through either door.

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

## 7. Resource taxonomy & the driver registry

Resources are heterogeneous. Each **resource kind** is provided by a **driver**
in an **open registry** — `kind` is *not* a closed enum; adding a new kind means
registering a new driver, not editing the core. Two broad shapes:

- **Arbitrary-shell hosts** (VMs: Windows/WinRM, Linux/ssh). Powerful and
  general, but resist curation — "run any command" is the **hard case**. Usually
  recoverable (snapshot), so lean permissive.
- **Classifiable command surfaces** (hardware devices, and **test equipment** —
  e.g. SCPI/VISA instruments). A finite, non-composable command set (no shell,
  no chaining) → fits the list/search/describe/run + allow/confirm/deny catalog
  model (§8) directly. This is the **general, well-behaved case**; the
  arbitrary-shell host is the outlier. Often precious → curated.

**Initial concrete set (the presenting case):**

| Resource        | Kind / driver       | Recoverability | Role                         |
|-----------------|---------------------|----------------|------------------------------|
| Windows 2012 R2 | shell host (WinRM)  | snapshot       | Runs Python scripts that talk to devices; runs a team-built CLI exe |
| CentOS 7        | shell host (ssh)    | snapshot       | Runs `iperf` (network utility) |
| Hardware devices| command surface     | **precious**   | The protected asset          |

Notes:
- Windows Python scripts **communicate with the hardware devices**.
- Devices expose a **command interface** with a finite, non-composable command
  set — the same shape a SCPI test instrument exposes.
- New kinds (test equipment, network gear, other instruments) plug in as drivers
  as we're willing to take on the complexity.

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
- Named/pooled sessions must be in the **access layer from day one** (painful to retrofit).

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
  broker, config+creds spin-up, import-clean access layer) — but its design space is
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
| Access-layer language | Python                | Decided  |
| Driver model       | open registry / plug-in per resource kind | Decided |

---

## 13. Agent → deterministic-script trajectory

- The **deliverable is a polished script the agent AUTHORS** against the
  access-layer SDK to meet the objective — setup, the operations that matter,
  assertions, teardown, parameterized over the inventory. A component test is
  intentional; it is **not** a transcript.
- The agent verifies its own work by running that script through the same
  broker-gated path (agent-mode `run-script`) before hand-off: "works in dev"
  ⇒ "works headless" with the right pre-authorization.
- **Auto-recording of the agent's calls is retained as AUDIT / provenance**
  (and an optional rough sketch to refactor from) — not as the output.
  *Recording = provenance; authorship = deliverable.*
- This raises the bar on the SDK: the injected `resources` handle is a **public
  authoring surface**, not an internal detail — it must be pleasant to write
  real scripts against.
- Bridge: AI figures it out → agent writes the script → script runs with no AI.

---

## 14. Open questions (to resolve before/within design)

1. **Device metadata for classification:** how much structure the device command
   interfaces expose (get/set, read/write, categories, help text) — drives how
   much of the catalog is derived vs. hand-curated. *(Partial answer: existing
   classified DB + decent classifier exist; still "fairly, not perfectly"
   classifiable.)*
2. **bubblewrap vs nsjail** for the two roles (persistent broker-adjacent wrapper
   vs. per-run agent confinement).
3. **Per-resource recoverability** (how precious; snapshot/rebuild time). *Now
   elevated to the primary capability dial (§3):* how recoverable a resource is
   sets how much raw capability to expose. Still open: capturing recoverability
   per resource (a field on the resource config) and the exact posture each tier
   maps to.
4. **Default policy posture** for unknown commands (default-deny vs.
   query-allow/mutate-confirm), given the classifier's accuracy.
5. **Exact packaging** of the access layer so it's trivially usable standalone on a
   separate, identically-configured Ubuntu VM where deterministic scripts run.

---

## 15. Decision log

| Date       | Decision                                                        |
|------------|-----------------------------------------------------------------|
| 2026-07-01 | Asset = hardware devices, reached through VMs/software.         |
| 2026-07-01 | Two boundaries: OS sandbox (host) vs. operation allowlist (device). |
| 2026-07-01 | Broker outside sandbox; agent in private netns reaching only broker + ghostunnel. |
| 2026-07-01 | Agent never holds creds or VM/device network reachability.      |
| 2026-07-01 | Components: access layer (raw) / broker (policy) / MCP adapter / scripts. Policy in broker; trusted scripts bypass via the access layer. |
| 2026-07-01 | Device tools = list/search/describe/run (search+invoke), not one-tool-per-command. |
| 2026-07-01 | Per-device command catalog is a durable artifact; tri-state policy {allow, confirm, deny}. |
| 2026-07-01 | Allowlist of whole operations preferred over filtering PowerShell / full shell. |
| 2026-07-01 | Scope: interactive now; hosted service deferred, doors kept open. |
| 2026-07-01 | Broker wire protocol = HTTP + JSON.                             |
| 2026-07-01 | Sessions: multiple concurrent per resource; lifecycle start/status/kill. |
| 2026-07-01 | MVP spike landed in `mvp/`: access-layer Windows (pypsrp) + CentOS/iperf (paramiko) drivers, thin combined MCP server, auto-recording of agent actions into runnable deterministic scripts. No sandbox/policy yet (additive). Drives evil-winrm-py's protocol directly rather than the interactive CLI. |
| 2026-07-02 | Renamed "Layer 0" → **access layer**; dropped the numbered-layer scheme (access layer / broker / MCP adapter / scripts). Package stays `resource_access`. |
| 2026-07-02 | Deliverable = a **polished script the agent AUTHORS** against the access-layer SDK; auto-recording demoted to audit/provenance (was: recorded log = draft script). §13. |
| 2026-07-02 | `run-script` has **two doors**: agent-mode = broker client (policy enforced, confined structurally by the netns); trusted-mode (outside sandbox) = access-layer direct, or unattended broker with pre-authorization. One injected `resources` handle serves both. Spec §8. |
| 2026-07-02 | CLI surface, all driven by the inventory file: `store-creds` / `verify-auth` (NEW, read-only preflight) / `launch-agent` / `run-script`. Spec §6. |
| 2026-07-02 | Credential store must be the **user/persistent keyring (`@u`)**, not a session keyring, so creds survive between separate CLI invocations. |
| 2026-07-02 | Reframed the problem as a **general lab environment** (heterogeneous, unevenly-precious resources: VMs, hardware, test equipment, network gear); Windows/CentOS/device demoted to the first concrete instance. Two goods named: uniform auth ("at all") + safety curation. |
| 2026-07-02 | Resource kinds provided by an **open driver registry** (not a closed enum). Classifiable command surfaces (devices, SCPI/VISA test equipment) are the general well-behaved case; arbitrary-shell hosts (Windows/Linux) are the outlier hard case. |
| 2026-07-02 | **Recoverability is the primary dial** for how much raw capability to expose per resource: snapshot-restorable → permissive; irreplaceable → curated/default-deny. Secondary dials: curation maturity, read-vs-mutate. §3. |
