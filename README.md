# Code Migrator

Migrates a repository to another language, then sends the same requests to the old and the new application to check
that they behave the same. Open source under Apache 2.0.

**Status:** development step 1 of 8. It works from the command line for one route: Python (FastAPI) to Java
(Spring Boot). The website, accounts, Git push and more languages come in later steps. See [the plan](docs/PLAN.md).

## What you need

- Docker Desktop, running, with 4 GB of memory
- [uv](https://docs.astral.sh/uv/)
- A Claude sign-in or API key, only for real migrations

## Try it without an AI

This plays back a migration written by hand, with two mistakes planted in it. It shows the whole process, including
finding and repairing both mistakes. It says nothing about how good the AI is.

```bash
./migrate evals/repos/bookings-api --to java-spring --replay evals/replays/bookings-api
```

## From a Git repo, and push the result

```bash
./migrate --from https://github.com/owner/app.git --branch main --to java-spring \
          --push-to https://github.com/owner/app-java.git [--push-branch java]
```

Uses the Git login already on your computer. Both repos are checked before anything starts. The result is pushed
only if the migration completes, and never with force. Without `--push-branch`, or if that branch does not exist,
a new branch named after `--branch` is made.

## Add your AI key

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

The key is read from your computer. It is never written to a file by this project and never enters the sandbox.

## Migrate for real

```bash
./migrate evals/repos/bookings-api --to java-spring --limit 5
```

First it checks every connection it needs (Docker, your AI key and credit). If one is broken it stops and tells you
what to fix. Nothing is sent or spent until all are working. Then it shows the estimated cost and asks once: start or
not. After you start, it runs to the end with no more questions. The run stops before a call that could pass
`--limit` (in USD).

The result goes to a new folder in `runs/`. Your original folder is only read.

| File | Contents |
|---|---|
| `app/` | The new application |
| `report.md` | What matches, what differs, what was not tested, and the cost |
| `run.json` | Every check with both answers, the plan, your decision and each AI call |
| `events.jsonl` | What happened, with times |

## What this version accepts

- One FastAPI app with a `requirements.txt` in the top folder, up to 5,000 lines
- PostgreSQL through `DATABASE_URL`, or no database
- No sign-in, file uploads, background jobs or calls to other services: they are not checked

## Tests

```bash
uv run pytest -m "not docker"    # a few seconds
uv run pytest                    # everything, about 2 minutes, needs Docker
```

## Where things are

| Folder | Contents |
|---|---|
| `core/` | The migration itself. No language or AI provider is named here, and a test enforces it |
| `packs/` | What is specific to a language: one file per source or target |
| `providers/` | AI providers |
| `apps/` | The command and the Docker sandbox |
| `evals/` | Sample repos and replays |
