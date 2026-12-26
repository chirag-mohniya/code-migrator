# Step 2: analysis, RAG and GitHub push

**Goal:** the tool finds the code a module really needs (instead of only the dependency map) and measures whether that
helps. A finished migration is pushed to a new GitHub repo, after the connections are checked.

**State:** proposal agreed on 2026-12-26. Second sample app written; retrieval and push not started.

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

## Decisions (answered)

1. **Larger test repo:** I write a second sample app (about 1,500 lines) so retrieval has something to find, or you give
   me an open-source FastAPI app you choose. Recommended: I write it, so the labels are exact.
2. **GitHub sign-in:** use the `gh` login already on your computer for now (nothing stored by this project). Accounts and
   encrypted tokens come in step 3.
3. **Push target:** a new empty repo you create and name. I will not create repos on your account.
