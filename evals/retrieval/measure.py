"""Measures retrieval against the hand-written labels. Free: no AI, no network.

    uv run python -m evals.retrieval.measure

For each labelled file, every method ranks the pieces of the other files. We count how many of the needed pieces
it finds, and how much text it would send.
"""

from __future__ import annotations

import json
from pathlib import Path

from core.repo import read_repo
from core.retrieve import Retriever
from packs import SOURCES

HERE = Path(__file__).parent
REPOS = HERE.parent / "repos"


def measure(name: str) -> dict[str, dict[str, float]]:
    labels = json.loads((HERE / f"{name}.json").read_text())["needs"]
    repo = read_repo(REPOS / name)
    source = SOURCES["python-fastapi"]
    pieces = source.pieces(repo)
    retriever = Retriever(pieces)
    code_map = source.map_code(repo)
    known = {p.id for p in pieces}
    if missing := {i for need in labels.values() for i in need} - known:
        raise SystemExit(f"{name}: labels name pieces that do not exist: {sorted(missing)}")

    methods = {
        "map": retriever.by_map,
        "keyword": retriever.by_keyword,
        "map + keyword": retriever.hybrid,
    }
    totals: dict[str, dict[str, float]] = {}
    needed_total = sum(len(v) for v in labels.values())

    def add(method: str, key: str, value: float) -> None:
        totals.setdefault(method, {}).setdefault(key, 0)
        totals[method][key] += value

    for path, need in labels.items():
        need = set(need)
        # today: every piece of every file reached through imports
        whole = [p.id for p in pieces if p.path in code_map.needs([path])]
        add("whole files (today)", "found_all", len(need & set(whole)))
        add("whole files (today)", "chars_all", sum(len(retriever.pieces[i].text) for i in whole))
        for method, rank in methods.items():
            ranked = rank([path])
            for k, label in ((10, "10"), (len(need), "n"), (len(ranked), "all")):
                top = ranked[:k]
                add(method, f"found_{label}", len(need & set(top)))
                add(method, f"chars_{label}", sum(len(retriever.pieces[i].text) for i in top))
    for method in totals.values():
        for key in list(method):
            if key.startswith("found_"):
                method[key.replace("found_", "recall_")] = method[key] / needed_total
    totals["_"] = {"files": len(labels), "needed": needed_total, "pieces": len(pieces)}
    return totals


def table(name: str, totals: dict[str, dict[str, float]]) -> str:
    info = totals["_"]
    rows = [
        f"\n{name}: {info['pieces']} pieces, {info['files']} labelled files, {info['needed']} needed pieces\n",
        "| Method | Found in top 10 | Found in top N (N = number needed) | Found at all | Text sent, top 10 | Text sent, all |",
        "|---|---|---|---|---|---|",
    ]
    for method, m in totals.items():
        if method == "_":
            continue
        if "recall_10" not in m:
            rows.append(
                f"| {method} | - | - | {m['recall_all']:.0%} | - | {m['chars_all'] / 1000:.0f}k chars |"
            )
            continue
        rows.append(
            f"| {method} | {m['recall_10']:.0%} | {m['recall_n']:.0%} | {m['recall_all']:.0%} | "
            f"{m['chars_10'] / 1000:.0f}k chars | {m['chars_all'] / 1000:.0f}k chars |"
        )
    return "\n".join(rows)


if __name__ == "__main__":
    for repo in ("bookings-api", "warehouse-api"):
        print(table(repo, measure(repo)))
