"""The shapes and interfaces every part agrees on. No language or AI provider is named in core/."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


class MigrationError(Exception):
    """A problem the user can understand and act on."""


# ---------- code ----------
@dataclass(frozen=True)
class File:
    path: str
    content: str


@dataclass(frozen=True)
class RepoView:
    """The text files of a repo, read once. Nothing here can write to it."""

    name: str
    files: dict[str, str]


@dataclass(frozen=True)
class Piece:
    """One function, class or top-level value: the unit that retrieval finds."""

    id: str  # "path::name"
    path: str
    name: str
    text: str
    refs: tuple[str, ...]  # ids of the pieces it uses by name


@dataclass(frozen=True)
class SourceFile:
    path: str
    lines: int
    imports: tuple[str, ...]  # other files in the same repo
    symbols: tuple[str, ...]


@dataclass(frozen=True)
class CodeMap:
    files: tuple[SourceFile, ...]
    libraries: tuple[str, ...]

    def needs(self, paths: list[str]) -> set[str]:
        """Every file these files depend on, directly or through others."""
        imports = {f.path: f.imports for f in self.files}
        seen: set[str] = set()
        todo = list(paths)
        while todo:
            for path in imports.get(todo.pop(), ()):
                if path not in seen:
                    seen.add(path)
                    todo.append(path)
        return seen - set(paths)


# ---------- plan ----------
@dataclass(frozen=True)
class Module:
    name: str
    source_paths: list[str]
    target_paths: list[str]


@dataclass(frozen=True)
class Plan:
    app_name: str
    modules: list[Module]
    libraries: list[dict[str, str]]  # {"from": ..., "to": ...}
    risks: list[str]

    @property
    def target_paths(self) -> set[str]:
        return {p for m in self.modules for p in m.target_paths}


# ---------- running and building ----------
# A throwaway database that exists only inside the sandbox, so these are not secrets.
DB_HOST, DB_NAME, DB_USER, DB_PASSWORD = "db", "app", "app", "app"


@dataclass(frozen=True)
class RunSpec:
    image: str
    start: str
    port: int
    ready_path: str
    install: str = ""  # runs with the package proxy; `start` never does
    env: dict[str, str] = field(default_factory=dict)
    needs_database: bool = False


@dataclass(frozen=True)
class BuildSpec:
    image: str
    install: str  # downloads libraries using only our template, before any AI code exists
    compile: str  # no network
    package: str  # no network


@dataclass(frozen=True)
class BuildError:
    path: str
    line: int
    message: str


@dataclass(frozen=True)
class CommandResult:
    ok: bool
    log: str


# ---------- behaviour checks ----------
@dataclass(frozen=True)
class Step:
    """One request. `save` keeps a value from the answer; later steps use it as {{name}}."""

    method: str
    path: str
    body: Any = None
    save: dict[str, str] = field(default_factory=dict)  # {"room": "id"}


@dataclass(frozen=True)
class Check:
    name: str
    steps: list[Step]


@dataclass(frozen=True)
class Response:
    status: int  # 0 means no answer
    kind: str  # content type without parameters
    body: Any


class RunningApp(Protocol):
    def request(self, steps: list[Step]) -> list[Response]: ...


class Sandbox(Protocol):
    def put_files(self, files: list[File]) -> None: ...
    def remove_files(self, paths: list[str]) -> None: ...
    def install(self, command: str) -> CommandResult: ...
    def run(self, command: str) -> CommandResult: ...
    def start_app(self, spec: RunSpec) -> CommandResult: ...
    def stop_app(self) -> None: ...
    def reset_data(self) -> None: ...
    def request(self, steps: list[Step]) -> list[Response]: ...
    def destroy(self) -> None: ...


class SandboxFactory(Protocol):
    def create(self, image: str, database: bool = False) -> Sandbox: ...


# ---------- language packs ----------
class SourcePack(Protocol):
    id: str
    label: str
    behaviour_notes: str  # what the original framework does without the code saying so
    loose_rule: str  # what `normalise` ignores, printed in the report

    def detect(self, repo: RepoView) -> float: ...
    def map_code(self, repo: RepoView) -> CodeMap: ...
    def pieces(self, repo: RepoView) -> list[Piece]: ...
    def run_spec(self, repo: RepoView) -> RunSpec: ...
    def discover_checks(self, app: RunningApp) -> tuple[list[Check], str]: ...  # checks, API description
    def normalise(self, response: Response) -> Response: ...


class TargetPack(Protocol):
    id: str
    label: str
    formats: frozenset[str]
    guidance: str

    def template(self, app_name: str) -> list[File]: ...
    def path_rule(self, app_name: str) -> str: ...  # told to the AI
    def allows(self, app_name: str, path: str) -> bool: ...  # enforced on what it returns
    def build_spec(self) -> BuildSpec: ...
    def run_spec(self) -> RunSpec: ...
    def parse_errors(self, log: str) -> list[BuildError]: ...


# ---------- AI ----------
@dataclass(frozen=True)
class Price:
    """USD per million tokens."""

    input: float
    output: float
    cache_read: float
    cache_write: float


@dataclass(frozen=True)
class ModelRequest:
    step: str
    system: str
    shared: str  # the same for the whole migration, so providers can cache it
    prompt: str
    schema: dict[str, Any]
    max_tokens: int = 32_000


@dataclass(frozen=True)
class Usage:
    input: int = 0
    output: int = 0
    cache_read: int = 0
    cache_write: int = 0

    def cost(self, p: Price) -> float:
        return (
            self.input * p.input
            + self.output * p.output
            + self.cache_read * p.cache_read
            + self.cache_write * p.cache_write
        ) / 1_000_000


@dataclass(frozen=True)
class ModelResult:
    data: dict[str, Any] | None  # None when the answer can't be used
    problem: str  # why, in plain words
    usage: Usage


class ModelProvider(Protocol):
    name: str  # who receives the code
    model: str
    price: Price

    def generate(self, request: ModelRequest) -> ModelResult: ...
