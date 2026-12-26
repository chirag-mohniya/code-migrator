# Low-level design (LLD)

How each part works inside, in enough detail to write the code. The overview is in [HLD.md](HLD.md).

## 1. Code structure

```
code-migrator/
  apps/web/          Next.js frontend
  apps/api/          FastAPI backend
  apps/worker/       workflow
  apps/sandbox/      sandbox runner and package proxy
  core/              shared logic, no language names allowed
  packs/             python-fastapi, java-spring, generic, ...
  providers/         anthropic, openai, openai-compatible, github, gitlab
  evals/             test repos, labels, results
  docs/              plan, design, decisions, runbook
  compose.yaml
```

**Dependency rule:** arrows show who may import whom. `core` imports nothing from the outer parts, so
languages and AI providers can be added without touching it. A test enforces this.

```mermaid
flowchart TB
  API[apps/api] --> CORE[core]
  WRK[apps/worker] --> CORE
  WRK --> PACKS[packs]
  WRK --> PROV[providers]
  API --> PROV
  PACKS -->|implement contracts from| CORE
  PROV -->|implement contracts from| CORE
```

## 2. Backend API layers

```mermaid
flowchart LR
  R[Routers<br/>HTTP and validation] --> S[Services<br/>business rules]
  S --> D[Repositories<br/>SQL]
  D --> P[(PostgreSQL)]
  S --> V[Vault<br/>encryption]
```

| Layer | Classes | Rule |
|---|---|---|
| Routers | `auth`, `connections`, `migrations`, `results`, `dashboard` | No SQL and no business rules |
| Services | `AuthService`, `ConnectionService`, `MigrationService`, `ApprovalService`, `DashboardService` | One database transaction per action |
| Repositories | `ConnectionRepo`, `MigrationRepo`, `JobRepo`, `ResultRepo`, `AuditRepo` (read only) | The only place with SQL |

Each request opens a transaction and sets `app.user_id` for that transaction only. PostgreSQL then
limits every query to that user.

## 3. Main classes

```mermaid
classDiagram
  class MigrationService {
    +start(user, request, key) Migration
    +cancel(user, id)
  }
  class ApprovalService {
    +decide(user, id, gate, decision, hash)
  }
  class Vault {
    +encrypt(user, connection, secret) Sealed
    +decrypt(user, connection, sealed) str
  }
  class JobRunner {
    +claim() Job
    +heartbeat(job) bool
    +run(job)
  }
  class MigrationGraph {
    +start(id)
    +resume(id, decision)
  }
  class Retriever {
    +context_for(module, budget) Context
  }
  class Translator {
    +translate(module, context) Files
    +repair(module, errors) Files
  }
  class Comparator {
    +record(checks, app)
    +compare(checks, app) Results
  }
  class SandboxClient {
    +build(spec, files) BuildResult
    +start(spec, files) RunningApp
    +destroy(id)
  }
  class SourcePack {
    <<interface>>
  }
  class TargetPack {
    <<interface>>
  }
  class ModelProvider {
    <<interface>>
  }
  class GitProvider {
    <<interface>>
  }
  MigrationService ..> JobRunner : queues a job
  ApprovalService ..> JobRunner : queues a job
  JobRunner --> MigrationGraph
  MigrationGraph --> Retriever
  MigrationGraph --> Translator
  MigrationGraph --> Comparator
  MigrationGraph --> SourcePack
  MigrationGraph --> TargetPack
  MigrationGraph --> GitProvider
  MigrationGraph --> SandboxClient
  Translator --> ModelProvider
  Comparator --> SandboxClient
  GitProvider ..> Vault : key when needed
  ModelProvider ..> Vault : key when needed
```

## 4. Language packs

The core never mentions a language. It asks a pack. This is the whole contract:

```python
class SourcePack(Protocol):
    id: str                                         # "python-fastapi"
    def detect(self, repo: RepoView) -> float: ...  # confidence, 0 to 1
    def map_code(self, repo: RepoView) -> CodeMap: ...
    def run_spec(self, repo: RepoView) -> RunSpec: ...        # how to start the original
    def discover_checks(self, app: RunningApp) -> list[Check]: ...

class TargetPack(Protocol):
    id: str                                         # "java-spring"
    formats: set[Literal["web", "api", "mobile"]]
    def template(self, plan: Plan) -> list[File]: ...
    def build_spec(self, plan: Plan) -> BuildSpec: ...        # image and commands
    def run_spec(self, plan: Plan) -> RunSpec: ...
    def parse_errors(self, log: str) -> list[BuildError]: ...
    docs: list[DocSource]                           # framework docs for RAG
    guidance: str                                   # target conventions for the AI
```

**When no pack exists,** a generic pack is used and the result is labelled experimental:

- Tree-sitter maps the code if it has a grammar; otherwise files are split by size.
- The AI proposes an image from an approved list and the build commands. They run inside the same
  sandbox. It cannot supply its own Dockerfile, because that would bypass the sandbox limits.
- If the original can't be started, checks are marked "not tested".

An automated test fails if a language name appears in the core. A combination becomes verified
only by a stored result: at least 4 of 5 test repos build and at least 90% of checks match.

## 5. AI calls

```python
class ModelProvider(Protocol):
    async def generate(self, req: ModelRequest) -> ModelResult: ...   # text or schema-checked JSON
    def price(self, model: str) -> Price: ...
    async def verify_key(self) -> KeyStatus: ...

# Adapters: anthropic, openai, and openai_compatible (custom address), which covers most others.

class CodingAgent(Protocol):        # later: Codex, Cursor
    async def run(self, workspace: Workspace, task: Task) -> Patch: ...
```

- **Users bring any AI they want.** Claude and OpenAI are built in. "Another AI" takes an address,
  key, model name and token price, and works with any service that offers an OpenAI-compatible API,
  including models running on the user's own computer.
- There is no shared key. Each user's migrations run on, and are billed to, that user's own key.
- When a connection is saved, a small test request checks the key, long answers and schema-checked
  output. If a model lacks something we need, the user is told before starting.
- Results depend on the model, so the verified label names the model it was tested with.
- Suggested Claude model: Opus 5.6. Sonnet 5.6 is available at half the token price.
- Opus 5.6 requires Anthropic to keep data for 30 days. Before starting, the user sees which company
  or address receives their code.
- Stable content goes first in each prompt so it can be cached.
- A cut-off, refused or badly formed answer counts as a failed attempt, never as code.
- Before each call we reserve its maximum cost; if that would pass the limit, the job pauses first.

| Prompt | Input | Output |
|---|---|---|
| Plan | Code map, dependencies, target guidance | Module order, library choices, risks |
| Extra checks | API description, routes | Requests to try |
| Translate module | Source, retrieved context, plan | Complete target files |
| Repair build | Exact errors, affected files | Changed files |
| Repair behaviour | Request, expected and actual response | Changed files |

Files may only be written to paths listed in the approved plan. Repo text is passed as marked data,
and the AI has no tool that can push, read keys or reach the network.

## 6. Flow: start and approve

> **Changed on 2026-12-24:** there is no plan approval, because making the plan already costs AI credit. The user's click
> on Migrate is the one decision (gate `start`). A push approval is also not built yet. Before it starts, every
> connection is checked (see section 17). The diagram below shows the earlier design.

```mermaid
sequenceDiagram
  actor U as User
  participant A as API
  participant D as PostgreSQL
  participant W as Worker
  U->>A: POST /migrations with a one-time key
  A->>D: save migration and job together
  A-->>U: 201, migration id
  U->>A: open the live event stream
  W->>D: claim_job()
  D-->>W: job, 2-minute lease
  W->>W: clone, scan, map, record checks, plan
  W->>D: save plan, pending approval, new state, job done
  A-->>U: event: plan ready
  U->>A: POST approval with the plan's hash
  A->>D: lock migration, check state and hash
  alt the plan changed or was already decided
    A-->>U: 409, reload the plan
  else approved
    A->>D: record decision, new state and resume job together
    A-->>U: 200
  else rejected
    A->>D: record decision, state = rejected, no job
    A-->>U: 200
  end
  Note over D: triggers add the audit entries in the same transaction
```

## 7. Flow: translate one module

```mermaid
sequenceDiagram
  participant G as Workflow
  participant R as Retriever
  participant D as PostgreSQL
  participant M as AI provider
  participant S as Sandbox
  G->>R: context for this module
  R-->>G: source, dependencies, docs
  loop first try, then up to 4 repairs
    G->>D: reserve_ai_call(maximum cost)
    alt past the limit
      D-->>G: refused
      G->>D: state = paused_spend_limit
    else reserved
      G->>M: translate or repair
      M-->>G: files
      G->>D: save actual cost
      G->>G: check paths against the plan, scan for secrets
      G->>S: build
      S-->>G: success or exact errors
    end
  end
  G->>D: module built, or needs attention
```

## 8. Flow: push

```mermaid
sequenceDiagram
  participant W as Worker
  participant D as PostgreSQL
  participant T as Git service
  W->>D: read files, check the approved hash again
  W->>W: scan for secrets
  W->>T: is the target empty, or does it hold our commit?
  alt it already holds our commit
    W->>D: completed
  else empty
    W->>T: push one commit
    W->>D: save commit, completed as full or partial
  else has other content
    W->>D: failed, nothing overwritten
  end
```

We never force-push.

## 9. Worker and queue

- `claim_job()` gives a job to one worker with a 2-minute lease. The worker renews it every 30 seconds.
- Each claim has an attempt number. Renewing and saving require the same number, so a worker that was
  frozen and replaced can't overwrite the new worker's results.
- After 3 attempts the job stops and the migration is marked failed.
- Waiting for approval holds no worker. The job ends, and approval creates a new one.
- Cancelling sets the state; the worker checks it between steps and removes its containers.

## 10. Comparing behaviour

1. Create checks from the API description and add edge cases: bad input, missing records, no permission.
2. Run them twice on the **original**. Drop checks whose answers vary by themselves.
3. Freeze the checks before translation starts.
4. Run them on the new app with the same starting data.
5. Compare status, body and later reads. Generated IDs and times are matched by type and position.

**20% of checks are held back** from the repair step. Otherwise the AI could fix only what it is shown.
The report lists those results separately.

If the original already has a bug, the new app is expected to match it. The report points out
suspicious behaviour but does not silently change it.

**Mobile:** check types, build, run screen tests against recorded API responses, then test the main
screens in a simulator against the original backend. The user's backend must allow the mobile app's
sign-in method; the plan reports this if it doesn't.

## 11. Sandbox

The worker can only ask for these actions:

| Command | Input | Result |
|---|---|---|
| `create` | Approved image, limits | Sandbox id |
| `put_files` | Archive; absolute paths, `..` and links are refused | Done |
| `install` | Command | Exit code, log. Package proxy reachable |
| `run` | Command | Exit code, log. No network |
| `start_app` | Command, port, health path | Ready or timed out |
| `request` | Method, path, headers, body | Response |
| `destroy` | Sandbox id | Done |

Anything still running after its time limit is removed automatically.

| Limit | Value |
|---|---|
| User | Not root, no added privileges, read-only system |
| Resources | 2 CPUs, 2 GB memory, 256 processes, 10 minutes per command |
| Network while installing | Package proxy only |
| Network while running | Private network with its own database, no internet |
| Files | One temporary workspace, deleted afterwards |
| Credentials | None |

**What remains:** installing packages can run code, and approved registries are reachable at that
moment. That code could send out the repo's own contents, but there are no keys to steal. On the cloud
server we add stronger isolation (gVisor) and a separate machine for the sandbox.

**Memory on this 8 GB Mac:** Docker gets 4 GB. The database, runner and proxy use about 0.85 GB,
leaving room for one 2 GB build, or both apps with small databases. The API, worker and frontend
run directly on the Mac.

## 12. API

| Method and path | Purpose |
|---|---|
| `POST /auth/register`, `/auth/login`, `/auth/logout` | Accounts |
| `GET, DELETE /me`, `POST /me/password` | Profile, delete account, change password |
| `GET, POST /connections` and `DELETE /connections/{id}` | Keys; the secret is write-only |
| `GET /connections/{id}/repos` | Repos and branches to choose from |
| `GET /routes?source=&format=` | Available targets with labels and results |
| `POST /migrations/detect` | Detect the source language |
| `GET, POST /migrations`, `GET /migrations/{id}` | List, start, view |
| `GET /migrations/{id}/events` | Live progress; reconnects where it left off |
| `GET /migrations/{id}/plan` | Plan and cost estimate |
| `POST /migrations/{id}/approvals` | Approve, request changes or reject, with the content hash |
| `GET /migrations/{id}/files`, `/checks`, `/report` | Results |
| `POST /migrations/{id}/cancel` | Stop; an open approval becomes `cancelled` |
| `GET /dashboard?from=&to=` | Totals by status, decisions, waiting time and cost, plus the migrations behind them |
| `GET /activity?from=&to=&action=&migration_id=` | The user's audit entries, newest first, in pages |

Sessions use a secure, HTTP-only cookie with CSRF protection. Starting a migration takes an
idempotency key, so a double click can't start two. Sign-in attempts are rate limited.

**Example: approve a plan**

```http
POST /migrations/8f0e.../approvals
{ "gate": "plan", "status": "approved", "comment": "", "subject_hash": "b1946ac9..." }
```

**Every error has the same shape**

```json
{ "code": "PLAN_CHANGED", "message": "The plan changed. Review the new version.", "request_id": "..." }
```

| Status | When |
|---|---|
| 401 | Not signed in |
| 404 | Not found, or belongs to someone else. We don't reveal which |
| 409 | Already decided, plan changed, or wrong state for this action |
| 422 | Invalid input |
| 429 | Too many sign-in attempts |
| 502 | Git or AI service failed while listing repos or checking a key |

## 13. Accounts, keys and encryption

```mermaid
flowchart LR
  K[AI key or<br/>Git token] --> E1[Encrypt with a<br/>new data key]
  DK[New data key] --> E1
  DK --> E2[Encrypt with<br/>master key]
  MK[Master key,<br/>outside the database] --> E2
  E1 --> DB[(connections)]
  E2 --> DB
```

**Accounts**

- A new user registers with an email and password and starts with an empty workspace.
- Connections, migrations, results and costs belong to that user only. Whoever runs the server
  has no screen for viewing them.
- Passwords are stored as Argon2id hashes and can't be read back.
- Deleting an account deletes all of its data and keys. Audit entries stay without the user's identity.
- Password reset goes by email if the server has email set up; otherwise the person running it uses
  a command. That person can also turn off new registrations.

**Keys**

- Each secret has its own AES-256-GCM key, which is encrypted by a master key.
- The master key is stored outside the database: a local file now, a cloud key service later.
- The encrypted value is bound to its user and connection, so it can't be copied to another row.
- Only the worker decrypts, just before use. The API encrypts, and decrypts only to verify a key
  or list repos.
- GitHub needs a fine-grained token: contents read on the source, contents write on the new repo.
- Logs pass through a filter that removes anything shaped like a key.
- Custom AI addresses are checked: on a shared server, private network addresses are blocked so they
  can't be used to reach internal systems. Someone running it on their own computer can allow
  specific local addresses, for example for a local model.

**Honest limit:** encryption protects keys if the database is stolen. Someone who controls the whole
server also controls the master key, so users should only enter keys on a server they trust. Being
open source, anyone can run their own.

## 14. Settings

| Setting | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | none, required | One for the API, another for the worker |
| `MASTER_KEY_FILE` | created at first start | Protects stored keys |
| `ALLOW_SIGNUPS` | true | Turn registration off |
| `ALLOWED_LOCAL_AI_HOSTS` | empty | Local AI addresses to allow |
| `MAX_REPO_LINES` | 5000 | Largest repo accepted |
| `BUILD_REPAIR_LIMIT`, `COMPARE_REPAIR_LIMIT` | 4, 3 | When to stop repairing |

## 15. Logs and measurements

Logs are structured and carry the request and migration ids, never code or keys. We record time per
step, AI tokens and cost, build success, repair count and check results.

## 16. Test plan

| Level | Covers |
|---|---|
| Unit | Ranking, hashing, encryption, response comparison, path checks |
| Database | `schema_test.sh` |
| Contract | The same tests run against every pack and AI provider |
| Integration | API, worker, PostgreSQL and sandbox, with a recorded AI |
| Security | Hostile repo text, escaping paths, blocked network, cross-user access |
| Browser | Register, connect, migrate, approve, reject, push, dashboard and activity |
| Quality | Real migrations of the test repos |

## 17. Development step 1

A command-line migration of one small FastAPI app to Spring Boot. It includes the two packs, the
sandbox, the translate and repair loop, behaviour comparison and measured cost. It leaves out the
website, accounts and vector search. It is done when one command produces a Java app that builds and
a report comparing both apps.

**What step 1 built differently from this design (measured, 2026-12-24)**

| Design | Built | Why |
|---|---|---|
| Plan approval, then push approval | One decision: start, with the estimated cost shown. Plan kept in the report | The plan costs money to make |
| Checks only when a key is saved | Docker, AI key and AI credit are checked before every run; all problems shown together, run does not start | A bad key or no credit found late wastes money |
| Downloads allowed while building | Downloads happen before AI code exists | AI-written code never runs with a network |
| Sandbox runner is a separate service | Called directly by the command | No web server yet; step 3 |
| LangGraph workflow | Plain Python | Pausing and resuming needs the database; step 3 |
| Tree-sitter code map | Python's own parser | One source language so far; step 2 |
| Asynchronous AI calls | One at a time | One migration at a time |
| Failed calls end the job | A dropped connection is retried twice; a plan module may create at most 12 files | Found in real runs: a 20-file module was cut off, and one run died on a dropped connection |
| Cost known at the end | Each AI call's cost is logged at once | A stopped run must still show what it spent |

