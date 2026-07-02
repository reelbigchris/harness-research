# Design straw-man — Layer 0, config, and catalog

Status: **straw-man for review.** Concrete enough to react to; not committed.
Governed by [`../GROUND_TRUTH.md`](../GROUND_TRUTH.md). Companion files:
- [`examples/run-config.example.yaml`](examples/run-config.example.yaml)
- [`catalogs/acme-model-x.catalog.example.yaml`](catalogs/acme-model-x.catalog.example.yaml)

The point of this doc is the **interfaces**, not the implementations. React to
the shapes; the bodies are stubs.

---

## 1. Package tree

```
resource_access/            # Layer 0 — pip-installable, policy-FREE library
  __init__.py
  config.py                 # RunConfig / HostConfig models + loader
  credentials.py            # keyring-backed credential provider (keyctl)
  sessions.py               # SessionManager: named/pooled, concurrent, lifecycle
  ops.py                    # OpHandle / result types + long-running op protocol
  catalog.py                # Command / Catalog: read command data + classification
  drivers/
    __init__.py
    base.py                 # HostDriver ABC
    windows.py              # WinRM: run_script / list_dir / kill / run_exe
    centos.py               # ssh: run / iperf_server / iperf_client
    device.py               # list/search/describe/run_command

broker/                     # Layer 1 — the enforcement point, runs OUTSIDE sandbox
  app.py                    # HTTP+JSON service
  policy.py                 # PolicyEngine: classification -> allow/confirm/deny
  runtime.py                # holds creds, sessions, catalogs for a live run

mcp_adapter/                # Layer 2a — thin; exposes broker as MCP tools
  server.py

# Layer 2b (deterministic scripts) is just user code that either
# `import resource_access` (trusted, bypasses policy) or calls the broker API.
```

**Trust boundary in one sentence:** `resource_access` (Layer 0) can do anything;
the **broker** is the only thing the agent can reach, and it applies policy.
Vetted scripts import Layer 0 directly and are trusted to skip policy — by design.

---

## 2. Layer 0 interfaces (the reviewable part)

### config.py
```python
@dataclass
class HostConfig:
    name: str
    kind: Literal["windows", "centos", "device"]
    address: str
    transport: str
    credential_ref: str            # key into the keyring, never the secret
    port: int | None = None
    max_sessions: int = 4
    options: dict = field(default_factory=dict)
    catalog: DeviceCatalogRef | None = None   # device hosts only

@dataclass
class RunConfig:
    run_id: str
    mode: Literal["interactive", "unattended"]
    hosts: list[HostConfig]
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
```python
class HostDriver(ABC):
    @abstractmethod
    def open_session(self, cfg: HostConfig, cred: Credential,
                     *, name: str | None = None) -> Session: ...

class WindowsDriver(HostDriver):   # WinRM
    def run_script(self, s: Session, script: str, args: list[str]) -> OpHandle: ...
    def list_dir(self, s: Session, path: str) -> list[DirEntry]: ...
    def kill(self, s: Session, pid: int) -> None: ...
    def run_exe(self, s: Session, name: str, args: list[str]) -> OpHandle: ...

class CentosDriver(HostDriver):    # ssh
    def run(self, s: Session, argv: list[str]) -> OpHandle: ...
    def iperf_server(self, s: Session, **opts) -> OpHandle: ...
    def iperf_client(self, s: Session, target: str, **opts) -> OpHandle: ...

class DeviceDriver(HostDriver):    # the finite, non-composable command interface
    def list_commands(self, s: Session, *, filter: str | None = None,
                      page: Page = ...) -> Page[Command]: ...
    def search_commands(self, s: Session, query: str, *, page: Page = ...) -> Page[Command]: ...
    def describe_command(self, s: Session, name: str) -> CommandSpec: ...
    def run_command(self, s: Session, name: str, args: dict) -> OpHandle: ...
```
Note `DeviceDriver.run_command` will run **anything** — enforcement is the
broker's job, not the driver's.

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

## 3. Broker (Layer 1) — where policy lives

```python
@dataclass
class PolicyDecision:
    verdict: Literal["allow", "confirm", "deny"]
    reason: str

class PolicyEngine:
    def evaluate(self, cmd: Command, host: HostConfig,
                 run: RunConfig) -> PolicyDecision: ...
```

**Decision precedence (straw-man):**
1. Run-config `deny_extra` → **deny** (highest).
2. Run-config `preauthorize` → a catalog `confirm` becomes **allow**.
3. Catalog per-command `classification` (`allow` / `confirm` / `deny`).
4. Classifier confidence `< min_classifier_confidence` → treat as `unknown`.
5. `unknown` → `defaults.unknown` from the catalog.
6. Then **mode** reinterprets `confirm`:
   - `interactive` → prompt the human;
   - `unattended` → **deny** (only step 2 preauthorization escapes this).

The broker exposes HTTP+JSON endpoints; the MCP adapter is a thin client of them.
Only device *execution* (`run_command`) is gated. `list/search/describe` are
read-only and always allowed — this is what makes device **discovery/analysis**
inherently safe.

---

## 4. MCP adapter (Layer 2a) — the agent's entire tool surface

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

1. `resource_access` Layer 0: config → credentials → sessions → drivers
   (windows first, it unblocks your current specific problem) → ops → catalog.
2. Thin broker with PolicyEngine + HTTP+JSON, in-process (no sandbox yet).
3. MCP adapter; run Claude Code against it with Bash denied + egress unrestricted
   (functional first cut).
4. Add the sandbox: netns for the agent, egress to broker + ghostunnel only.
5. Harden: agent-specific limited Windows account; catalog curation workflow.

Steps 1–3 already solve your **specific** problem (Windows + CentOS + one device)
before any sandboxing exists. Sandboxing (4–5) is additive, not a prerequisite.
