# Code Migrator: project plan

Status: approved on 2026-12-23. Design approved the same day. Stage 3 (development) is in progress; step 1 was approved on 2026-12-24, step 2 is next: [step 1](steps/STEP-1.md) is built and has had a real AI run (see the step 1 page for results). "Code Migrator" is a working name.

## 1. What we are building

A user signs in, connects a Git repo, picks a target, and gets a new repo containing the
migrated application plus a report on what was and wasn't proven to work.

Two kinds of migration:

- **Language migration**: the same application in another language, in any direction: for example Ruby to Java,
  Java to Ruby, Ruby to Python, JavaScript to Go, Go to JavaScript, and so on. The goal is any language to any
  language, one pack per language (see "Languages are not fixed"). Added as a goal on 2026-12-26.
- **Web to mobile, and mobile to web**: the user picks the result: an Android app, an iOS app, or both. The mobile
  app uses the existing web app's backend. The reverse also works: a mobile app becomes a web app that uses the same
  backend. Added on 2026-12-26.

**What makes it worth building:** anyone can ask an LLM to translate a file. This product
builds the result, runs the same API tests against the old and new applications, and shows
the difference. The user gets evidence, not just code.

## 2. The first version

| Area | In the first version | Later |
|---|---|---|
| Languages the user can choose | Any, labelled verified or experimental | More verified combinations |
| First verified route | Python (FastAPI) to Java 21 (Spring Boot) | Node.js, Go, C# and others, by demand |
| Second verified route | Java (Spring Boot) to Python (FastAPI), to prove the core is not tied to one direction | |
| First verified mobile route | React web app to React Native (Expo), which gives Android and iOS from one code base | Native Android (Kotlin) and native iOS (Swift), chosen by the user; mobile to web (React Native, Kotlin or Swift to a React web app); Flutter |
| Repo size | Up to about 5,000 lines of source | Larger repos |
| Git | GitHub, then GitLab | GitHub App / OAuth sign-in, Bitbucket |
| AI provider | The user's choice: Claude, OpenAI, or any service with an OpenAI-compatible API | Codex and Cursor as coding agents |
| Accounts | Anyone can register; keys and data are private to each user | Sign in with GitHub or GitLab |
| Distribution | Open source; anyone can run their own copy | |
| Where it runs | Your Mac with Docker Compose, then one cloud server with HTTPS (step 8) | Scaling to many users |

### Languages are not fixed

The user chooses the source and the target. Python, Java and React are only the first ones we
test. **The core contains no language-specific code**; everything specific lives in packs:

- **Source pack:** how to parse, run and test an application in that language.
- **Target pack:** project template, build image, build commands and framework docs.

Any source pack can work with any target pack. Adding Go as a target makes it available from
every supported source, so 5 sources and 5 targets need 10 packs, not 25 separate converters.
For example, with Ruby, Java, Python, JavaScript and Go each as a source and a target pack, every direction between
them is covered: Ruby to Java, Java to Ruby, Ruby to Python, JavaScript to Go, Go to JavaScript and the rest.

A pack is for a framework, not only a language: Ruby means Rails, JavaScript means Express or Next.js. Each new pack
is real work (build rules, a sandbox image, library downloads, its own tests), so packs are added one at a time,
and a pair is called verified only after a real run builds, starts and matches the original's behaviour.
Applications with no HTTP API (scripts, batch jobs, libraries) need a different kind of behaviour check, not
designed yet.

Mobile works the same way. Platforms are target packs (Android, iOS, React Native for both) and source packs
(for mobile to web). The user picks Android, iOS or both on the new migration form.

Every combination shows one of two labels:

| Label | Meaning |
|---|---|
| **Verified** | Both packs exist and the combination has passed our test repos |
| **Experimental** | Any other combination. The AI works out the build setup itself. The user can still run it, and the report says clearly what could not be built or checked |

So the user is never blocked by our list, and we never claim quality we haven't measured.

Not planned for the first version: billing, teams, migrating live database data, app store
publishing.

## 3. What the user does

1. Creates an account.
2. Adds a Git token and an AI provider key.
3. Starts a new migration request and fills in **From** (the source repo and its branch) and **To** (the repo the
   result is pushed to). A **Test connection** button checks both: each repo exists, the branch exists, From can be
   read and To can be written (a dry-run push, nothing is written). The same check runs again when the request is
   submitted. A problem the user can fix (wrong address or branch, no access, login refused) is shown with what to
   do, and the request cannot go on until it is fixed. A problem the user cannot fix (for example Git failing on the
   server) shows a pop-up that says "Please try again later.", and the details are kept in a log for the admin (no
   email). The **To branch** is optional: if it is empty or does not exist, a new branch named after the From branch
   is created; if To already has a branch with that name, "-migrated" is added. A push never forces. Added on
   2026-12-26, changed the same day.
   The source language is detected; the user picks the target language and application format (web, API or mobile).
4. Reads the analysis: what was found, what is risky, the estimated cost.
5. **Clicks Migrate**, after every connection (Git, AI key and credit, Docker, package sites) has been checked and the
   estimated cost is shown. A broken connection shows a warning and the migration does not start. Changed on 2026-12-24:
   the plan is no longer approved separately, because making it costs AI credit.
6. Watches progress live.
7. Reviews the result: old and new code side by side, build result, test comparison.
8. The result is pushed to a **new** repo, with no second approval (changed on 2026-12-24). The source repo is never written to.

## 4. How a migration works

```
check connections -> [user clicks Migrate] -> clone -> analyse -> plan -> translate -> build -> compare behaviour -> report -> push
                                                   ^           |             |
                                                   +-- repair -+-------------+   (limited attempts)
```

- **Analyse:** parse the code and build a map of files, functions, routes, data models and dependencies.
- **Plan:** choose library equivalents and the order of work, dependencies first.
- **Translate:** one module at a time, with only the relevant context.
- **Build and repair:** compile it, give real errors back to the AI, stop at a fixed limit.
- **Compare behaviour:** send the same requests to both applications and compare status, body and
  database effect. For mobile: type-check, build, and test the main screens and API calls.
- **Report:** passed, failed and not tested, listed separately. A partial result is labelled partial.

### Where RAG is used

| Retrieved | Why |
|---|---|
| Related source code, by dependency map plus keyword and vector search | Correct translation needs the callers, models and config, not just one file |
| Target framework docs for the exact version | Prevents outdated or invented APIs |
| Earlier translations from the same job | Keeps names and patterns consistent |

We will measure whether retrieval improves results compared with the dependency map alone. If a
part doesn't help, we remove it.

## 5. Technology

| Part | Choice | Reason |
|---|---|---|
| Frontend | Next.js, TypeScript | Good for live progress and code comparison screens |
| Backend | Python, FastAPI | Best fit for the AI and code-parsing libraries |
| Workflow | LangGraph | Can pause for approval and resume after a crash |
| AI calls | Each provider's official SDK behind our own interface | LangChain can lag behind new models; we avoid that risk |
| Database | PostgreSQL with pgvector | One database for app data, vectors and the job queue |
| Embeddings | Small model running locally | The user needs only one AI key |
| Code parsing | Tree-sitter | One tool for many languages |
| Build and test | Temporary Docker containers | Isolates code we don't trust |

This is the three-tier structure you asked for: frontend, backend, database. A separate worker
process runs the long jobs. Kafka, Redis and Kubernetes are left out until something needs them.

### Claude, OpenAI, Codex and Cursor are not the same kind of thing

- **Claude and OpenAI models** answer individual requests. Our workflow stays in control.
- **Codex and Cursor** are coding agents that run their own loop. Both can be driven from code
  with an API key ([Codex SDK](https://learn.chatgpt.com/docs/codex-sdk),
  [Cursor SDK](https://cursor.com/blog/typescript-sdk)).

They need two different interfaces. We start with the first and add agents as an alternative
"translate" step. A Claude, ChatGPT or Cursor subscription login is not used; users supply API keys.

## 6. Security

These are expensive to add later, so they are built in from the start:

- Git tokens and AI keys are encrypted in the database, never shown again, never logged.
- We ask for the narrowest Git access: read on the source, write on the new repo.
- Repo code runs only in containers with no credentials, limited CPU, memory and time, and
  network access limited to package downloads.
- Text inside a repo is treated as data. A comment saying "ignore your instructions" has no authority.
- We scan for secrets before sending code to an AI provider and before pushing.
- The user is told which provider receives their code, and confirms they have the right to migrate it.
- Every record belongs to a user, and every query checks that.

## 7. Development order

Each step ends with something you can run and review. There are no dates; we reorder if building
teaches us something.

| # | Step | Done when |
|---|---|---|
| 1 | Prove the core: a command-line migration of one small FastAPI app | The Java app builds, and the test comparison runs against both apps |
| 2 | Analysis and RAG, and GitHub push | On test repos, the right related code is retrieved, with measured scores. A finished migration is pushed to a new GitHub repo, after the Git connection is checked |
| 3 | Backend and database: accounts, encrypted keys, jobs, approvals | A job survives a restart and one user can't see another's data |
| 4 | Frontend | The whole flow in section 3 works in the browser |
| 5 | GitLab, OpenAI and custom AI providers | A real migration lands in a new repo on GitLab too, and runs on each kind of AI connection |
| 6 | Any language: second verified route and experimental mode | Java to Python works by adding packs only, with no change to the core, and an unlisted language runs as experimental |
| 7 | Web to mobile and mobile to web | React to React Native: the app runs on an Android emulator and an iOS simulator against the original backend. Then native Android or iOS as the user picks, and mobile to web |
| 8 | Cloud deployment and FDE documents | It runs over HTTPS, with a case study and runbook |

Step 1 comes first because it is the biggest risk. If the core translation isn't good enough, we
learn that before building screens around it.

## 8. Testing and quality

Tests are written during every step. Stage 4 is the full check of the finished product:

- **Our own code:** unit, API and browser tests, run automatically on every push.
- **Migration quality:** a fixed set of 5 small repos per verified route, run with one command. We track
  build success, behaviour match, repair attempts, cost and time.
- **First target:** 4 of 5 repos build, and at least 90% of behaviour checks match on those that
  build. This is a goal, not a prediction. We publish the real numbers.
- **Security:** hostile repo text, leaked secrets, sandbox escape attempts, cross-user access.

## 9. Risks

| Risk | What we do |
|---|---|
| Code compiles but behaves differently | Compare behaviour; never call a build alone a success |
| Source repo has no tests | Generate API checks from the running original, and show the coverage |
| Quality varies between languages | Verified and experimental labels, with results published per route |
| No equivalent library | Raise it in the plan, before the user approves |
| AI cost grows | Estimate first, hard limit per job, cached context |
| This Mac has 8 GB of memory | One migration at a time; small containers |
| iOS apps can only be built on macOS with Xcode | The Linux sandbox can't build them. iOS builds run on a Mac (this one, or a macOS cloud runner); Android builds run in the sandbox. Xcode and an emulator are heavy for 8 GB, so mobile checks may need a bigger machine |
| Web and mobile screens don't map one to one | Mobile checks test the main screens and the API calls; the report lists screens that were changed or left out |

**Cost, rough estimate:** a 5,000-line repo might use 2 million input and 300,000 output tokens,
repairs included. At current Claude prices, before caching discounts, that is about $14 on
Opus 5.6 or $7 on Sonnet 5.6. Step 1 replaces this guess with a measurement.

**Measured (2026-12-24):** the 418-line sample app, Sonnet 5.6, cost **$0.94** for one complete run (7 calls). That is
about $2.25 per 1,000 lines, so 5,000 lines would be roughly $11 if cost grows in line (not tested). The tool's own
estimate was $0.22 to $0.63, too low. Failed attempts before it cost about $1.7 more.

## 10. How this supports an FDE profile

| FDE skill | Evidence here |
|---|---|
| Solving a real customer problem | Legacy modernisation, with a written case study |
| Working in unfamiliar code | The analysis and code map |
| AI engineering | RAG, agent workflow, provider choice, human approval |
| Proving it works | Behaviour comparison and published results |
| Shipping | Security, deployment, monitoring, runbook |

## 11. How we work together

| Stage | I do | You do |
|---|---|---|
| 1. Planning | This document | Approve or change it |
| 2. Design | Architecture, database, API, screens, sandbox and prompts | Review and approve |
| 3. Development | Code, tests and a walkthrough for each step | Run it, review it, approve the push |
| 4. Testing | Full test run and results | Accept or send back |

I don't start a stage until you approve the one before it.

## 12. What I need from you

**Now:** approval, including these three choices I made for you:

1. Any language can be chosen. Python (FastAPI) to Java (Spring Boot) is the first one we verify.
2. Claude is the first AI provider we test. Users can choose any provider.
3. It runs on your Mac first, and in the cloud at step 8.

**Before development, not now:** an empty Git repo for this project, an AI API key set on your
machine (never pasted in chat), and Docker Desktop running.
