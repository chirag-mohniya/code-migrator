# High-level design (HLD)

What the parts of Code Migrator are, how they talk to each other, and why. For classes, flows and
API details see [LLD.md](LLD.md). For tables see [DATABASE.md](DATABASE.md).

## 1. System context

```mermaid
flowchart LR
  U([User]) -->|browser| CM[Code Migrator]
  CM -->|read source, push new repo| GIT[GitHub or GitLab]
  CM -->|the user's own key| AI[Any AI provider]
  CM -->|download packages| REG[Package registries<br/>PyPI, Maven, npm]
```

## 2. System architecture

```mermaid
flowchart TB
  subgraph T1[Tier 1: frontend]
    WEB[Next.js web app]
  end
  subgraph T2[Tier 2: backend]
    API[Backend API<br/>FastAPI]
    WRK[Worker<br/>LangGraph workflow]
  end
  subgraph T3[Tier 3: data]
    PG[(PostgreSQL + pgvector<br/>data, vectors, job queue)]
  end
  EXT[Git and AI providers]
  subgraph ISO[Sandbox area, no credentials]
    SBX[Sandbox runner]
    BOX[Temporary containers<br/>original app and migrated app]
    PXY[Package proxy]
    SBX --> BOX
    BOX -.->|while installing only| PXY
  end
  WEB -->|HTTPS and live events| API
  API -->|as cm_api| PG
  WRK -->|as cm_worker| PG
  API -->|list repos, check keys| EXT
  WRK -->|clone, translate, push| EXT
  WRK -->|fixed set of commands| SBX
```

| Part | Does | Must never |
|---|---|---|
| Web app | Shows screens | Store a Git token or AI key |
| Backend API | Sign-in, validation, approvals, starting jobs | Run long work or repo code |
| Worker | Runs migrations, calls Git and AI providers | Run repo code itself |
| Sandbox runner | Builds and runs repo code in containers | See any credential |
| Package proxy | Lets containers reach approved registries only | Allow any other address |
| PostgreSQL | Stores everything and holds the job queue | Accept a connection from a sandbox |

The sandbox runner is separate because control of Docker is effectively control of the machine.

**Why not microservices?** The API and worker share one codebase and one database. They are separate
processes only because one answers in milliseconds and the other works for many minutes.

## 3. How data moves

```mermaid
flowchart TB
  A[Clone at<br/>fixed commit] --> B[Scan for<br/>secrets]
  B --> C[Code map<br/>and vectors]
  B --> R[Run original,<br/>record checks]
  C --> D[Plan]
  R --> D
  D --> E{{User<br/>approves}}
  E --> F[Retrieve and<br/>translate]
  F --> G[Build]
  G -->|errors| F
  G --> H[Compare<br/>behaviour]
  H -->|differences| F
  H --> I[Report]
  I --> J{{User<br/>approves}}
  J --> K[Push to<br/>new repo]
```

| Data | Leaves the server? | To whom |
|---|---|---|
| Source code | Yes, in parts | The AI provider this user chose |
| Migrated code and report | Yes | The new repo this user chose |
| Git tokens and AI keys | Only to their own service | GitHub, GitLab or that AI provider |
| Vectors | No | Made by a local model |

## 4. Migration states

```mermaid
stateDiagram-v2
  [*] --> queued
  queued --> analysing
  analysing --> awaiting_plan_approval
  awaiting_plan_approval --> analysing: changes requested
  awaiting_plan_approval --> translating: approved
  awaiting_plan_approval --> rejected: rejected
  translating --> comparing
  translating --> paused_spend_limit
  comparing --> paused_spend_limit
  paused_spend_limit --> translating: limit raised
  paused_spend_limit --> comparing: limit raised
  comparing --> awaiting_push_approval
  awaiting_push_approval --> pushing: approved
  awaiting_push_approval --> rejected: rejected
  pushing --> completed
  completed --> [*]
  rejected --> [*]
```

Any unfinished state can also move to `failed` or `cancelled`. Rejecting at an
approval ends the migration as `rejected`, so the dashboard can tell it from one that was stopped. Analysis can also pause at the spending limit.

| Status | What happens | Next |
|---|---|---|
| `queued` | Waiting for the worker | analysing |
| `analysing` | Clone at a fixed commit, scan for secrets, map the code, run the original, record checks, write the plan | awaiting plan approval |
| `awaiting_plan_approval` | **Stops for the user** | translating, analysing again with the user's comments, or rejected |
| `translating` | Module by module: retrieve, translate, build, repair | comparing |
| `comparing` | Run the checks on the new app, repair differences | awaiting push approval |
| `awaiting_push_approval` | **Stops for the user**, with the full report | pushing, or rejected |
| `pushing` | One push to the new repo | completed, marked full or partial |

At any time a job can become `paused_spend_limit`, `failed` or `cancelled`.

Rules:

- **Approvals are tied to content.** We store a hash of what the user saw. If the plan or code
  changes afterwards, the approval no longer counts.
- **Every decision is kept.** Approved, rejected or changes requested, with the time we asked and the
  time the user answered. An audit table records every status change. See DATABASE.md, section 5.
- **Repairs are limited:** 4 build repairs per module, then 3 rounds for behaviour differences.
  What is still broken is reported, not hidden.
- **Restarts are safe.** LangGraph saves progress after each step. A push checks whether its commit
  already exists before trying again.
- **Saved progress holds IDs only,** never keys or source code.

## 5. RAG design

```mermaid
flowchart LR
  M[Module to<br/>translate] --> G[Dependency map]
  M --> K[Keyword search]
  M --> V[Vector search]
  K --> F[Merge rankings]
  V --> F
  G --> X[Fill token budget]
  F --> X
  T[Finished<br/>translations] --> X
  D[Framework docs] --> X
  X --> P[Prompt]
```

**Index:** split code by function, class and route, not by a fixed number of characters. Each piece
gets a keyword index and a 384-number vector from a small local model (`bge-small-en-v1.5`).

**Retrieve for each module:**

1. Follow the dependency map: what it calls, what calls it, the models it uses.
2. Add keyword matches and vector matches.
3. Merge the two rankings (reciprocal rank fusion) and remove duplicates.
4. Add finished translations of its dependencies, then relevant framework docs.
5. Fill a fixed token budget in that order.

**Measure:** for each test repo we hand-label the code each module needs, then compare the map alone,
map plus keyword, and all three. The target is finding 90% of needed pieces in the top 10. That
embedding model was trained mostly on ordinary text, so vector search may add little for code. If so, we
change the model or remove it.

## 6. Deployment

**On one computer (first)**

```mermaid
flowchart LR
  subgraph Mac[Your Mac, 8 GB]
    W[Web] --> A[API]
    K[Worker]
    subgraph Docker[Docker, 4 GB]
      P[(PostgreSQL)]
      S[Sandbox runner]
      X[Package proxy]
      C[Temporary containers]
    end
    A --> P
    K --> P
    K --> S
    S --> C
    C --> X
  end
```

**In the cloud (step 8)**

```mermaid
flowchart LR
  I[Internet] -->|HTTPS| N[NGINX]
  subgraph App[Application server]
    N --> W[Web]
    N --> A[API]
    K[Worker]
    P[(PostgreSQL)]
    A --> P
    K --> P
  end
  subgraph Box[Sandbox server, private network]
    S[Sandbox runner]
    C[Containers with gVisor]
    X[Package proxy]
    S --> C
    C --> X
  end
  K --> S
  P --> B[Encrypted backups]
```

## 7. Quality goals

These are targets to test against, not measured results.

| Quality | Target |
|---|---|
| Speed | 95% of API requests finish within 300 ms, not counting calls to Git or AI |
| Live progress | A change appears in the browser within 2 seconds |
| Recovery | After a worker crash, the job resumes within 3 minutes from its last saved step |
| Isolation | No query returns another user's data |
| Capacity | One migration at a time on the Mac; more by adding workers |
| Backup in the cloud | Daily, with a tested restore |

## 8. When something fails

| Failure | What happens |
|---|---|
| Worker crashes | Its 2-minute lease ends, another worker continues from the last saved step, up to 3 attempts |
| AI is busy or times out | Wait and retry with growing delays, then fail with a clear reason |
| AI key is refused | Fail without retrying; ask the user to update the connection |
| Spending limit reached | Pause before the call; the user can raise the limit or stop |
| Original app won't start | Continue, but mark behaviour checks "not tested" |
| Code won't build after all repairs | Report what fails; the result is partial |
| Push is interrupted | Check whether the commit already exists before trying again |
| Browser disconnects | Work continues; live progress resumes where it left off |

## 9. Growing later

| When this happens | Do this |
|---|---|
| Migrations wait in line | Add workers; the queue already gives each job to only one |
| The database becomes the slow part | Move the queue to Redis, or add a read copy |
| Builds need more power | Add sandbox servers |
| Larger repos | Translate independent modules in parallel |

None of these are built until needed.

## 10. Open source

- The public repo contains code only. Keys and user data live in each installation's database.
- Every installation creates its own master key at first start. There is no default key or password.
- Setup is one configuration file and one command, tested on a clean machine.
- Secret scanning runs on every push, so a contributor can't publish a key by accident.
- The repo includes a licence, README, contributing guide, security reporting policy and a guide to
  adding a language pack or AI provider.
