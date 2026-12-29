# Step 2: analysis, RAG and GitHub push

**Goal:** the tool finds the code a module really needs (instead of only the dependency map) and measures whether that
helps. A finished migration is pushed to a new GitHub repo, after the connections are checked.

**State:** retrieval built and used by migrations (2026-12-29); clone and push built and tested on GitHub
(2026-12-26). Not done: a paid real run to see whether less context changes quality or cost.

**Decisions (2026-12-26):** I write the second sample app; the push uses the `gh` login already on this computer;
the user creates the empty repos and gives the links.

## Part A: Retrieval (RAG), measured

1. Split code by function, class and route. Keep a keyword index. Add vectors from a small local model (no second AI key,
   no cost per call).
2. For each module: dependency map, then keyword and vector matches, merged, filling a fixed token budget.
3. Hand-label what each module needs in the test repos. Compare three setups: map only, map plus keyword, all three.
   Target: 90% of the needed pieces in the top 10. If vectors add nothing for code, remove them and say so.
4. Run `bookings-api` again (about $1) to see whether the AI's context, quality or cost changed. It is only 418 lines, so
   a second, larger test repo is needed for the numbers to mean anything.

## Part B: GitHub push

**Git connection check (built 2026-12-26):** `apps/git.py`. From: the address is valid, the repo can be read and the
branch exists. To: the repo exists and this login can push (a dry-run push, nothing is written). From and To must
differ. Each problem says who can fix it: the user or the admin. Tested against your real repos (good case, missing
branch, missing repo, same repo twice, bad address) and against a public repo you can only read (correctly refused).
Your push-test repo was not changed. A problem the user can't fix shows only "Please try again later."; the details go
to `runs/admin-problems.jsonl` for the admin. No email (decided 2026-12-26). The form and button come in step 4.

**Clone and push (built 2026-12-26):** `migrate --from URL --branch main --to java-spring --push-to URL
[--push-branch NAME]`. All checks run first, Git included. From is cloned (latest commit only, and that commit is
recorded). The result is pushed only if the migration completes. Before pushing, the new code is scanned for
secrets. The To branch: the one named, if it exists (a commit is added on top); otherwise a new branch named after the
From branch, or that name plus "-migrated" if it is taken. A push never forces. `run.json` records the source commit
and the push. Tested: 6 tests with real Git on local repos, and a full replay run that cloned, migrated and pushed 25
files to a new branch, with main untouched. A wrong branch stops the run before anything is sent. Pushed to GitHub on
2026-12-26: the replay result went to a new branch `replay-test` in the push-test repo (commit fff2262); main was
unchanged.

1. Check the Git connection first, with the other checks: the sign-in works, and the destination repo can be written to.
2. After a completed migration, create a new branch or new repo, commit `app/` and the report, and push. The source repo
   is never written to. No second approval (your decision, 2026-12-24).
3. Scan for secrets before pushing, as the design says.
4. Test against a throw-away repo that you create. Nothing is pushed to any repo without you naming it.

## Second sample app: `evals/repos/warehouse-api` (done)

1,043 lines in 28 files: warehouse stock ledger, suppliers, purchase and sales orders, reorder reports. Shared helpers
(`common/`, `services/stock.py`) are used from far away on purpose, so retrieval has something to find. Checked: it
installs, starts and gives 97 checks from its API description, and one real flow (receive 60, ship 50 with the 5%
discount, refuse an oversell with 409) gave the right answers. Not tested: every other endpoint by hand.

## Retrieval measured, first round (2026-12-26)

Labels in `evals/retrieval/*.json` were written by hand before any retriever existed. Run it yourself, free:
`uv run python -m evals.retrieval.measure`

bookings-api: 49 pieces, 7 labelled files, 36 needed pieces

| Method | Found in top 10 | Found in top N (N = number needed) | Found at all | Text sent, top 10 | Text sent, all |
|---|---|---|---|---|---|
| whole files (today) | - | - | 100% | - | 27k chars |
| map | 100% | 97% | 100% | 10k chars | 11k chars |
| keyword | 31% | 22% | 100% | 26k chars | 61k chars |
| map + keyword | 100% | 100% | 100% | 21k chars | 61k chars |

warehouse-api: 125 pieces, 14 labelled files, 126 needed pieces

| Method | Found in top 10 | Found in top N (N = number needed) | Found at all | Text sent, top 10 | Text sent, all |
|---|---|---|---|---|---|
| whole files (today) | - | - | 100% | - | 127k chars |
| map | 77% | 83% | 94% | 31k chars | 52k chars |
| keyword | 15% | 16% | 100% | 59k chars | 390k chars |
| map + keyword | 79% | 90% | 100% | 42k chars | 391k chars |

**What this says**

- **Map by piece** (follow what each function or class uses by name) finds 94 to 100% of what is needed and sends
  about 60% less text than today's whole files (27k to 11k, and 127k to 52k characters). Its only misses are the 8 routers that `warehouse-api/main.py`
  registers in a loop, which no name lookup can see.
- **Keyword search alone is weak**: 15 to 31% in the top 10. It is useful only as a second opinion.
- **Map + keyword** finds 3 of the 8 routers the map misses, and the most in the top N (90 to 100%).
- **Target 90% in the top 10 is not met on warehouse-api (79%).** 12 of its 14 labelled files need more than 10 pieces,
  so the best possible score there is 88%. Top 10 is too small a cut for this repo; a text budget fits better.
- **Not measured yet:** vector search, and whether less context changes translation quality or cost. Only a real
  AI run can show the second.

## Retrieval used in migrations (2026-12-29)

Each module now gets the **parts** of other files it uses, not whole files: everything the map reaches (nearest
first), then the 3 best keyword finds the map did not reach, cut at 40,000 characters (`Retriever.context`). The
numbers that chose it, with the 40k limit, over all labelled files:

| Keyword finds added | bookings-api found / sent | warehouse-api found / sent |
|---|---|---|
| 0 | 100% / 11k | 94% / 51k |
| **3 (chosen)** | **100% / 21k** | **95% / 68k** |
| 5 | 100% / 26k | 96% / 81k |
| 12 | 100% / 39k | 98% / 121k |

Whole files today: 27k and 127k. More keyword finds cost a lot of text for very little.

Each module's numbers go into the run log, `run.json` (`related_code`) and the report. Tested: 96 tests pass
(Docker included), and the replay demo still gives 61 of 61 checks. On bookings-api it sent 19.6k characters
instead of 21.6k: a small repo, so a small saving; and the first module (no imports) got 2.5k of keyword finds it
probably does not need. The replay gives fixed answers, so it shows the pipeline works, not that the AI does as well
with less context. Only a paid run on warehouse-api can show that.

## Decisions (answered)

1. **Larger test repo:** I write a second sample app (about 1,500 lines) so retrieval has something to find, or you give
   me an open-source FastAPI app you choose. Recommended: I write it, so the labels are exact.
2. **GitHub sign-in:** use the `gh` login already on your computer for now (nothing stored by this project). Accounts and
   encrypted tokens come in step 3.
3. **Push target:** a new empty repo you create and name. I will not create repos on your account.
