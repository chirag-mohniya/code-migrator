"""The migration, from reading the repo to the final comparison.

original runs -> its behaviour is recorded -> plan -> translate and build -> compare -> repair

The user's one decision is starting the migration, with the estimated cost in front of them. Nothing is paid for before it.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any

from core import prompts
from core.compare import Outcome, Recorded, compare, record
from core.contracts import (
    Check,
    CodeMap,
    CommandResult,
    File,
    MigrationError,
    ModelProvider,
    ModelRequest,
    Module,
    Plan,
    RepoView,
    Sandbox,
    SandboxFactory,
    SourcePack,
    Step,
    TargetPack,
)  # fmt: skip
from core.ledger import Ledger, SpendLimitReached
from core.repo import find_secrets
from core.retrieve import Retriever

BUILD_REPAIRS = 4
BEHAVIOUR_ROUNDS = 3
MAX_AI_CHECKS = 30
MAX_MODULE_FILES = 12  # a module is written in one answer, which has a size limit
SHOWN_DIFFERENCES = 12


@dataclass
class Result:
    status: str = "failed"  # completed, paused_spend_limit, failed
    outcome: str = ""  # full or partial, once completed
    reason: str = ""
    plan: Plan | None = None
    plan_hash: str = ""
    decision: dict[str, Any] | None = None
    recorded: list[Recorded] = field(default_factory=list)
    outcomes: list[Outcome] = field(default_factory=list)
    files: list[File] = field(default_factory=list)
    build_repairs: dict[str, int] = field(default_factory=dict)
    behaviour_rounds: int = 0
    built: bool = False
    context: dict[str, dict[str, int]] = field(
        default_factory=dict
    )  # per module: pieces, chars sent, whole files


class Migration:
    def __init__(
        self,
        repo: RepoView,
        source: SourcePack,
        target: TargetPack,
        provider: ModelProvider,
        sandboxes: SandboxFactory,
        spend_limit: float,
        tell: Callable[[str, str], None],  # (kind, message)
        start_comment: str = "",
    ):
        self.started_on, self.start_comment = _now(), start_comment
        self.repo, self.source, self.target = repo, source, target
        self.sandboxes, self.tell = sandboxes, tell
        self.ledger = Ledger(provider, spend_limit)
        self.result = Result()
        self.system = prompts.system(
            source.label, target.label, source.behaviour_notes, target.guidance, target.path_rule(repo.name)
        )
        self.shared = ""
        self.unusable: list[Outcome] = []  # checks that could not be recorded
        self.new: dict[str, str] = {}  # the AI's files, current version

    def run(self) -> Result:
        r = self.result
        try:
            self._run()
        except SpendLimitReached as e:
            r.status, r.reason = "paused_spend_limit", str(e)
        except MigrationError as e:
            r.status, r.reason = "failed", str(e)
        if self.new:
            r.files = [*self.target.template(self.repo.name), *_files(self.new)]
        if r.recorded and not r.outcomes:
            r.outcomes = [
                Outcome(x.check.name, "not_tested", x.held_out, "the new application never ran")
                for x in r.recorded
            ]
        r.outcomes += self.unusable
        self.tell(
            "status",
            f"Finished: {r.status}{f' ({r.outcome})' if r.outcome else ''}{f'. {r.reason}' if r.reason else ''}",
        )
        return r

    def _run(self) -> None:
        if found := find_secrets(self.repo.files):
            raise MigrationError(
                "Possible secrets found, so nothing was sent to the AI: " + ", ".join(found[:10])
            )
        self.result.decision = {
            "gate": "start", "status": "approved", "comment": self.start_comment,
            "subject_hash": hashlib.sha256(json.dumps(self.repo.files, sort_keys=True).encode()).hexdigest(),
            "created_on": self.started_on, "decided_on": self.started_on,
        }  # fmt: skip
        self.tell("approval", "Migration started by the user")
        code_map = self.source.map_code(self.repo)
        self.retriever = Retriever(self.source.pieces(self.repo))
        self._record_original()
        plan = self._plan(code_map)
        self.result.plan = plan
        self.result.plan_hash = hashlib.sha256(json.dumps(asdict(plan), sort_keys=True).encode()).hexdigest()
        self._translate(plan, code_map)

    # ---------- the original ----------
    def _record_original(self) -> None:
        spec = self.source.run_spec(self.repo)
        self.tell("status", "Starting the original application in the sandbox")
        box = self.sandboxes.create(spec.image, spec.needs_database)
        try:
            box.put_files(_files(self.repo.files))
            _need(box.install(spec.install), "The original's libraries could not be installed")
            _need(box.start_app(spec), "The original application did not start")
            checks, api = self.source.discover_checks(box)
            self.tell("checks", f"{len(checks)} checks come from the API description")
            checks += self._ai_checks(api, {c.name for c in checks})
            self.tell("status", f"Recording {len(checks)} checks twice on the original")
            self.result.recorded, self.unusable = record(box, checks, self.source.normalise)
        finally:
            box.destroy()
        if not self.result.recorded:
            raise MigrationError(
                "No check could be recorded on the original, so a result could not be proven."
            )
        held = sum(x.held_out for x in self.result.recorded)
        self.tell(
            "checks", f"{len(self.result.recorded)} recorded and frozen, {held} of them held back from the AI"
        )

    def _ai_checks(self, api: str, taken: set[str]) -> list[Check]:
        answer = self._ask(
            "write checks", prompts.checks_prompt(_files(self.repo.files), api), prompts.CHECKS
        )
        if answer is None:
            self.tell(
                "warning",
                "The AI's checks could not be used. Continuing with the checks from the API description.",
            )
            return []
        checks = []
        for c in answer["checks"][:MAX_AI_CHECKS]:
            try:
                steps = [
                    Step(s["method"], s["path"], json.loads(s["body_json"]) if s["body_json"] else None,
                         {x["name"]: x["path"] for x in s["save"]})
                    for s in c["steps"]
                ]  # fmt: skip
            except ValueError:
                continue
            if steps and c["name"] not in taken and all(s.path.startswith("/") for s in steps):
                taken.add(c["name"])
                checks.append(Check(c["name"], steps))
        self.tell("checks", f"{len(checks)} more checks were written by the AI")
        return checks

    # ---------- plan ----------
    def _plan(self, code_map: CodeMap) -> Plan:
        problem = ""
        for _ in range(3):
            answer = self._ask(
                "plan", prompts.plan_prompt(_files(self.repo.files), code_map, problem), prompts.PLAN
            )
            if answer is None:
                problem = "it was incomplete"
                continue
            modules = [Module(m["name"], m["source_paths"], m["target_paths"]) for m in answer["modules"]]
            problem = self._plan_problem(modules, {x["path"] for x in answer["not_needed"]}, code_map)
            if not problem:
                skipped = [f"Not migrated: {x['path']}. {x['reason']}" for x in answer["not_needed"]]
                return Plan(self.repo.name, modules, answer["libraries"], answer["risks"] + skipped)
        raise MigrationError(f"The AI did not produce a usable plan: {problem}")

    def _plan_problem(self, modules: list[Module], skipped: set[str], code_map: CodeMap) -> str:
        code = {f.path for f in code_map.files}
        used = {p for m in modules for p in m.source_paths}
        targets = [p for m in modules for p in m.target_paths]
        if unknown := used - self.repo.files.keys():
            return f"these source files do not exist: {sorted(unknown)}"
        if missing := code - used - skipped:
            return f"these source files are in no module: {sorted(missing)}"
        if bad := [p for p in targets if not self.target.allows(self.repo.name, p)]:
            return f"these target paths are not allowed: {bad}. {self.target.path_rule(self.repo.name)}"
        if big := [m.name for m in modules if len(m.target_paths) > MAX_MODULE_FILES]:
            return f"these modules create more than {MAX_MODULE_FILES} files, so split them: {big}"
        if len(set(targets)) != len(targets):
            return "a target file is in two modules"
        if not modules or any(not m.target_paths for m in modules):
            return "every module needs at least one target file"
        return ""

    def estimate(self) -> tuple[float, float]:
        """A rough range for the whole job in USD, from the size of the code. Free: no AI is called."""
        p = self.ledger.provider.price
        code = sum(len(t) for t in self.repo.files.values()) / 3.5
        modules = max(2, len(self.repo.files) // 3)  # the real plan is not known yet
        fixed = (len(self.system) / 3.5 + 2000) * modules
        low = (fixed + 6 * code) * p.input + 4 * code * p.output
        high = (2 * fixed + 24 * code) * p.input + 11 * code * p.output
        return low / 1e6, high / 1e6

    # ---------- translate and build ----------
    def _translate(self, plan: Plan, code_map: CodeMap) -> None:
        template = self.target.template(self.repo.name)
        self.shared = prompts.shared_block(plan, template)
        build, spec = self.target.build_spec(), self.target.run_spec()
        self.tell("status", "Preparing the build sandbox")
        box = self.sandboxes.create(build.image, spec.needs_database)
        try:
            box.put_files(template)
            _need(box.install(build.install), "The target's libraries could not be installed")
            for number, module in enumerate(plan.modules, 1):
                self.tell("status", f"Translating {number} of {len(plan.modules)}: {module.name}")
                self._module(box, plan, module, code_map, build.compile)
            self._until_ok("package and start", plan, box, lambda: self._package(box))
            self.result.built = True
            self._compare(box, plan)
        finally:
            box.destroy()

    def _module(
        self, box: Sandbox, plan: Plan, module: Module, code_map: CodeMap, compile_command: str
    ) -> None:
        needed = code_map.needs(module.source_paths)
        # new files from the modules that hold what this one depends on
        done = {
            p for m in plan.modules if needed & set(m.source_paths) for p in m.target_paths
        } & self.new.keys()
        done |= {p for p in plan.modules[0].target_paths if p in self.new}  # shared classes
        related = self._related(module)
        whole = sum(len(self.repo.files[p]) for p in needed - set(module.source_paths))
        sent = sum(len(f.content) for f in related)
        self.result.context[module.name] = {
            "pieces": sum(f.content.count("\n\n\n") + 1 for f in related), "chars_sent": sent, "chars_whole_files": whole,
        }  # fmt: skip
        self.tell(
            "context",
            f"Related code for {module.name}: {sent:,} characters from {len(related)} files"
            f" (whole files would be {whole:,})",
        )
        prompt = prompts.translate_prompt(
            module.name,
            module.target_paths,
            [File(p, self.repo.files[p]) for p in module.source_paths],
            related,
            [File(p, self.new[p]) for p in sorted(done)],
        )

        def first_try() -> str:
            return self._write(
                box, f"translate: {module.name}", prompt, set(module.target_paths), complete=True
            )

        self._until_ok(module.name, plan, box, lambda: box.run(compile_command), first_try)

    def _related(self, module: Module) -> list[File]:
        """The pieces of other files this module uses, grouped by file in their original order."""
        chosen = set(self.retriever.context(module.source_paths))
        by_file: dict[str, list[str]] = {}
        for piece_id in self.retriever.order:
            piece = self.retriever.pieces[piece_id]
            if piece_id in chosen and piece.path not in module.source_paths:
                by_file.setdefault(piece.path, []).append(piece.text)
        return [File(path, "\n\n\n".join(texts)) for path, texts in sorted(by_file.items())]

    def _package(self, box: Sandbox) -> CommandResult:
        built = box.run(self.target.build_spec().package)
        return box.start_app(self.target.run_spec()) if built.ok else built

    def _until_ok(
        self,
        name: str,
        plan: Plan,
        box: Sandbox,
        build: Callable[[], CommandResult],
        write: Callable[[], str] | None = None,
    ) -> None:
        """Build, and let the AI repair it a limited number of times. An unusable answer uses up a try too."""
        problem = write() if write else ""
        for attempt in range(BUILD_REPAIRS + 1):
            waiting_for_code = bool(problem and write)
            if not waiting_for_code:
                done = build()
                if done.ok:
                    self.tell("built", f"{name}: works{f' after {attempt} repairs' if attempt else ''}")
                    return
                problem = done.log
            if attempt == BUILD_REPAIRS:
                break
            self.result.build_repairs[name] = attempt + 1
            self.tell(
                "repair",
                f"{name}: repair {attempt + 1} of {BUILD_REPAIRS}. {_first_line(self.target, problem)}",
            )
            if waiting_for_code:
                problem = write()
            else:
                errors = "\n".join(
                    f"{e.path}:{e.line} {e.message}" for e in self.target.parse_errors(problem)[:20]
                )
                prompt = prompts.repair_build_prompt(problem, errors, _files(self.new))
                self._write(box, f"repair build: {name}", prompt, plan.target_paths)
                write, problem = None, ""
        raise MigrationError(
            f"'{name}' still fails after {BUILD_REPAIRS} repairs. {_first_line(self.target, problem)}"
        )

    def _write(self, box: Sandbox, step: str, prompt: str, allowed: set[str], complete: bool = False) -> str:
        """Ask for files, check them, and only then save them. Returns the problem, or nothing."""
        answer = self._ask(step, prompt, prompts.FILES)
        if answer is None:
            return self.ledger.calls[-1].problem
        files = {f["path"]: f["content"] for f in answer["files"]}
        problem = ""
        if outside := files.keys() - allowed:
            problem = f"it wrote files that are not in the approved plan: {sorted(outside)}"
        elif complete and (missing := allowed - files.keys()):
            problem = f"these files are missing: {sorted(missing)}"
        elif secrets := find_secrets(files):
            problem = f"it contains something that looks like a secret: {secrets}"
        if problem:
            self.tell("warning", f"{step}: answer not used, {problem}")
            return problem
        self.new.update(files)
        box.put_files(_files(files))
        return ""

    # ---------- compare ----------
    def _compare(self, box: Sandbox, plan: Plan) -> None:
        r = self.result
        by_name = {x.check.name: x for x in r.recorded}
        r.outcomes = compare(box, r.recorded, self.source.normalise)
        self._say_score(r.outcomes)
        try:
            while r.behaviour_rounds < BEHAVIOUR_ROUNDS and (failed := _visible_failures(r.outcomes)):
                r.behaviour_rounds += 1
                self.tell(
                    "repair",
                    f"Behaviour repair {r.behaviour_rounds} of {BEHAVIOUR_ROUNDS}: {len(failed)} differences",
                )
                before = dict(self.new)
                shown = [
                    (by_name[o.name].check, by_name[o.name].expected, o.actual, o.reason)
                    for o in failed[:SHOWN_DIFFERENCES]
                ]
                prompt = prompts.repair_behaviour_prompt(shown, self._source_code(), _files(self.new))
                if self._write(box, f"repair behaviour {r.behaviour_rounds}", prompt, plan.target_paths):
                    continue
                try:
                    self._until_ok(
                        f"behaviour repair {r.behaviour_rounds}", plan, box, lambda: self._package(box)
                    )
                    outcomes = compare(box, r.recorded, self.source.normalise)
                except MigrationError as e:
                    if isinstance(e, SpendLimitReached):
                        self.new = before
                        raise
                    outcomes = None
                # judged only on the checks the AI may see; the held-back ones stay a fair test
                if outcomes is None or len(_visible_failures(outcomes)) >= len(failed):
                    self.tell("warning", "That repair did not help, so it was undone")
                    self._restore(box, before)
                else:
                    r.outcomes = outcomes
                    self._say_score(outcomes)
        except MigrationError as e:
            r.reason = f"Repairs stopped early. {e}"  # the app already works, so report what we have
        r.status = "completed"
        r.outcome = (
            "full" if all(o.result == "match" for o in r.outcomes) and not self.unusable else "partial"
        )

    def _restore(self, box: Sandbox, before: dict[str, str]) -> None:
        box.remove_files(sorted(self.new.keys() - before.keys()))
        self.new = before
        box.put_files(_files(before))

    def _source_code(self) -> list[File]:
        assert self.result.plan
        used = {p for m in self.result.plan.modules for p in m.source_paths}
        return [File(p, t) for p, t in self.repo.files.items() if p in used]

    def _say_score(self, outcomes: list[Outcome]) -> None:
        good = sum(o.result == "match" for o in outcomes)
        self.tell("compared", f"{good} of {len(outcomes)} checks match the original")

    def _ask(self, step: str, prompt: str, schema: dict[str, Any]) -> dict[str, Any] | None:
        answer = self.ledger.ask(ModelRequest(step, self.system, self.shared, prompt, schema))
        call = self.ledger.calls[-1]  # logged at once, so a stopped run still shows what it spent
        self.tell("cost", f"AI call '{step}': ${call.cost_usd:.3f}. Total so far: ${self.ledger.spent:.3f}")
        if answer.data is None:
            self.tell("warning", f"{step}: the AI's answer can't be used, {answer.problem}")
        return answer.data


def _visible_failures(outcomes: list[Outcome]) -> list[Outcome]:
    return [o for o in outcomes if o.result == "differs" and not o.held_out]


def _files(files: dict[str, str]) -> list[File]:
    return [File(p, t) for p, t in files.items()]


def _need(done: CommandResult, message: str) -> None:
    if not done.ok:
        raise MigrationError(f"{message}: {done.log.strip()[-600:]}")


def _first_line(target: TargetPack, problem: str) -> str:
    errors = target.parse_errors(problem)
    if errors:
        return f"{errors[0].path}:{errors[0].line} {errors[0].message}"[:300]
    lines = [x.strip() for x in problem.splitlines() if x.strip()]
    return next((x for x in lines if "error" in x.lower()), lines[-1] if lines else "")[:300]


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")
