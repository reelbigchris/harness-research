# Design straw-man — access layer, config, and catalog

Status: **straw-man for review.** Concrete enough to react to; not committed.

> **Drift note (2026-07-03):** decisions logged in `GROUND_TRUTH.md` §15 under
> 2026-07-03 supersede parts of this straw-man; the sketches below have not yet
> been reworked to match. Specifically: **one wire-first operation surface**
> shared by the MCP tools and the script SDK (§4.4 — the Pythonic interfaces
> here become clients of it); **topology + facets** on `ResourceConfig`
> (`hosted_on`, per-facet policy — see the v2 run-config example); **no raw
> shell on device-adjacent hosts** (`WindowsDriver` loses arbitrary-shell ops
> when the host has a precious edge; `devctl` becomes a cataloged
> `CommandSurfaceDriver`); and `reservation:` / `artifacts:` sections in the
> run config.
>
> **2026-07-04:** the wire surface is now drafted in `spec.html` §12 with a
> **facet-keyed** op vocabulary (`shell.run`, `command_surface.run`, …). That
> supersedes the per-driver MCP tool table in §4 below (`win_run_script`,
> `centos_run`, …) and the driver-method shapes in §2 — drivers become facet
> *providers* behind fixed wire ops, and the ergonomics fork in §5 item 7 is
> settled (implicit default session, opt-in naming).
Governed by [`../GROUND_TRUTH.md`](../GROUND_TRUTH.md). Companion files:
- [`examples/run-config.example.yaml`](examples/run-config.example.yaml)
- [`catalogs/acme-model-x.catalog.example.yaml`](catalogs/acme-model-x.catalog.example.yaml)

The point of this doc is the **interfaces**, not the implementations. React to
the shapes; the bodies are stubs.

---

## 1. Package tree

```
resource_access/            # access layer — pip-installable, policy-FREE library
  __init__.py
  config.py                 # RunConfig / ResourceConfig models + loader
  credentials.py            # keyring-backed credential provider (keyctl)
  sessions.py               # SessionManager: named/pooled, concurrent, lifecycle
  ops.py                    # OpHandle / result types + long-running op protocol
  catalog.py                # Command / Catalog: read command data + classification
  drivers/
    __init__.py
    registry.py             # OPEN driver registry: kind -> ResourceDriver
    base.py                 # ResourceDriver ABC
    windows.py              # shell host, WinRM: run_script / list_dir / kill / run_exe
    centos.py               # shell host, ssh:   run / iperf_server / iperf_client
    device.py               # command surface:   list/search/describe/run_command
    instrument.py           # command surface, SCPI/VISA test equipment (same shape)
    # …new kinds register here without touching the core.

broker/                     # broker — the enforcement point, runs OUTSIDE sandbox
  app.py                    # HTTP+JSON service
  policy.py                 # PolicyEngine: classification -> allow/confirm/deny
  runtime.py                # holds creds, sessions, catalogs for a live run

mcp_adapter/                # MCP adapter — thin; exposes broker as MCP tools
  server.py

# scripts (deterministic) are just user code that either
# `import resource_access` (trusted, bypasses policy) or calls the broker API.
```

**Trust boundary in one sentence:** `resource_access` (the access layer) can do
anything; the **broker** is the only thing the agent can reach, and it applies
policy. Vetted scripts import the access layer directly and are trusted to skip
policy — by design (the agent's own `run-script` is a broker client, not this
door — see spec §8).

---

## 2. Access-layer interfaces (the reviewable part)

### config.py
```python
Recoverability = Literal["snapshot", "rebuild", "precious"]

@dataclass
class ResourceConfig:               # was HostConfig — a resource, not just a host
    name: str
    kind: str                      # resolved against the DRIVER REGISTRY, not a
                                   # closed enum: "windows"/"centos"/"device"
                                   # today; "instrument"/"netgear"/... as drivers
                                   # are registered.
    address: str
    transport: str
    credential_ref: str            # key into the keyring, never the secret
    recoverability: Recoverability = "precious"   # PRIMARY capability dial (§3):
                                   # snapshot -> permissive; precious -> curated,
                                   # default-deny on unknown. Safe default = precious.
    port: int | None = None
    max_sessions: int = 4
    options: dict = field(default_factory=dict)
    catalog: DeviceCatalogRef | None = None   # command-surface resources only

@dataclass
class RunConfig:
    run_id: str
    mode: Literal["interactive", "unattended"]
    resources: list[ResourceConfig]
    catalog_sources: list[CatalogSource]
    defaults: RunDefaults

def load_run_config(path: str | Path) -> RunConfig: ...
```

### credentials.py
```python
@dataclass
class Credential:
    username: str
    secret: str                    # password / key material; lives ONLY in-process
    extra: dict = field(default_factory=dict)

class CredentialProvider(Protocol):
    def get(self, ref: str) -> Credential: ...

class KeyringCredentialProvider:   # keyctl / kernel keyring backed
    def get(self, ref: str) -> Credential: ...
    def put(self, ref: str, cred: Credential) -> None: ...

def prompt_and_store(refs: list[str], provider: KeyringCredentialProvider) -> None:
    """Wrapper calls this at startup for refs not already present."""
```
Credentials are loaded into the **broker process only**. They are never placed in
the agent's environment.

### sessions.py
```python
@dataclass
class Session:
    id: str
    host: str
    name: str                      # user label; enables MULTIPLE per host
    def close(self) -> None: ...

class SessionManager:
    def open(self, host: str, *, name: str | None = None) -> Session: ...
    def get(self, host: str, name: str) -> Session: ...
    def list(self, host: str | None = None) -> list[Session]: ...
    def close(self, session_id: str) -> None: ...
    def close_all(self) -> None: ...
```
Named sessions are the mechanism for "several ssh sessions to one VM" and
"iperf client + server against the same host."

### ops.py — lifecycle for long-running / killable operations
```python
@dataclass
class OpHandle:
    id: str
    host: str
    kind: str                      # e.g. "iperf-server", "win-script"
    session_id: str

@dataclass
class OpResult:
    exit_code: int
    stdout: str
    stderr: str

class LongRunningOp(Protocol):     # what a handle resolves to
    handle: OpHandle
    def status(self) -> Literal["running", "exited", "killed"]: ...
    def output(self, *, tail: int | None = None) -> str: ...
    def wait(self, timeout: float | None = None) -> OpResult: ...
    def kill(self) -> None: ...
```
Call/return ops return `OpResult`; long-running ops return `OpHandle` and are
driven via `status/output/wait/kill`.

### drivers — raw capability per resource kind
Drivers live in an **open registry** keyed by `kind`; adding a resource kind =
registering a driver, no core changes.
```python
def register_driver(kind: str, driver: type[ResourceDriver]) -> None: ...
def get_driver(kind: str) -> ResourceDriver: ...

class ResourceDriver(ABC):
    @abstractmethod
    def open_session(self, cfg: ResourceConfig, cred: Credential,
                     *, name: str | None = None) -> Session: ...

# ── shell hosts: powerful, general, resist curation (the HARD case) ──────────
class WindowsDriver(ResourceDriver):   # WinRM
    def run_script(self, s: Session, script: str, args: list[str]) -> OpHandle: ...
    def list_dir(self, s: Session, path: str) -> list[DirEntry]: ...
    def kill(self, s: Session, pid: int) -> None: ...
    def run_exe(self, s: Session, name: str, args: list[str]) -> OpHandle: ...

class CentosDriver(ResourceDriver):    # ssh
    def run(self, s: Session, argv: list[str]) -> OpHandle: ...
    def iperf_server(self, s: Session, **opts) -> OpHandle: ...
    def iperf_client(self, s: Session, target: str, **opts) -> OpHandle: ...

# ── command surfaces: finite, non-composable, catalog-classifiable ──────────
# The GENERAL, well-behaved shape. DeviceDriver and an InstrumentDriver
# (SCPI/VISA test equipment) share it — same list/search/describe/run contract.
class CommandSurfaceDriver(ResourceDriver):
    def list_commands(self, s: Session, *, filter: str | None = None,
                      page: Page = ...) -> Page[Command]: ...
    def search_commands(self, s: Session, query: str, *, page: Page = ...) -> Page[Command]: ...
    def describe_command(self, s: Session, name: str) -> CommandSpec: ...
    def run_command(self, s: Session, name: str, args: dict) -> OpHandle: ...

class DeviceDriver(CommandSurfaceDriver): ...      # hardware device command IF
class InstrumentDriver(CommandSurfaceDriver): ...  # SCPI/VISA test equipment
```
Note `run_command` will run **anything** — enforcement is the broker's job, not
the driver's.

### catalog.py — command data + classification (NOT enforcement)
```python
Classification = Literal["allow", "confirm", "deny", "unknown"]

@dataclass
class Command:
    name: str
    summary: str
    classification: Classification
    provenance: Literal["human", "classifier"]
    attributes: dict               # category, mutates, disruptive, ...
    confidence: float | None = None
    args: list[ArgSpec] = field(default_factory=list)

class Catalog:
    def get(self, profile: str, name: str) -> Command | None: ...
    def list(self, profile: str, *, filter: str | None = None) -> Iterable[Command]: ...
    def search(self, profile: str, query: str) -> Iterable[Command]: ...

def load_catalog(source: CatalogSource) -> Catalog: ...
```

---

## 3. Broker — where policy lives

```python
@dataclass
class PolicyDecision:
    verdict: Literal["allow", "confirm", "deny"]
    reason: str

class PolicyEngine:
    def evaluate(self, cmd: Command, resource: ResourceConfig,
                 run: RunConfig) -> PolicyDecision: ...
```

**Decision precedence (straw-man):**
1. Run-config `deny_extra` → **deny** (highest).
2. Run-config `preauthorize` → a catalog `confirm` becomes **allow**.
3. Catalog per-command `classification` (`allow` / `confirm` / `deny`).
4. Classifier confidence `< min_classifier_confidence` → treat as `unknown`.
5. `unknown` → posture set by **`resource.recoverability`** (the primary dial),
   then narrowed by `defaults.unknown`: `precious` → **deny**; `rebuild` →
   **confirm**; `snapshot` → may **allow** (cheap to roll back).
6. Then **mode** reinterprets `confirm`:
   - `interactive` → prompt the human;
   - `unattended` → **deny** (only step 2 preauthorization escapes this).

The broker exposes HTTP+JSON endpoints; the MCP adapter is a thin client of them.
Only device *execution* (`run_command`) is gated. `list/search/describe` are
read-only and always allowed — this is what makes device **discovery/analysis**
inherently safe.

---

## 4. MCP adapter — the agent's entire tool surface

Small and fixed, regardless of how many devices/commands exist:

| Tool                     | Backed by                                   |
|--------------------------|---------------------------------------------|
| `win_run_script`         | WindowsDriver.run_script (allowlist-checked)|
| `win_list_dir`           | WindowsDriver.list_dir                       |
| `win_kill`               | WindowsDriver.kill                           |
| `win_run_exe`            | WindowsDriver.run_exe (devctl)               |
| `centos_run` / `iperf_*` | CentosDriver                                 |
| `device_list_commands`   | DeviceDriver.list_commands                   |
| `device_search_commands` | DeviceDriver.search_commands                 |
| `device_describe_command`| DeviceDriver.describe_command                |
| `device_run_command`     | DeviceDriver.run_command **via PolicyEngine**|
| `op_status/op_output/op_kill` | ops lifecycle                           |
| `session_open/list/close`| SessionManager                               |

The device command space (thousands, per-device) never enters context as tools —
only as *data* returned by list/search/describe.

---

## 5. Decisions embedded here — please confirm or reject

These are the choices I made to produce something concrete. Each is a real fork:

1. **`unknown` defaults to `confirm`**, not `deny`. Practical given thousands of
   commands + a decent-but-imperfect classifier, but it's not a hard wall. A
   skeptic might want `deny`. (Open Q #4 in ground truth.)
2. **Classifier verdicts below a confidence threshold degrade to `unknown`**
   rather than being trusted. Needs your classifier's calibration to set the number.
3. **Catalog keyed by device *profile* + version**, not per physical device —
   assumes devices of the same model/firmware share a command set. True?
4. **Windows script allowlist lives in the run-config** (`options.allowed_scripts`),
   not in a separate catalog. Fine for a handful of scripts; revisit if it grows.
5. **Only `device_run_command` is policy-gated.** Windows/CentOS ops are gated by
   being a fixed, hand-written allowlist of methods (no catalog). Acceptable, or
   do you want the same catalog/policy machinery for host ops too?
6. **`confirm` in interactive mode = prompt the human** — routed through the agent
   UI. Confirm that "ask the human" is an acceptable interaction (vs. hard block).
7. **Sessions are explicit** (agent opens/names them). Alternative: implicit
   auto-session per host with opt-in naming only when >1 is needed. Which ergonomics?

---

## 6. Suggested build order

1. `resource_access` access layer: config → credentials → sessions → drivers
   (windows first, it unblocks your current specific problem) → ops → catalog.
2. Thin broker with PolicyEngine + HTTP+JSON, in-process (no sandbox yet).
3. MCP adapter; run Claude Code against it with Bash denied + egress unrestricted
   (functional first cut).
4. Add the sandbox: netns for the agent, egress to broker + ghostunnel only.
5. Harden: agent-specific limited Windows account; catalog curation workflow.

Steps 1–3 already solve your **specific** problem (Windows + CentOS + one device)
before any sandboxing exists. Sandboxing (4–5) is additive, not a prerequisite.
