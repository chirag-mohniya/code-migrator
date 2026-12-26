"""Source pack: Python with FastAPI."""

from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import PurePosixPath
from typing import Any

from core.contracts import (
    DB_HOST,
    DB_NAME,
    DB_PASSWORD,
    DB_USER,
    Check,
    CodeMap,
    MigrationError,
    Piece,
    RepoView,
    Response,
    RunningApp,
    RunSpec,
    SourceFile,
    Step,
)  # fmt: skip


class PythonFastAPI:
    id = "python-fastapi"
    label = "Python, FastAPI"
    loose_rule = (
        "For 422 validation errors we compare the status and which fields failed (`loc`). The wording and error "
        "codes come from Pydantic, so they are not compared."
    )
    behaviour_notes = """\
Behaviour FastAPI and Pydantic v2 add without the code saying so. The new application must do the same:
- HTTPException(status, text) answers with the body {"detail": text}.
- Invalid input answers 422 with {"detail": [{"type": ..., "loc": [...], "msg": ...}]}, one item per failed field.
  `loc` starts with "body", "query" or "path", then the field name: ["body", "email"], ["query", "page"],
  ["path", "room_id"]. An empty JSON object lists every missing required field. All failures in the path, query and
  body are listed together. Validation happens before any lookup, so a bad body on an unknown id is 422, not 404.
- A path or query value of the wrong type (such as /items/abc for an int) is 422, not 400 or 404.
- Pydantic accepts a number written as a string ("3" for an int) and a whole float (3.0) for an int, but refuses 3.5.
  It does not turn a number into a str: that is 422.
- Unknown fields in the body are ignored.
- Decimal is written in JSON as a string with its scale kept: "120.00". Input may be a number or a string.
- A date is "2026-01-31". A timezone-aware datetime in UTC ends with "Z".
- Every field of a response model is present, with null when it has no value.
- An unknown URL answers 404 {"detail": "Not Found"}; a wrong method answers 405 {"detail": "Method Not Allowed"}.
- An address with an extra slash at the end answers 307 and redirects to the one without it.
- Status 204 has no body."""

    def detect(self, repo: RepoView) -> float:
        text = "\n".join(
            t for p, t in repo.files.items() if p.endswith(("requirements.txt", "pyproject.toml"))
        )
        return (0.4 if re.search(r"\bfastapi\b", text, re.IGNORECASE) else 0) + (
            0.6 if _find_app(repo) else 0
        )

    def map_code(self, repo: RepoView) -> CodeMap:
        code = {p: t for p, t in repo.files.items() if p.endswith(".py")}
        names = {_module_name(p): p for p in code}
        files, libraries = [], set()
        for path, text in code.items():
            tree = _parse(path, text)
            imports: set[str] = set()
            for wanted in _imports(tree, path):
                hit = next((names[n] for n in wanted if n in names), None)
                if hit:
                    imports.add(hit)
                elif (top := wanted[-1].split(".")[0]) not in sys.stdlib_module_names:
                    libraries.add(top)
            symbols = tuple(
                n.name
                for n in tree.body
                if isinstance(n, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
            )
            files.append(SourceFile(path, text.count("\n") + 1, tuple(sorted(imports - {path})), symbols))
        local = {n.split(".")[0] for n in names}
        return CodeMap(tuple(files), tuple(sorted(libraries - local)))

    def pieces(self, repo: RepoView) -> list[Piece]:
        """Splits code into top-level functions, classes and values, and finds what each one uses by name."""
        code = {p: t for p, t in repo.files.items() if p.endswith(".py")}
        modules = {_module_name(p): p for p in code}
        trees = {p: _parse(p, t) for p, t in code.items()}
        top = {p: _top_names(tree) for p, tree in trees.items()}
        out = []
        for path, tree in trees.items():
            names, aliases = _import_table(tree, path, modules, top)  # name -> piece id; alias -> module path
            local = {n: f"{path}::{n}" for n in top[path]}
            groups: dict[str, list[ast.stmt]] = {}
            for node in tree.body:
                if isinstance(node, ast.Import | ast.ImportFrom):
                    continue
                groups.setdefault(_node_name(node) or "<module>", []).append(node)
            for name, nodes in groups.items():
                refs: list[str] = []
                for node in nodes:
                    for sub in ast.walk(node):
                        hit = None
                        if isinstance(sub, ast.Name):
                            hit = names.get(sub.id) or (local.get(sub.id) if sub.id != name else None)
                        elif isinstance(sub, ast.Attribute) and isinstance(sub.value, ast.Name):
                            module = aliases.get(sub.value.id)
                            if module and sub.attr in top[module]:
                                hit = f"{module}::{sub.attr}"
                        if hit and hit not in refs:
                            refs.append(hit)
                text = "\n".join(_source(code[path], n) for n in nodes)
                out.append(Piece(f"{path}::{name}", path, name, text, tuple(refs)))
        return out

    def run_spec(self, repo: RepoView) -> RunSpec:
        app = _find_app(repo)
        if app is None:
            raise MigrationError("No FastAPI application was found.")
        if "requirements.txt" not in repo.files:
            raise MigrationError("This version needs a requirements.txt in the top folder of the repo.")
        needs = repo.files["requirements.txt"].lower()
        driver = "postgresql+psycopg" if re.search(r"^psycopg\b(?!2)", needs, re.MULTILINE) else "postgresql"
        database = "psycopg" in needs or "asyncpg" in needs
        env = {"PYTHONPATH": "/work/.libs:/work", "PYTHONDONTWRITEBYTECODE": "1"}
        if database:
            env["DATABASE_URL"] = f"{driver}://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:5432/{DB_NAME}"
        return RunSpec(
            image="python:3.13-slim",
            install="pip install --no-cache-dir --disable-pip-version-check -q --target /work/.libs -r requirements.txt",
            start=f"python -m uvicorn {app} --host 0.0.0.0 --port 8000",
            port=8000,
            ready_path="/openapi.json",
            env=env,
            needs_database=database,
        )

    def discover_checks(self, app: RunningApp) -> tuple[list[Check], str]:
        """Checks that follow from the API description alone. The AI adds the ones that need meaning."""
        answer = app.request([Step("GET", "/openapi.json")])[0]
        if answer.status != 200 or not isinstance(answer.body, dict):
            raise MigrationError("The application has no readable API description at /openapi.json.")
        checks = [Check("unknown address", [Step("GET", "/no-such-address")])]
        for path, methods in sorted(answer.body.get("paths", {}).items()):
            for method, op in sorted(methods.items()):
                if method in {"get", "post", "put", "patch", "delete"}:
                    checks += _checks_for(method.upper(), path, op)
        return checks, _describe(answer.body)

    def normalise(self, r: Response) -> Response:
        detail = r.body.get("detail") if isinstance(r.body, dict) else None
        if r.status != 422 or not isinstance(detail, list):
            return r
        fields = sorted((d.get("loc") if isinstance(d, dict) else d for d in detail), key=str)
        return Response(r.status, r.kind, {"detail": [{"loc": loc} for loc in fields]})


def _parse(path: str, text: str) -> ast.Module:
    try:
        return ast.parse(text)
    except SyntaxError as e:
        raise MigrationError(f"{path} can't be read as Python: {e.msg} on line {e.lineno}.") from None


def _node_name(node: ast.stmt) -> str | None:
    if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
        return node.name
    target = (
        node.targets[0]
        if isinstance(node, ast.Assign) and len(node.targets) == 1
        else getattr(node, "target", None)
    )
    if isinstance(node, ast.Assign | ast.AnnAssign) and isinstance(target, ast.Name):
        return target.id
    return None


def _top_names(tree: ast.Module) -> set[str]:
    return {n for n in map(_node_name, tree.body) if n} | {"<module>"}


def _source(text: str, node: ast.stmt) -> str:
    lines = text.splitlines()
    first = min([node.lineno, *(d.lineno for d in getattr(node, "decorator_list", []))])
    return "\n".join(lines[first - 1 : node.end_lineno])


def _import_table(
    tree: ast.Module, path: str, modules: dict[str, str], top: dict[str, set[str]]
) -> tuple[dict[str, str], dict[str, str]]:
    """Local names that point at a piece of another file, and local names that point at another file."""
    names: dict[str, str] = {}
    aliases: dict[str, str] = {}
    package = _module_name(path).split(".")
    if not path.endswith("__init__.py"):
        package = package[:-1]
    for node in tree.body:
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name in modules:
                    aliases[a.asname or a.name.split(".")[0]] = modules[a.name]
        elif isinstance(node, ast.ImportFrom):
            base = package[: len(package) - node.level + 1] if node.level else []
            source = ".".join([*base, *([node.module] if node.module else [])])
            for a in node.names:
                local = a.asname or a.name
                if f"{source}.{a.name}" in modules:
                    aliases[local] = modules[f"{source}.{a.name}"]
                elif source in modules and a.name in top[modules[source]]:
                    names[local] = f"{modules[source]}::{a.name}"
    return names, aliases


def _module_name(path: str) -> str:
    parts = PurePosixPath(path).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def _imports(tree: ast.Module, path: str) -> list[list[str]]:
    """Each import as module names to try, most specific first."""
    out = []
    package = _module_name(path).split(".")
    if not path.endswith("__init__.py"):
        package = package[:-1]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out += [[a.name] for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = package[: len(package) - node.level + 1] if node.level else []
            name = ".".join([*base, *([node.module] if node.module else [])])
            out += [[f"{name}.{a.name}", name] for a in node.names]
    return out


def _find_app(repo: RepoView) -> str | None:
    for path, text in repo.files.items():
        if path.endswith(".py") and "FastAPI(" in text:
            for node in _parse(path, text).body:
                call = getattr(node, "value", None)
                if (
                    isinstance(node, ast.Assign)
                    and isinstance(call, ast.Call)
                    and isinstance(node.targets[0], ast.Name)
                    and (getattr(call.func, "id", None) or getattr(call.func, "attr", None)) == "FastAPI"
                ):
                    return f"{_module_name(path)}:{node.targets[0].id}"
    return None


def _checks_for(method: str, path: str, op: dict[str, Any]) -> list[Check]:
    name, params = f"{method} {path}", op.get("parameters", [])
    has_body, in_path = "requestBody" in op, [p for p in params if p["in"] == "path"]
    known = re.sub(r"\{\w+\}", "1", path)
    checks = []
    if has_body:
        checks.append(Check(f"{name}: empty body", [Step(method, known, {})]))
        checks.append(Check(f"{name}: body is a list", [Step(method, known, [])]))
    else:
        checks.append(Check(f"{name}: no data yet" if in_path else f"{name}: plain", [Step(method, known)]))
    if any(_type(p) == "integer" for p in in_path):
        checks.append(
            Check(
                f"{name}: id is not a number",
                [Step(method, re.sub(r"\{\w+\}", "abc", path), {} if has_body else None)],
            )
        )
    for p in params:
        if p["in"] == "query" and _type(p) in {"integer", "number"}:
            checks.append(
                Check(f"{name}: {p['name']} is not a number", [Step(method, f"{known}?{p['name']}=abc")])
            )
            low = _schema(p).get("minimum")
            if low is not None:
                checks.append(
                    Check(
                        f"{name}: {p['name']} too small",
                        [Step(method, f"{known}?{p['name']}={int(low) - 1}")],
                    )
                )
    return checks


def _schema(p: dict[str, Any]) -> dict[str, Any]:
    schema = p.get("schema", {})
    return next((s for s in schema.get("anyOf", []) if s.get("type") != "null"), schema)


def _type(p: dict[str, Any]) -> str:
    return _schema(p).get("type", "")


def _describe(openapi: dict[str, Any]) -> str:
    return json.dumps(
        {"paths": openapi.get("paths"), "schemas": openapi.get("components", {}).get("schemas")},
        separators=(",", ":"),
    )
