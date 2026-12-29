"""migrate REPO --to java-spring, or migrate --from URL --branch main --to java-spring --push-to URL"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import tempfile
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

from apps import git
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
    except git.GitError as e:
        _note_for_admin(e.problems)
        sys.exit(f"Error: {e}")
    except MigrationError as e:
        sys.exit(f"Error: {e}")
    except KeyboardInterrupt:
        sys.exit("\nStopped. The sandbox was removed.")


def _arguments() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="migrate", description="Migrate a repo to another language and check its behaviour."
    )
    p.add_argument("repo", type=Path, nargs="?", help="folder with the original code; it is only read")
    p.add_argument(
        "--from", dest="from_url", metavar="URL", help="Git repo with the original code, instead of a folder"
    )
    p.add_argument("--branch", default="", help="branch of --from to migrate")
    p.add_argument(
        "--push-to", metavar="URL", help="Git repo that gets the result when the migration completes"
    )
    p.add_argument(
        "--push-branch",
        default="",
        help="branch of --push-to; if empty or missing, a new branch named after --branch",
    )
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
    if bool(a.repo) == bool(a.from_url):
        raise MigrationError("Give either a folder or --from with a Git address, not both.")
    if a.push_to and not a.from_url and not a.push_branch.strip():
        raise MigrationError("When the code comes from a folder, --push-to needs --push-branch.")
    with contextlib.ExitStack() as stack:
        return _migrate(a, stack)


def _migrate(a: argparse.Namespace, stack: contextlib.ExitStack) -> int:
    target = TARGETS[a.to]
    if a.limit <= 0:
        raise MigrationError("The spending limit must be more than 0.")
    provider = Replay(a.replay) if a.replay else Claude(a.model, a.effort)
    checks = {"Docker": docker_ready, "Library downloads": package_sites_ready}
    if isinstance(provider, Claude):
        checks["AI"] = provider.verify
    if a.from_url or a.push_to:
        checks["Git"] = lambda: _check_git(a)
    if problems := preflight(checks):
        print("\n!! The migration cannot start. Fix this first:\n")
        for p in problems:
            print(f"  [{p.name}] {p.message}")
        print("\nNothing was sent and nothing was spent.")
        return 2
    print("Connections checked: " + ", ".join(checks) + ": all working.")
    cloned = None
    if a.from_url:
        name = a.from_url.rstrip("/").removesuffix(".git").rsplit("/", 1)[-1].rsplit(":", 1)[-1] or "repo"
        folder = Path(stack.enter_context(tempfile.TemporaryDirectory())) / name
        cloned = git.clone(a.from_url, a.branch, folder)
        print(f"Cloned {a.from_url}, branch {a.branch}, commit {cloned.commit[:7]}.")
    repo = read_repo(folder if cloned else a.repo)
    source = max(SOURCES.values(), key=lambda s: s.detect(repo))
    if source.detect(repo) < 0.5:
        raise MigrationError(
            f"This repo's framework is not supported yet. Supported: {', '.join(s.label for s in SOURCES.values())}."
        )
    out = a.out or Path("runs") / f"{repo.name}-{datetime.now():%Y%m%d-%H%M%S}"
    if out.exists() and any(out.iterdir()):
        raise MigrationError(f"{out} is not empty. Nothing is ever overwritten; choose a new folder.")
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
    for f in result.files:
        path = out / "app" / f.path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f.content)
    if result.files:
        (out / "app" / "MIGRATION_REPORT.md").write_text(report)
    record = full_record(m)
    if cloned:
        record["source"]["git"] = asdict(cloned)
    ok = result.status == "completed"
    if a.push_to:
        record["push"] = _push(a, out, repo.name, source.label, target.label, cloned, ok)
        ok = ok and record["push"]["status"] == "pushed"
    (out / "run.json").write_text(json.dumps(record, indent=1, ensure_ascii=False))
    print(f"\nReport: {out / 'report.md'}")
    if result.files:
        print(f"New application: {out / 'app'}{os.sep}")
    return 0 if ok else 1


def _check_git(a: argparse.Namespace) -> None:
    problems: list[git.GitProblem] = []
    if a.from_url:
        problems += git.check_from(a.from_url, a.branch)
    if a.push_to:
        problems += git.check_to(a.push_to)
        if a.push_branch.strip() and (bad := git.check_branch_name("To", a.push_branch)):
            problems.append(bad)
        if a.from_url and git.same_repo(a.from_url, a.push_to):
            problems.append(
                git.GitProblem(
                    "To", "From and To are the same repo. The source repo is never written to.", "user"
                )
            )
    if problems:
        _note_for_admin(problems)
        raise git.GitError(problems)


def _push(a, out: Path, name: str, source: str, target: str, cloned, completed: bool) -> dict:
    now = datetime.now(UTC).isoformat(timespec="milliseconds")
    if not completed:
        print("\nThe migration did not complete, so nothing was pushed.")
        return {"status": "skipped", "reason": "migration did not complete", "created_on": now}
    origin = f"{cloned.url} branch {cloned.branch} at {cloned.commit}" if cloned else f"the folder {name}"
    message = f"Migrate {name} from {source} to {target}\n\nMade by Code Migrator from {origin}."
    from_branch = cloned.branch if cloned else a.push_branch
    try:
        pushed = git.push(out / "app", a.push_to, a.push_branch, from_branch, message)
    except git.GitError as e:
        _note_for_admin(e.problems)
        print(f"\n!! Push failed. {e}")
        return {"status": "failed", "problems": [asdict(p) for p in e.problems], "created_on": now}
    how = "new branch" if pushed.new_branch else "added a commit to the branch"
    print(f"\nPushed to {pushed.url}: {how} '{pushed.branch}', commit {pushed.commit[:7]}.")
    return {"status": "pushed", **asdict(pushed), "created_on": now}


def _note_for_admin(problems: list[git.GitProblem]) -> None:
    """Problems the user can't fix are kept here for the admin; the user is only told to try again later."""
    admin = [p for p in problems if p.who_fixes == "admin"]
    if not admin:
        return
    Path("runs").mkdir(exist_ok=True)
    with open(Path("runs") / "admin-problems.jsonl", "a") as f:
        for p in admin:
            now = datetime.now(UTC).isoformat(timespec="milliseconds")
            f.write(json.dumps({"created_on": now, **asdict(p)}) + "\n")


if __name__ == "__main__":
    main()
