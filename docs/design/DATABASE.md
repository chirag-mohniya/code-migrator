# Database architecture

PostgreSQL 17 with pgvector. The exact definition is [schema.sql](schema.sql), tested by
[schema_test.sh](schema_test.sh).

## 1. Overview

The database has 18 tables: accounts and keys (3), migrations and jobs (2), code map and
docs (4), plan and approvals (3), results (2), history, cost and audit (4). One view,
`migration_dashboard`, feeds the dashboard.

- PostgreSQL itself separates users (row-level security), so a forgotten filter in our code
  shows no rows instead of someone else's.
- A migration cannot use another user's key; the database rejects it.
- Removing a key wipes the secret and keeps the history.
- Languages and AI providers are plain text, not fixed lists.
- Every request for a decision, and the user's answer, is kept with its status and dates.
- Important actions are written to an audit table that the app can read but not change.
- `schema_test.sh` checks 52 of these rules on a real PostgreSQL 17. All pass.

## 2. Main tables and relationships

```mermaid
erDiagram
  users ||--o{ sessions : "logs in with"
  users ||--o{ connections : owns
  users ||--o{ migrations : owns
  connections ||--o{ migrations : "used by"
  migrations ||--o{ jobs : queues
  migrations ||--o{ plans : has
  plans ||--|{ modules : contains
  migrations ||--o{ approvals : "asks for"
  users |o--o{ audit_log : "acts in"
  users {
    uuid id PK
    text email UK
    text password_hash
  }
  sessions {
    bytea token_hash PK
    uuid user_id FK
    timestamptz created_on
    timestamptz expires_on
  }
  connections {
    uuid id PK
    uuid user_id FK
    text kind "git or ai"
    text provider "any"
    text last_four
    text status "active or removed"
    bytea ciphertext
    bytea wrapped_key
  }
  migrations {
    uuid id PK
    uuid user_id FK
    uuid source_git_id FK
    uuid target_git_id FK
    uuid ai_id FK
    text source_pack "any language"
    text target_pack "any language"
    text status
    numeric spend_limit_usd
    timestamptz created_on
    timestamptz updated_on
  }
  jobs {
    bigint id PK
    uuid migration_id FK
    text state
    int attempts
    timestamptz leased_until
  }
  plans {
    uuid id PK
    uuid migration_id FK
    int version
    jsonb body
  }
  modules {
    uuid id PK
    uuid plan_id FK
    int position
    text status
  }
  approvals {
    uuid id PK
    uuid migration_id FK
    text gate
    text status
    bytea subject_hash
    text comment
    timestamptz created_on
    timestamptz decided_on
  }
  audit_log {
    bigint id PK
    uuid user_id FK
    text actor
    text action
    text entity
    uuid entity_id
    text old_status
    text new_status
    timestamptz created_on
  }
```

## 3. Code, results and cost

```mermaid
erDiagram
  migrations ||--o{ source_files : reads
  source_files ||--o{ symbols : contains
  symbols ||--o{ symbol_edges : "depends on"
  migrations ||--o{ target_files : produces
  migrations ||--o{ checks : "is tested by"
  migrations ||--o{ events : logs
  migrations ||--o{ ai_calls : pays
  source_files {
    uuid id PK
    text path
    text content
  }
  symbols {
    uuid id PK
    uuid file_id FK
    text kind
    text name
    vector embedding
    tsvector search
  }
  symbol_edges {
    uuid from_id FK
    uuid to_id FK
    text kind
  }
  target_files {
    uuid migration_id FK
    text path
    int revision
  }
  checks {
    uuid id PK
    boolean held_out
    jsonb expected
    jsonb actual
    text result
  }
  events {
    bigint id PK
    text kind
    text message
  }
  ai_calls {
    bigint id PK
    numeric reserved_usd
    numeric cost_usd
  }
```

Two tables stand alone because they are shared by everyone and hold no user data: `doc_chunks`
(framework docs for RAG) and `route_results` (published quality per language combination).

## 4. What each table is for

| Table | Purpose |
|---|---|
| `users`, `sessions` | Accounts and logins |
| `connections` | Encrypted Git tokens and AI keys |
| `migrations` | One row per migration, with its state |
| `jobs` | Work waiting for or held by a worker |
| `source_files`, `symbols`, `symbol_edges` | The code map |
| `doc_chunks` | Framework docs |
| `plans`, `modules` | Each plan version and its ordered work |
| `approvals` | Every request for a decision and the user's answer |
| `audit_log` | Who did what, when, with the old and new status |
| `target_files` | Every revision of the generated code |
| `checks` | Expected and actual behaviour |
| `events` | Live progress and history |
| `ai_calls` | Tokens and cost of each call |
| `route_results` | Evidence for the verified label |

## 5. Decisions, audit and dashboard

**Decisions.** When a migration needs the user, the worker adds a row to `approvals` with status
`pending`. The user's answer fills in the same row once and can't be changed later.

| Column | Meaning |
|---|---|
| `gate` | What was asked: `plan`, `push` or `spend_limit` |
| `status` | `pending`, `approved`, `changes_requested`, `rejected`, or `cancelled` if the migration was stopped first |
| `comment` | The user's reason, if given |
| `created_on` | When we asked |
| `decided_on` | When the user answered |

**Audit.** Database triggers write `audit_log` in the same transaction as the change. Our code can't
forget an entry, and a change that fails leaves none.

| Recorded | Actions |
|---|---|
| Accounts | `user.registered`, `user.logged_in`, `user.logged_out`, `user.password_changed`, `user.deleted` |
| Connections | `connection.created`, `connection.removed` |
| Migrations | `migration.created`, `migration.status_changed`, `migration.spend_limit_changed`, `migration.deleted` |
| Decisions | `approval.requested`, `approval.approved`, `approval.rejected`, `approval.changes_requested`, `approval.cancelled` |

- Each entry holds the user, who acted (`user`, `worker` or `system`), the row, the old and new
  status, and `created_on`.
- It holds ids and statuses only. Comments, repo names, emails and keys are not copied into it.
- The API and worker can't add, edit or delete entries. Someone with full control of the database
  still could.
- Failed logins go to the server log, because they may not belong to any account.

**Dashboard.** `migration_dashboard` gives one row per migration: status, outcome, plan and push
decisions, waiting since, checks matched, cost, `created_on` and `updated_on`. The API filters it by
date and adds it up. Each user sees only their own figures and activity.

**Dates.** Columns ending in `_on` hold the date and time with time zone. Tables whose rows change
also have `updated_on`; the database sets it, except on `approvals`, which has `decided_on`.

## 6. Who can access what

| Role | Can | Can't |
|---|---|---|
| `cm_api` | Manage accounts, connections and migrations; answer approvals; read results and audit | Claim jobs, change results or change the audit |
| `cm_worker` | Claim jobs, write results, read connections, ask for approval | Approve, read passwords or sessions, or see the audit |
| Table owner | Upgrade the database structure | Is not used while the app runs |

`users` and `sessions` have no row-level security because they are read before we know who is asking.
The worker finds jobs through one function, `claim_job()`, then is limited to that job's user.

LangGraph keeps its saved progress in a separate schema that only the worker can read.

## 7. Actions that must happen together

| Action | In one transaction |
|---|---|
| Start | Migration and its first job |
| Approve | Lock migration, check state and hash, record the decision, change state, add job |
| Reject | The same checks, record the decision, state = `rejected`, no job |
| Pause for approval | Save the plan or report, add the `pending` approval, change state, finish the job |
| Any of these | Its audit entries |
| AI call | `reserve_ai_call()` locks the migration, adds up spending, then reserves or refuses |

## 8. Indexes

| Need | Index |
|---|---|
| A user's migrations, newest first | `(user_id, created_on)` |
| A user's activity and decisions, newest first | `(user_id, created_on)` on `audit_log` and `approvals` |
| Next waiting job | Partial index on unfinished jobs |
| Live events after a point | `(migration_id, id)` |
| Keyword search | GIN on `search` |
| Similar framework docs | HNSW on `embedding` |
| Similar code | None: one migration has a few hundred rows, so an exact scan is fast and more accurate |

## 9. Keeping and deleting data

- Deleting an account deletes everything that belongs to it. Audit entries stay, but no longer say
  whose they were.
- Deleting a migration deletes its decisions and comments. Its audit entries stay.
- Removing a connection wipes the secret and keeps the migration history.
- Source code, vectors and old revisions are deleted 30 days after a migration ends. The report,
  check results and costs stay until the user deletes them.
- The structure is upgraded with versioned Alembic migrations, each tested from an empty database.
