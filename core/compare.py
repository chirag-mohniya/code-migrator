"""Record what the original does, then compare the new app against that recording."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from core.contracts import Check, Response, RunningApp

Normalise = Callable[[Response], Response]
TIMESTAMP = re.compile(r"^(\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d)(\.\d+)?(.*)$")
HELD_OUT_SHARE = 0.2


@dataclass(frozen=True)
class Recorded:
    check: Check
    expected: list[Response]
    changing: frozenset[str]  # places whose value differs on every run, such as times
    held_out: bool = False


@dataclass(frozen=True)
class Outcome:
    name: str
    result: str  # match, differs, not_tested
    held_out: bool
    reason: str = ""
    actual: list[Response] | None = None


def record(app, checks: list[Check], normalise: Normalise) -> tuple[list[Recorded], list[Outcome]]:
    """Run each check twice from the same data. Returns usable recordings, and the rest with a reason."""
    first = [_run(app, c, normalise) for c in checks]
    second = [_run(app, c, normalise) for c in checks]
    good, unusable = [], []
    for check, a, b in zip(checks, first, second, strict=True):
        reason, changing = "", frozenset()
        if any(r.status == 0 for r in a + b):
            reason = "a request could not be sent or got no answer"
        elif any(r.status >= 500 for r in a + b):
            reason = "the original application crashes on this request"
        else:
            changing = frozenset(d.where for d in differences(a, b, frozenset()))
            if any(not _same_shape(a, b, where) for where in changing):
                reason = "the original gives a different answer each time"
        if reason:
            unusable.append(Outcome(check.name, "not_tested", False, reason))
        else:
            good.append(Recorded(check, a, changing))
    return _hold_out(good), unusable


def compare(app, recorded: list[Recorded], normalise: Normalise) -> list[Outcome]:
    outcomes = []
    for r in recorded:
        actual = _run(app, r.check, normalise)
        found = differences(r.expected, actual, r.changing)
        reason = "; ".join(f"{d.where}: expected {d.expected}, got {d.actual}" for d in found[:3])
        outcomes.append(Outcome(r.check.name, "differs" if found else "match", r.held_out, reason, actual))
    return outcomes


def _run(app: RunningApp, check: Check, normalise: Normalise) -> list[Response]:
    app.reset_data()  # every check starts from the same data, so one failure can't spoil the next
    return [normalise(r) for r in app.request(check.steps)]


def _hold_out(recorded: list[Recorded]) -> list[Recorded]:
    """Pick the held-back checks by a hash of the name: stable, and nobody chooses them."""
    order = sorted(recorded, key=lambda r: hashlib.sha256(r.check.name.encode()).digest())
    chosen = {r.check.name for r in order[: round(len(order) * HELD_OUT_SHARE)]}
    return [Recorded(r.check, r.expected, r.changing, r.check.name in chosen) for r in recorded]


# ---------- comparing answers ----------
@dataclass(frozen=True)
class Difference:
    where: str
    expected: str
    actual: str


def differences(
    expected: list[Response], actual: list[Response], changing: frozenset[str]
) -> list[Difference]:
    out: list[Difference] = []
    ids: dict[Any, Any] = {}  # original id -> new id, one to one within a check
    for number, (e, a) in enumerate(zip(expected, actual, strict=True), 1):
        at = f"step {number}"
        if e.status != a.status:
            out.append(Difference(f"{at} status", str(e.status), str(a.status)))
            continue  # the bodies can't be expected to agree
        if e.kind != a.kind and not (e.body is None and a.body is None):  # no body, so its type means nothing
            out.append(Difference(f"{at} content type", e.kind, a.kind))
        _walk(e.body, a.body, f"{at} body", "", changing, ids, out)
    return out


def _walk(
    e: Any, a: Any, at: str, key: str, changing: frozenset[str], ids: dict, out: list[Difference]
) -> None:
    def differ() -> None:
        out.append(Difference(at, _short(e), _short(a)))

    if isinstance(e, dict) and isinstance(a, dict):
        for name in sorted(e.keys() | a.keys()):
            where = f"{at}.{name}"
            if name not in a:
                out.append(Difference(where, _short(e[name]), "nothing"))
            elif name not in e:
                out.append(Difference(where, "nothing", _short(a[name])))
            else:
                _walk(e[name], a[name], where, name, changing, ids, out)
    elif isinstance(e, list) and isinstance(a, list):
        if len(e) != len(a):
            out.append(Difference(at, f"{len(e)} items", f"{len(a)} items"))
        else:
            for i, (x, y) in enumerate(zip(e, a, strict=True)):
                _walk(x, y, f"{at}[{i}]", key, changing, ids, out)
    elif at in changing:
        if _form(e) != _form(a):
            differ()
    elif _is_id(key) and type(e) is type(a) and isinstance(e, int | str):
        # ids may be numbered differently, but the same original id must always be the same new id
        if ids.setdefault(("e", e), a) != a or ids.setdefault(("a", a), e) != e:
            differ()
    elif isinstance(e, bool) != isinstance(a, bool) or e != a:
        differ()


def _is_id(key: str) -> bool:
    return key == "id" or key.endswith(("_id", "Id"))


def _form(value: Any) -> str:
    """The form of a changing value: its type, and for times whether they are written the same way."""
    if isinstance(value, str) and (m := TIMESTAMP.match(value)):
        return "time" + value[10] + m[3]
    return type(value).__name__


def _same_shape(a: list[Response], b: list[Response], where: str) -> bool:
    """True when only the value changed, not the status, the fields or the number of items."""
    return not any(d.where == where for d in differences(a, b, frozenset({where}))) and " body" in where


def _short(value: Any) -> str:
    text = repr(value)
    return text if len(text) <= 120 else text[:117] + "..."
