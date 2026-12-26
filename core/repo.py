"""Read a repo safely, and look for secrets before anything is sent to an AI provider."""

from __future__ import annotations

import os
import re
from pathlib import Path

from core.contracts import MigrationError, RepoView

SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    "dist",
    "build",
    "target",
    ".idea",
    ".vscode",
}
MAX_FILE_BYTES = 200_000

SECRETS = {
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "cloud access key": re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    "Git token": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_\w{30,}|glpat-[\w-]{20,})"),
    "AI key": re.compile(r"\bsk-[A-Za-z0-9_-]{24,}"),
    "hard-coded secret": re.compile(
        r"""(?i)\b\w*(?:password|secret|api_?key|token)\w*["']?\s*[:=]\s*["'](?!.*(?:example|change|your|test|\$\{|\{\{))[^"'\s]{12,}["']"""
    ),
}


def read_repo(root: Path, max_lines: int = 5000) -> RepoView:
    root = root.resolve()
    if not root.is_dir():
        raise MigrationError(f"{root} is not a folder.")
    files: dict[str, str] = {}
    for folder, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not Path(folder, d).is_symlink())
        for name in sorted(names):
            path = Path(folder, name)
            # links could point outside the repo; .env files hold real credentials
            if (
                path.is_symlink()
                or name == ".env"
                or name.startswith(".env.")
                or path.stat().st_size > MAX_FILE_BYTES
            ):
                continue
            try:
                text = path.read_text("utf-8")
            except UnicodeDecodeError:
                continue  # not text
            if "\0" not in text:
                files[path.relative_to(root).as_posix()] = text
    lines = sum(t.count("\n") + 1 for t in files.values())
    if not files:
        raise MigrationError("No readable files were found in this repo.")
    if lines > max_lines:
        raise MigrationError(f"This repo has {lines} lines. The limit is {max_lines}.")
    return RepoView(root.name, files)


def find_secrets(files: dict[str, str]) -> list[str]:
    """Where a secret seems to be. The value itself is never returned."""
    return [
        f"{path}:{number} ({kind})"
        for path, text in files.items()
        for number, line in enumerate(text.splitlines(), 1)
        for kind, pattern in SECRETS.items()
        if pattern.search(line)
    ]
