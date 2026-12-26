"""migrate REPO --to java-spring"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from apps.sandbox.docker import DockerSandboxes, docker_ready, package_sites_ready
from core.contracts import MigrationError
from core.migrate import Migration
from core.preflight import preflight
from core.repo import read_repo
from core.report import full_record, markdown
from packs import SOURCES, TARGETS
from providers.claude import PRICES, Claude
from providers.replay import Replay

REPLAY_NOTE = "This run used answers written in advance, not an AI. It shows that the pipeline works, not how good the AI is."


def main() -> None:
    a = _arguments()
    try:
        sys.exit(_run(a))
    except MigrationError as e:
        sys.exit(f"Error: {e}")
    except KeyboardInterrupt:
        sys.exit("\nStopped. The sandbox was removed.")


def _arguments() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="migrate", description="Migrate a repo to another language and check its behaviour."
    )
    p.add_argument("repo", type=Path, help="folder with the original code; it is only read")
    p.add_argument("--to", required=True, choices=sorted(TARGETS), help="target language and framework")
    p.add_argument("--out", type=Path, help="new folder for the result (default: runs/<name>-<time>)")
    p.add_argument("--model", default="claude-opus-5-6", choices=sorted(PRICES))
    p.add_argument("--effort", default="medium", choices=["low", "medium", "high", "xhigh", "max"])
    p.add_argument("--limit", type=float, default=20.0, help="most to spend on AI, in USD (default: 20)")
    p.add_argument("--yes", action="store_true", help="start without asking")
    p.add_argument(
        "--replay", type=Path, metavar="FOLDER", help="use answers written in advance instead of an AI"
    )
    return p.parse_args()


def _run(a: argparse.Namespace) -> int:
    repo = read_repo(a.repo)
    source = max(SOURCES.values(), key=lambda s: s.detect(repo))
    if source.detect(repo) < 0.5:
        raise MigrationError(
            f"This repo's framework is not supported yet. Supported: {', '.join(s.label for s in SOURCES.values())}."
        )
    target = TARGETS[a.to]
    if a.limit <= 0:
        raise MigrationError("The spending limit must be more than 0.")
    out = a.out or Path("runs") / f"{repo.name}-{datetime.now():%Y%m%d-%H%M%S}"
    if out.exists() and any(out.iterdir()):
        raise MigrationError(f"{out} is not empty. Nothing is ever overwritten; choose a new folder.")
    provider = Replay(a.replay) if a.replay else Claude(a.model, a.effort)
    checks = {"Docker": docker_ready, "Library downloads": package_sites_ready}
    if isinstance(provider, Claude):
        checks["AI"] = provider.verify
    if problems := preflight(checks):
        print("\n!! The migration cannot start. Fix this first:\n")
        for p in problems:
            print(f"  [{p.name}] {p.message}")
        print("\nNothing was sent and nothing was spent.")
        return 2
    print("Connections checked: " + ", ".join(checks) + ": all working.")
    lines = sum(t.count("\n") + 1 for t in repo.files.values())
    print(f"{repo.name}: {source.label}, {len(repo.files)} files, {lines} lines. Target: {target.label}.")
    sandboxes = DockerSandboxes()
    out.mkdir(parents=True, exist_ok=True)
    first = Migration(repo, source, target, provider, sandboxes, a.limit, lambda *_: None)
    if not a.replay:
        low, high = first.estimate()
        keeps = " Anthropic keeps it for 30 days with this model." if "opus-5-6" in a.model else ""
        print(f"This code will be sent to {provider.name} ({a.model}).{keeps}")
        print(f"Estimated cost: ${low:.2f} to ${high:.2f}. Spending limit: ${a.limit:.2f}.")
        if (
            not a.yes
            and input("I have the right to migrate this code and agree to send it. Start? [y/N]: ")
            .strip()
            .lower()
            != "y"
        ):
            print("Nothing was sent.")
            return 1
    with open(out / "events.jsonl", "w") as log:

        def tell(kind: str, message: str) -> None:
            now = datetime.now(UTC)
            print(f"{now.astimezone():%H:%M:%S}  {message}", flush=True)
            log.write(
                json.dumps(
                    {"created_on": now.isoformat(timespec="milliseconds"), "kind": kind, "message": message}
                )
                + "\n"
            )
            log.flush()

        m = Migration(
            repo, source, target, provider, sandboxes, a.limit, tell, "started with --yes" if a.yes else ""
        )
        result = m.run()
    report = markdown(m, REPLAY_NOTE if a.replay else "")
    (out / "report.md").write_text(report)
    (out / "run.json").write_text(json.dumps(full_record(m), indent=1, ensure_ascii=False))
    for f in result.files:
        path = out / "app" / f.path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f.content)
    if result.files:
        (out / "app" / "MIGRATION_REPORT.md").write_text(report)
    print(f"\nReport: {out / 'report.md'}")
    if result.files:
        print(f"New application: {out / 'app'}{os.sep}")
    return 0 if result.status in {"completed"} else 1


if __name__ == "__main__":
    main()
