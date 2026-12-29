"""The report the user reads, and the full record behind it."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from core.compare import Outcome
from core.migrate import Migration


def _score(outcomes: list[Outcome]) -> str:
    return f"{sum(o.result == 'match' for o in outcomes)} of {len(outcomes)}"


def markdown(m: Migration, note: str = "") -> str:
    r, ledger = m.result, m.ledger
    shown = [o for o in r.outcomes if not o.held_out and o.result != "not_tested"]
    held = [o for o in r.outcomes if o.held_out and o.result != "not_tested"]
    differs = [o for o in r.outcomes if o.result == "differs"]
    untested = [o for o in r.outcomes if o.result == "not_tested"]
    sent = sum(c["chars_sent"] for c in r.context.values())
    whole = sum(c["chars_whole_files"] for c in r.context.values())
    title = {
        "completed": "Every recorded check matches" if r.outcome == "full" else "Partial result",
        "paused_spend_limit": "Stopped at the spending limit",
        "failed": "Not finished",
    }[r.status]
    out = [
        f"# Migration report: {m.repo.name}",
        "",
        f"{m.source.label} to {m.target.label}. **{title}.**",
        "",
    ]
    if note:
        out += [f"> {note}", ""]
    if r.reason:
        out += [r.reason, ""]
    out += [
        "| | |", "|---|---|",
        f"| New application builds and starts | {'Yes' if r.built else 'No'} |",
        f"| Checks that match, seen by the AI | {_score(shown)} |",
        f"| Checks that match, held back from the AI | {_score(held)} |",
        f"| Not tested | {len(untested)} |",
        f"| Build repairs | {sum(r.build_repairs.values())} |",
        f"| Behaviour repair rounds | {r.behaviour_rounds} |",
        f"| Related code sent | {sent:,} characters (whole files would be {whole:,}) |",
        f"| AI cost | ${ledger.spent:.2f} of a ${ledger.limit:.2f} limit, {len(ledger.calls)} calls, {ledger.provider.model} |",
        "",
    ]  # fmt: skip
    if differs:
        out += ["## Behaves differently", "", "| Check | Difference |", "|---|---|"]
        out += [f"| {_cell(o.name)} | {_cell(o.reason)} |" for o in differs] + [""]
    if untested:
        out += ["## Not tested", "", *(f"- {o.name}: {o.reason}" for o in untested), ""]
    if r.plan and r.plan.risks:
        out += ["## Needs your attention", "", *(f"- {x}" for x in r.plan.risks), ""]
    out += ["## How it was checked", ""]
    out += [
        ("The same requests were sent to both applications, each time starting from the same data. The original's "
        "answers were recorded twice before any code was generated. Ids may be numbered differently and times may "
        "differ, but must be used and written in the same way. The content type is not compared when an answer has no body."),
        "", m.source.loose_rule, "",
        "These checks cover the requests listed in `run.json`. They don't prove that every possible request matches.",
        "",
    ]  # fmt: skip
    if ledger.calls:
        out += [
            "## AI calls",
            "",
            "| Step | Input tokens | From cache | Output tokens | Cost | Seconds | Problem |",
            "|---|---|---|---|---|---|---|",
        ]
        out += [
            f"| {_cell(c.step)} | {c.usage.input + c.usage.cache_write} | {c.usage.cache_read} | {c.usage.output} | ${c.cost_usd:.3f} | {c.seconds} | {_cell(c.problem)} |"
            for c in ledger.calls
        ] + [""]
    return "\n".join(out)


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def full_record(m: Migration) -> dict[str, Any]:
    r = m.result
    return {
        "source": {"pack": m.source.id, "repo": m.repo.name},
        "target": {"pack": m.target.id},
        "status": r.status,
        "outcome": r.outcome,
        "reason": r.reason,
        "built": r.built,
        "plan": asdict(r.plan) if r.plan else None,
        "approval": r.decision,
        "build_repairs": r.build_repairs,
        "behaviour_rounds": r.behaviour_rounds,
        "related_code": r.context,
        "ai": m.ledger.as_dict(),
        "checks": [
            {"name": x.check.name, "held_out": x.held_out, "steps": [asdict(s) for s in x.check.steps],
             "expected": [asdict(e) for e in x.expected]}
            for x in r.recorded
        ],
        "outcomes": [asdict(o) for o in r.outcomes],
    }  # fmt: skip
