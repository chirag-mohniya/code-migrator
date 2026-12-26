"""Checks that every connection a migration needs works, before anything is read, sent or spent."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from core.contracts import MigrationError


@dataclass
class Problem:
    name: str  # what is broken, for example "AI"
    message: str  # what is wrong and how to fix it


def preflight(checks: dict[str, Callable[[], None]]) -> list[Problem]:
    """Runs every check, so the user sees all problems at once. A check raises MigrationError when it fails."""
    problems = []
    for name, check in checks.items():
        try:
            check()
        except MigrationError as e:
            problems.append(Problem(name, str(e)))
        except Exception as e:  # noqa: BLE001  a broken check must stop the migration, not crash it
            problems.append(Problem(name, f"The check itself failed: {e}"))
    return problems
