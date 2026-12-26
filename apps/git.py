"""Git: the "Test connection" checks, cloning From, and pushing the result to To.

Uses the Git login already on this computer. The checks write nothing: the write test is a dry-run push.
A push never forces: it adds a commit on top of an existing branch, or creates a new branch.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from core.contracts import MigrationError
from core.repo import find_secrets

SECONDS = 30
LONG_SECONDS = 300  # clone, fetch and push move more data
CHECK_BRANCH = "refs/heads/code-migrator-connection-check"
ADDRESS_STARTS = ("https://", "ssh://", "git@")
LATER = "Please try again later."
BOT = ("Code Migrator", "code-migrator@localhost")  # only when this computer has no Git name set


@dataclass(frozen=True)
class GitProblem:
    where: str  # "From" or "To"
    message: str  # what is wrong and what to do; for "admin" problems, the details for the admin
    who_fixes: str  # "user", or "admin" when the user can't fix it

    @property
    def shown(self) -> str:
        """What the user sees. Problems the user can't fix only say to try again later."""
        return self.message if self.who_fixes == "user" else LATER


class GitError(MigrationError):
    def __init__(self, problems: list[GitProblem]):
        self.problems = problems
        super().__init__(" ".join(dict.fromkeys(f"{p.where}: {p.shown}" for p in problems)))


@dataclass(frozen=True)
class Cloned:
    url: str
    branch: str
    commit: str


@dataclass(frozen=True)
class Pushed:
    url: str
    branch: str
    new_branch: bool  # False: a commit was added on top of a branch that was already there
    commit: str


def check_from(url: str, branch: str) -> list[GitProblem]:
    """The source repo can be read and the branch exists."""
    if bad := _bad_address("From", url):
        return [bad]
    if not branch.strip():
        return [GitProblem("From", "Enter the branch to migrate, for example main.", "user")]
    if bad := check_branch_name("From", branch):
        return [bad]
    done, problem = _git("ls-remote", "--heads", url, f"refs/heads/{branch}")
    if problem:
        return [GitProblem("From", *problem)]
    if not done.stdout.strip():
        return [
            GitProblem(
                "From", f"The branch '{branch}' does not exist in {url}. Check the branch name.", "user"
            )
        ]
    return []


def check_to(url: str) -> list[GitProblem]:
    """The destination repo exists, and this login may push to it."""
    if bad := _bad_address("To", url):
        return [bad]
    _, problem = _git("ls-remote", url)
    if problem:
        return [GitProblem("To", *problem)]
    with tempfile.TemporaryDirectory() as folder:
        for args in (
            ("init", "-q", folder),
            ("-C", folder, "-c", "user.name=check", "-c", "user.email=check@localhost", "commit", "-q",
             "--allow-empty", "-m", "connection check"),
        ):  # fmt: skip
            _, problem = _git(*args)
            if problem:
                return [GitProblem("To", f"Git could not run on this computer: {problem[0]}", "admin")]
        _, problem = _git("-C", folder, "push", "--dry-run", "-q", url, f"HEAD:{CHECK_BRANCH}")
    if problem:
        message, who = problem
        if who == "user" and "not found" not in message:
            message = f"You can read {url} but not push to it. Check that your Git login has write access."
        return [GitProblem("To", message, who)]
    return []


def check_connection(from_url: str, branch: str, to_url: str, to_branch: str = "") -> list[GitProblem]:
    problems = check_from(from_url, branch) + check_to(to_url)
    if to_branch.strip() and (bad := check_branch_name("To", to_branch)):
        problems.append(bad)
    if not problems and same_repo(from_url, to_url):
        problems.append(
            GitProblem("To", "From and To are the same repo. The source repo is never written to.", "user")
        )
    return problems


def check_branch_name(where: str, name: str) -> GitProblem | None:
    done, _ = _git("check-ref-format", "--branch", name)
    if done.returncode == 0 and not name.startswith("-"):
        return None
    return GitProblem(where, f"'{name}' is not a valid branch name.", "user")


def pick_branch(to_branch: str, from_branch: str, existing: set[str]) -> tuple[str, bool]:
    """Which To branch gets the result, and whether it is new.

    The branch the user named, if it exists. Otherwise a new branch named after the From branch.
    If To already has a branch with that name, it gets "-migrated" so a branch nobody chose is never written to.
    """
    if to_branch.strip() and to_branch in existing:
        return to_branch, False
    name, base, n = from_branch, f"{from_branch}-migrated", 2
    if name in existing:
        name = base
    while name in existing:
        name, n = f"{base}-{n}", n + 1
    return name, True


def branches(url: str) -> set[str]:
    done, problem = _git("ls-remote", "--heads", url)
    if problem:
        raise GitError([GitProblem("To", *problem)])
    return {line.split("refs/heads/", 1)[1] for line in done.stdout.splitlines() if "refs/heads/" in line}


def clone(url: str, branch: str, folder: Path) -> Cloned:
    """Copies one branch of From into folder (which must not exist yet). Only the latest commit is fetched."""
    if problems := check_from(url, branch):
        raise GitError(problems)
    _, problem = _git(
        "clone", "-q", "--depth", "1", "--single-branch", "--branch", branch, "--", url, str(folder),
        seconds=LONG_SECONDS,
    )  # fmt: skip
    if problem:
        raise GitError([GitProblem("From", *problem)])
    done, problem = _git("-C", str(folder), "rev-parse", "HEAD")
    if problem:
        raise GitError([GitProblem("From", *problem)])
    return Cloned(url, branch, done.stdout.strip())


def push(app: Path, url: str, to_branch: str, from_branch: str, message: str) -> Pushed:
    """Pushes the files in app to To. Never forces, and stops if the files look like they hold a secret."""
    files = {
        p.relative_to(app).as_posix(): p.read_text("utf-8", errors="replace")
        for p in sorted(app.rglob("*"))
        if p.is_file() and ".git" not in p.relative_to(app).parts
    }
    if found := find_secrets(files):
        raise GitError(
            [
                GitProblem(
                    "To",
                    "Nothing was pushed: the new code seems to hold a secret at "
                    + ", ".join(found[:5])
                    + ". Remove it from the original repo and run again.",
                    "user",
                )
            ]
        )
    if bad := check_branch_name("To", to_branch or from_branch):
        raise GitError([bad])
    name, new = pick_branch(to_branch, from_branch, branches(url))
    with tempfile.TemporaryDirectory() as work:
        steps: list[tuple[str, ...]] = [("init", "-q", work)]
        if not new:
            steps += [
                ("-C", work, "fetch", "-q", "--depth", "1", "--", url, f"refs/heads/{name}"),
                ("-C", work, "checkout", "-q", "FETCH_HEAD"),
                ("-C", work, "rm", "-rq", "--ignore-unmatch", "."),
            ]
        for args in steps:
            _, problem = _git(*args, seconds=LONG_SECONDS)
            if problem:
                raise GitError([GitProblem("To", *problem)])
        for path in files:
            target = Path(work, path)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(app / path, target)
        who = (
            []
            if _git("config", "user.email")[0].stdout.strip()
            else ["-c", f"user.name={BOT[0]}", "-c", f"user.email={BOT[1]}"]
        )
        for args in (
            ("-C", work, "add", "-A"),
            ("-C", work, *who, "commit", "-q", "--allow-empty", "-m", message),
        ):
            _, problem = _git(*args)
            if problem:
                raise GitError([GitProblem("To", f"Git could not commit: {problem[0]}", "admin")])
        done, problem = _git(
            "-C", work, "push", "-q", "--", url, f"HEAD:refs/heads/{name}", seconds=LONG_SECONDS
        )
        if problem:
            if any(w in done.stderr for w in ("rejected", "fetch first", "non-fast-forward")):
                problem = (
                    f"Someone changed the branch '{name}' while the result was being pushed. Run the push again.",
                    "user",
                )
            raise GitError([GitProblem("To", *problem)])
        commit = _git("-C", work, "rev-parse", "HEAD")[0].stdout.strip()
    return Pushed(url, name, new, commit)


def _bad_address(where: str, url: str) -> GitProblem | None:
    if url.startswith(ADDRESS_STARTS) and " " not in url.strip():
        return None
    return GitProblem(
        where, "This is not a Git address. Use one like https://github.com/owner/repo.git.", "user"
    )


def same_repo(a: str, b: str) -> bool:
    def norm(u: str) -> str:
        return u.lower().rstrip("/").removesuffix(".git")

    return norm(a) == norm(b)


def _git(
    *args: str, seconds: int = SECONDS
) -> tuple[subprocess.CompletedProcess[str], tuple[str, str] | None]:
    """Runs git without ever stopping to ask for a password. Returns the result and (message, who fixes it)."""
    env = {
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "true",
        "SSH_ASKPASS": "true",
        "GCM_INTERACTIVE": "never",
    }
    try:
        done = subprocess.run(
            ["git", *args], capture_output=True, text=True, timeout=seconds, check=False,
            env={**os.environ, **env},
        )  # fmt: skip
    except FileNotFoundError:
        return subprocess.CompletedProcess(args, 1, "", ""), ("Git is not installed on the server.", "admin")
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 1, "", ""), (
            "The Git host did not answer in time. Check the address and the internet connection, then try again.",
            "user",
        )
    if done.returncode == 0:
        return done, None
    return done, _explain(done.stderr)


def _explain(error: str) -> tuple[str, str]:
    e = error.lower()
    if "repository not found" in e or "not found" in e or "does not appear to be a git repository" in e:
        return (
            "The repo was not found, or your Git login has no access to it. Check the address and your access.",
            "user",
        )
    if any(
        w in e
        for w in (
            "authentication failed",
            "could not read username",
            "permission denied",
            "403",
            "terminal prompts disabled",
        )
    ):
        return "Git did not accept your login for this repo. Sign in again or check your access.", "user"
    if any(
        w in e
        for w in ("could not resolve host", "unable to access", "connection timed out", "failed to connect")
    ):
        return "The Git host could not be reached. Check the address and the internet connection.", "user"
    if "not a valid" in e or "unsupported protocol" in e or "protocol" in e:
        return "This is not a valid Git address. Use one like https://github.com/owner/repo.git.", "user"
    return f"Git failed in a way the user can't fix: {error.strip()[-300:]}", "admin"
