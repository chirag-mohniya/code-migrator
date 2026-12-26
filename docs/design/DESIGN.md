# Code Migrator: design

Status: approved on 2026-12-23. Stage 3 (development) is in progress. Plan: [../PLAN.md](../PLAN.md)

| Document | Answers |
|---|---|
| [architecture.html](architecture.html) | HLD, LLD and database on one page with diagrams |
| [HLD.md](HLD.md) | System design: parts, data flow, deployment, failures, growth |
| [LLD.md](LLD.md) | Backend detail: classes, flows, API, sandbox, encryption, tests |
| [DATABASE.md](DATABASE.md) | Database architecture: relationships, access, transactions |
| [schema.sql](schema.sql), [schema_test.sh](schema_test.sh) | Exact tables, and the tests that check their rules |
| [prototype.html](prototype.html) | Clickable screens |

The Markdown files are the source. `architecture.html` is generated from them.

## Decisions (accepted with the approval)

| # | Decision | What I chose | Alternative |
|---|---|---|---|
| 1 | Sign-in | Anyone can register with email and password | "Sign in with GitHub", needs a registered GitHub app |
| 2 | New repo | The user picks an empty repo they made; the app can also create it if the token allows | Always create it, which needs a broader token |
| 3 | Spending | Limit of $20 per migration, editable; the job pauses and asks when it is reached | No default limit |
| 4 | Open-source licence | Apache 2.0: free to use and change, with patent protection | MIT (shorter), or AGPL (hosted versions must share their changes) |
| 5 | Screen style | As in the prototype | Tell me what to change |
| 6 | Audit after an account is deleted | Entries stay, without the user's identity | Delete them too, which leaves gaps in the record |
| 7 | Who sees the dashboard and activity | Each user sees only their own | Also add an administrator who sees all users |

Everything else follows from the approved plan.
