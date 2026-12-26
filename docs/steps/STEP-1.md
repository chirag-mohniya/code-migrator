# Step 1: prove the core

**Goal:** one command turns a small FastAPI app into a Spring Boot app that builds, and compares both.

**State:** built, tested with replayed answers, and run once with a real AI (Sonnet 5.6, 2026-12-24). **Approved on 2026-12-24.**

## Real run: `runs/real-5`

| | |
|---|---|
| Result | Builds and starts. Partial: 1 check could not be tested |
| Checks that match, visible / held back | 37 of 37 / 9 of 9 |
| Not tested | 1: a blank guest name makes the original crash (500) |
| Build repairs / behaviour repair rounds | 0 / 0 |
| Cost | $0.94, 7 AI calls, about 7 minutes |

**What this does and does not show.** All 46 recorded requests got the same answer from both apps, with no repair needed.
That is good for one small app. It covers only the requests in `run.json` and one sample. The repair loop did not run on
the real AI, so only the replay has proven it. Nobody has read the generated Java line by line yet.

**What it cost to get here.** Four earlier real attempts failed or were stopped and cost about $1.7 in total. They found
three tool problems, now fixed: an unusable plan (20 files in one module), a dropped connection that ended the run, and
cost that was only saved at the end.

## Review it

1. Run the replay command in the [README](../../README.md) and read `report.md` in the new folder.
2. Compare `evals/repos/bookings-api/app/` with `app/` in the result.
3. Read the code in this order:

| File | What to look at |
|---|---|
| `core/migrate.py` | The whole process, top to bottom |
| `core/compare.py` | How "behaves the same" is decided |
| `core/prompts.py` | What the AI is told |
| `packs/` | What it takes to add a language |
| `apps/sandbox/docker.py` | How untrusted code is locked in |

## How a result is proven

- Checks come from the API description and from the AI. Each is recorded twice on the original; answers that vary are
  dropped and listed.
- Recording finishes before any new code is written.
- Every check starts from the same data, so one failure can't cause others.
- A fifth of the checks is never shown to the AI. The report scores them separately.
- A repair is kept only if fewer of the visible checks differ. Otherwise it is undone.

## Differences from the design

| Design | Built | Why |
|---|---|---|
| Plan approved by the user before code is written | One decision: start, with the estimated cost shown first. The plan is still made and kept in the report | Making the plan is an AI call that costs money; the user wants nothing spent before they choose Migrate |
| Push approval | Not built yet (no Git push in step 1) | Push comes with Git access in a later step |
| Downloads allowed while building | Downloads happen before AI code exists | AI-written code never runs with a network |
| Sandbox runner is a separate service | Called directly by the command | There is no web server to separate it from yet; step 3 |
| LangGraph workflow | Plain Python | Pausing and resuming needs the database; step 3 |
| Tree-sitter code map | Python's own parser | Only one source language so far; step 2 |
| Asynchronous AI calls | One at a time | One migration runs at a time |

## Checks before starting

Docker, the AI key and the AI credit are checked first (the credit check is a one-token request). All problems are shown
together and the run does not start until they are fixed. Git access will be checked the same way when Git is added.

## Known limits

- The database checks see changes only through later requests, not by reading tables.
- Response headers other than the content type are not compared.
- The new app creates its tables on an empty database. Moving existing data is not covered.
- The sandbox limits memory, processor, processes and time, but not the size of its temporary disk.
- The cost range shown with the plan is a formula. It needs a few real runs to be tuned.
