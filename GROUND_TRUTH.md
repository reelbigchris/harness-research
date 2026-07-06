# Ground Truth — Sandboxed Agent + Resource-Access Environment

Status: **living document**. This is the basis for design decisions and specs.
Keep it current; when a decision changes, update the decision log at the bottom
rather than silently editing history.

Last updated: 2026-07-04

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

**The presenting pain (component testing today):** component tests are manual
procedures. A tester walks steps that hop across the device's own CLI, several
VMs (Windows and Linux, common and bespoke tools), and traffic/test equipment —
copy-pasting command output and log contents as **evidence** at each step.
It is slow and error-prone, and setup mistakes often surface hours into a
procedure. The device's own command interface is an element of *every* test
procedure and all development. So the automated deliverable is not just
pass/fail: it is the **evidence bundle** (§13), and the source spec for a
script is the existing manual procedure.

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
- Runs produce their **evidence bundle automatically** — per-step, timestamped
  capture of commands/output/logs (the thing testers copy-paste by hand today).
- Don't close doors on a future hosted service (see §11), but don't design it yet.

**Non-goals (for now)**
- Prompt-injection defense is **not** a priority (acknowledged as real, but not
  the driver).
- An audit trail is **not** required.
- The hosted-service design space is explicitly **out of scope** for this phase.
- **Lab reservation/scheduling** — stays in the existing JIRA/Confluence
  process. Runs *reference* a reservation (§10); this system never manages one.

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
- **Harm-through vs. harm-to (the indirect path):** recoverability governs harm
  *to* a resource, not harm *through* it. A snapshot-restorable VM whose purpose
  is talking to a precious device (and firewalling it off is not an option —
  device access is *why the VM exists*) is a route around the device catalog if
  it exposes arbitrary shell. **Posture rule:** permissive shell only on hosts
  with **no edge to a precious resource**. Device-adjacent hosts get allowlisted
  scripts, **cataloged command surfaces** (incl. team CLIs like `devctl.exe` —
  finite subcommands, classified like device commands), and read-only facets —
  **no raw shell**. So the dial reads: *snapshot AND no precious edges →
  permissive*.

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

*Caveat (2026-07-03):* "no route" covers the agent's **direct** routes. An
**indirect** route — arbitrary shell on a VM that itself reaches a device —
would bypass the device catalog entirely. The §3 posture rule (no raw shell on
device-adjacent hosts) is part of what keeps this invariant true, not an
optional hardening step.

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

### 4.4 One operation surface (wire-first)
Any design where an unvetted, agent-authored script executes must keep
credentials out of the script's process — so a process boundary, and an SDK
that works across it, are unavoidable no matter where the runner lives. The MCP
adapter *already* forces the entire agent-facing surface to be JSON-in/JSON-out.
Therefore: **the MCP tools and the script SDK are the same operation surface.**
The injected `resources` handle is a thin client of that wire surface; the
trusted door is a local in-process implementation of the *same interface*.
Consequences:
- Design the **wire surface first**; the Pythonic layer is a client of it.
  (Live handles become ids + polling; sessions need affinity; outputs paginate.)
- Agent-mode `run-script` costs ~nothing extra — no second protocol, no second
  policy path — which settles the "is broker-gated run-script worth the
  complication?" question: yes, and the **closed loop** (agent runs the script
  it's authoring, sees failures, fixes them) is retained. Author-without-running
  is a transcript with extra steps.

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
  set — the same shape a SCPI test instrument exposes. The device's own command
  interface is **core v1**: it appears in every test procedure and all
  development. (Debugger interfaces also exist — development-only, out of scope
  for component testing for now.)
- New kinds (test equipment, network gear, other instruments) plug in as drivers
  as we're willing to take on the complexity.

**Topology & facets (DECIDED direction, details straw-man):** the flat resource
list is a simplification; the territory is a **graph**. Resources can be
`hosted_on` / reached `via` other resources (the device via the Windows VM; an
application running on a Windows *or* Linux host). A resource is a bundle of
typed **facets** — shell, filesystem, process, command-surface, config-files,
logs — drivers provide facets, and **policy attaches per-facet**. This gives:
- the "software on a VM" composite resource for free (`kind: managed-app`,
  `hosted_on: <host>`, with process/config/logs facets bound through the host's
  driver — the host OS difference lives in the host driver, not the app);
- team CLIs like `devctl.exe` modeled as **command surfaces** (cataloged,
  classified) rather than shell invocations;
- a principled home for the §3 posture rule: a host's shell facet is bounded by
  its *edges*, not just its own recoverability.
"Shell host vs. command surface" becomes a taxonomy of **facets**, not of
resources. Straw-man encoding: `design/examples/run-config.example.yaml` (v2).

### 7.1 Prior art (steal, don't adopt)
- **labgrid** — closest known relative: coordinator (≈ broker), exporters,
  drivers, "places" (named, reservable resource bundles), environment config,
  pytest plugin. Embedded-Linux-flavored (serial consoles, bootloaders, power
  switching) and its coordinator wants to own the lab — neither fits. Steal:
  environment-config shape, driver/resource split, pytest-fixture pattern,
  "places" vocabulary. Reservation stays external for us (JIRA/Confluence).
- **Teleport / HashiCorp Boundary** — validate the "broker holds creds, proxies
  SSH/WinRM, client never has credentials or reachability" pattern as a product
  category. Useful when pitching the skeptical lead.
- **Ansible inventory** — validates the per-run config shape (hosts, groups,
  connection vars, credential indirection); align field names where free.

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
- **Catalog changes are code-reviewed (DECIDED direction, 2026-07-04):** the
  catalog lives in version control (SVN) and classification changes go through
  the existing review process (ReviewBoard) before taking effect. Painful at
  first, but it gives every `allow` a human approval trail — the structural
  answer to the skeptical lead ("every allow was reviewed; here's who and when").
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
- **Confirm mechanism v1 (DECIDED direction):** the broker returns
  `denied-pending-approval` + reason + a one-time token; the human approves
  out-of-band (`approve <token>`, e.g. from a second terminal); the agent
  retries. Keeps the broker independent of MCP prompting machinery and works
  identically for headless preauthorization. **MCP elicitation** (server asks
  the client to prompt the user mid-call) is the upgrade path if the
  two-terminal dance grates in practice.
- **Initial posture = confirm-everything** for device-touching commands. No
  catalog curation needed on day one, and the safety story is purely
  structural: *no command reached a device without a human approving that
  specific command; the agent has no credentials and no network route to do
  otherwise.* Curation maturity then earns `allow` for known-safe queries over
  time — the classifier's judgment never has to be defended up front.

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
- **Developer tools stay outside the broker (LEAN, 2026-07-04):** dev-facing
  services (Subversion, QuickBuild, ReviewBoard, databases) want the *auth*
  good, not the *safety* good (§2) — recoverable, non-precious, with their own
  APIs and often existing integrations/MCP servers. Explore what exists before
  pulling any of them through the broker; don't rebuild working integrations
  just to keep one door.
- **Layered inventory (direction, 2026-07-04):** a standing **site inventory**
  (stable, always-relevant infrastructure) that per-run configs `include` and
  extend with the day's devices/VMs/equipment (Ansible inventory layering is
  the prior art). Corollary: a developer's open-ended session isn't a "run" —
  something like `mode: workbench` (standing inventory, no evidence-bundle
  ceremony) keeps "run" meaning one thing.
- **Reservation is external (DECIDED):** lab resources are reserved through the
  existing JIRA/Confluence process — a mess, but not ours to fix now. The config
  carries a `reservation:` reference (ticket id) for **provenance only**; this
  system does no locking or coordination. Consequence: a **per-run broker**
  suffices for this phase (the multi-user-service pressure drops).
- **Artifacts / logistics are part of the run (DECIDED direction):** an
  `artifacts:` section declares the tooling a run needs — source (CI
  coordinates: job/build/version), destination (resource + path), and mode:
  - `fetch` — pull from CI and place it (documents exactly which build was
    tested);
  - `expect` — assert it's already there at that version, fail preflight if
    not (the ad-hoc dev mode).
  Both record version provenance into the evidence bundle. `expect` turns the
  manual setup checklist into a preflight that fails in second one, not hour
  two.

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
- **Procedure-as-spec:** the source spec for a script is the **existing manual
  test procedure**. The script mirrors its steps (procedure step IDs preserved)
  for traceability: procedure in → step-structured script + evidence report out.
- **Evidence bundle = the run's deliverable artifact.** Every operation's I/O
  already flows through the access layer, so per-step, timestamped capture
  (command, output, logs) is *a report to format, not a feature to build*. This
  is what testers copy-paste by hand today — likely the killer feature. The
  recorder is re-promoted accordingly: **structured per-step evidence capture
  for deterministic runs** (recording of the agent's own actions stays
  audit/provenance-only).
- **Deterministic container — lean: pytest plugin** injecting the `resources`
  handle as a fixture, parameterized by the inventory. Buys assertions,
  parameterization, step reporting (feeds the evidence bundle), CI integration.
  To validate against non-dev testers before committing.
- **Killer demo:** automate one real procedure currently being run manually,
  end-to-end. The artifact shown is the **evidence report** ("this used to be
  an afternoon of copy-paste"). The agent barely appears in the demo — it's the
  thing that *wrote* the script, developed under confirm-everything (§8.2) with
  a human approving each device command. Answers both objections at once:
  tests automated, and the "agents will damage devices" concern met with a
  structural story.
- **Final form = plain Python script + evidence report; notebook REJECTED
  (2026-07-04).** A Jupyter notebook keeps prose/code/output together *live and
  mutable* (hidden kernel state, out-of-order execution, JSON diffs hostile to
  the SVN/ReviewBoard review trail, headless runs need papermill). What we want
  is the same interleaving **immutable after the fact** — the evidence report
  *is* the notebook page, rendered from a completed run so it can't lie. (Robot
  Framework noted as the one alternative worth a short evaluation before
  committing to pytest: procedure file = executable keyword table, so
  procedure/script drift is impossible, and its `log.html` is close to the
  evidence bundle. Cost: adopting a framework.)
- **`manual:` steps are first-class (DECIDED direction, 2026-07-04).** A step a
  script can't automate (today: proprietary-GUI steps, §14 Q12) pauses the run,
  prompts the tester with the procedure text, and records their attestation +
  pasted output as evidence. Partial automation that ships beats total
  automation that doesn't; the bundle stays complete either way. Same
  human-in-the-loop muscle as the §8.2 confirm token.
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
   query-allow/mutate-confirm), given the classifier's accuracy. *(Partial
   answer: initial posture = confirm-everything for device-touching commands,
   §8.2; the question remains for the matured catalog.)*
5. **Exact packaging** of the access layer so it's trivially usable standalone on a
   separate, identically-configured Ubuntu VM where deterministic scripts run.
6. **Facet taxonomy:** the closed set of facet types (shell, filesystem,
   process, command-surface, config-files, logs, …) and how a driver declares
   which it provides. The v2 run-config example is the straw-man to react to.
7. **Wire surface definition:** the concrete JSON operation surface shared by
   MCP tools and the script SDK (§4.4) — op naming, handle/ids, pagination,
   session affinity, error encoding. This now precedes SDK ergonomics.
   *(Drafted, 2026-07-04 — spec §12. Headline choices: RPC over HTTP
   (`POST /v1/ops/<op>` + per-run bearer token); **op vocabulary keyed by
   facet, not driver** (merges this question with Q6 — new drivers add no
   ops); one call shape with `wait_ms` (no separate sync/async); four-outcome
   responses where nonzero exit is a result and policy outcomes are not
   transport errors; opaque prefixed ids with ring-buffered output and
   server-side truncation; implicit default session with opt-in naming
   (settles DESIGN.md fork #7); **approval token = idempotency key** bound to
   an args hash; optional `step_id` in every envelope so the evidence bundle
   is a formatter over the broker's call journal. Remaining: review, then
   settle the facet list (Q6) so the op set is final.)*
8. **Evidence bundle format:** report structure (HTML? per-step JSON + a
   renderer?), how procedure step IDs are declared in scripts, what counts as
   evidence (stdout, log excerpts, artifact versions, timestamps).
9. **Confirm UX validation:** does the token + out-of-band `approve` dance
   hold up during real agent sessions, or does it push us to MCP elicitation
   (or a different harness)?
10. **Rollback as an operation:** is the hypervisor a resource kind with a
    driver (`snapshot`/`restore`), so "roll back win-dut-1" is offered by the
    wrapper — or does recovery stay a human walking to the console? The
    recoverability dial assumes recovery actually happens. *(Partial answer,
    2026-07-04: VMs are on **vSphere**, which has a mature automation surface
    (`pyVmomi`, `govc`, REST) — a `hypervisor` driver with `snapshot.*` ops
    (revert = `confirm`) is a modest effort. Remaining questions are
    organizational, not technical: do lab VMs have current snapshots, are we
    permitted to take/revert them, and does reverting a device-adjacent VM
    have side effects on the device it manages?)*
11. **pytest as the deterministic container:** validate the fixture-injected
    `resources` model with non-dev testers before committing (§13). Also give
    **Robot Framework** a short evaluation first — keyword-driven procedures
    target exactly the non-dev-tester audience, and its per-step `log.html` is
    close to the evidence bundle (§13).
12. **The proprietary Windows GUI** used by many component tests ("configure
    the device via the GUI"; "check that events appear"). Candidate paths, in
    order of preference:
    1. **Look under the GUI**: sniff the GUI↔device protocol (Wireshark);
       check whether "events in the GUI" are really a log file / local DB the
       existing `logs`/`files` facets can read; ask the vendor about a CLI,
       COM automation interface, or SDK.
    2. **`manual:` steps** (§13) so procedures ship now with the GUI parts
       human-attested.
    3. **Windows UI Automation** (pywinauto / FlaUI): model the GUI as a
       **command-surface facet** on the Windows host — a small curated set of
       named actions whose implementation happens to be UIA, cataloged and
       policy-gated like any command surface. Replace manual steps one
       verified action at a time.
    4. Vision-based agent driving: **tried, not viable** as execution
       (nondeterministic, and it didn't work in practice) — at most a
       discovery aid for finding UIA element paths to freeze into code.
13. **Failure / abort semantics:** what happens when step 14 of 60 fails —
    teardown obligations, what state the device is left in, and how a run
    declares its **recovery-to-clean-state** procedure (priority) vs.
    resume-from-step (nice-to-have). Ties to Q10: for snapshot hosts recovery
    *is* `snapshot.revert`; for the device it's a curated safe-state command
    sequence — the recoverability dial should map to an actual recovery
    procedure per tier.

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
| 2026-07-03 | **One operation surface (wire-first):** MCP tools and the script SDK are the same JSON wire surface; the injected `resources` handle is a thin client of it; the trusted door is a local in-process implementation of the same interface. Settles the run-script dilemma — agent-mode run-script costs ~nothing extra, closed-loop development retained. §4.4. |
| 2026-07-03 | **Harm-through vs. harm-to:** posture rule = permissive shell only on hosts with **no edge to a precious resource**. Device-adjacent hosts (firewalling not an option — device access is why they exist): allowlisted scripts + cataloged command surfaces + read-only facets, **no raw shell**. `devctl.exe` is itself a command surface, cataloged like device commands. §3, §4.2. |
| 2026-07-03 | **Topology + facets** direction: resources form a graph (`hosted_on`/`via`); a resource is a bundle of typed facets; policy attaches per-facet. Covers the software-on-a-VM composite resource. Straw-man in v2 run-config example. §7. |
| 2026-07-03 | **Reservation stays external** (JIRA/Confluence); run-config carries a `reservation:` reference for provenance only. Per-run broker suffices for this phase. §10. |
| 2026-07-03 | **`artifacts:` in run-config:** required tooling staged from CI (`fetch`) or asserted present (`expect`) at preflight; build/version provenance flows into the evidence bundle. §10. |
| 2026-07-03 | **Evidence bundle promoted to the run's deliverable artifact**; procedure-as-spec (manual procedure in → step-structured script + evidence report out). Recorder re-promoted to structured per-step evidence capture for deterministic runs; agent-action recording stays audit-only. §13. |
| 2026-07-03 | **Confirm mechanism v1:** `denied-pending-approval` + one-time token; out-of-band `approve` CLI; agent retries. **Initial device posture = confirm-everything**; catalog curation earns `allow` over time. MCP elicitation is the upgrade path. §8.2. |
| 2026-07-03 | Deterministic container lean = **pytest plugin** (fixture-injected `resources`). Prior art logged: labgrid (closest; steal env-config/driver-split/pytest-fixture/"places"), Teleport/Boundary (validate broker pattern), Ansible inventory (validates config shape). §7.1, §13. |
| 2026-07-03 | **Killer demo:** one real manual procedure automated end-to-end; the artifact shown is the evidence report; script developed under confirm-everything. §13. |
| 2026-07-04 | Final procedure form = plain Python script + evidence report; **notebook rejected** (mutable state, unreviewable diffs, headless friction) — the prose/code/output pairing lives in the immutable evidence report. Robot Framework flagged for a short evaluation vs. pytest. §13, §14 Q11. |
| 2026-07-04 | **`manual:` steps are first-class**: run pauses, tester performs + attests, evidence recorded; ships partial automation now (esp. GUI steps). §13. |
| 2026-07-04 | **Proprietary-GUI path ordered** (new Q12): protocol/logs under the GUI → `manual:` steps → UIA as a cataloged command-surface facet → vision only as discovery (tried; not viable as execution). §14. |
| 2026-07-04 | **Catalog changes are code-reviewed** (SVN + ReviewBoard) — every `allow` gets a human approval trail. §8.1. |
| 2026-07-04 | **Dev tools (SVN, QuickBuild, ReviewBoard, DBs) stay outside the broker** (lean) — they want the auth good, not the safety good; explore existing integrations first. **Layered inventory** direction: standing site inventory + per-run extension; `mode: workbench` candidate for open-ended dev sessions. §10. |
| 2026-07-04 | **Failure/abort semantics** added as Q13 — recovery-to-clean-state prioritized over resume-from-step. **vSphere** noted on Q10: hypervisor driver technically easy; open questions are organizational. §14. |
| 2026-07-04 | **Wire surface v1 drafted** (spec §12): facet-keyed op vocabulary (drivers add no ops; MCP tool list fixed); one envelope with `wait_ms`; four-outcome responses (policy ≠ error, nonzero exit = result); approval token = idempotency key; implicit default sessions; `step_id` in the envelope → evidence bundle is a journal formatter. Facet taxonomy (Q6) must be settled first to finalize the op set. §14 Q7. |
