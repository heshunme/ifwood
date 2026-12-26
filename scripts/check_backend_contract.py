"""Validate the trial package and result envelopes; never run a solver or verify a proof."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Text = Annotated[str, Field(min_length=1)]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Count = Annotated[int, Field(ge=0)]
Status = Literal["answered", "no_models", "incomplete", "unsupported", "invalid_input", "error"]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Observation(Record):
    at: Literal["static", "initial", "final"]
    expr: Text


class ActionCall(Record):
    action: Text
    args: list[str]


class Question(Record):
    id: Text
    mode: Literal["consistent", "possible", "necessary", "reachable", "trace_valid"]
    expr: Text | None
    given: list[Observation]
    at_step: Count | None
    within_steps: Count | None
    trace: list[ActionCall] | None

    @model_validator(mode="after")
    def shape(self) -> Self:
        if (self.mode in {"possible", "necessary", "reachable"}) != (self.expr is not None):
            raise ValueError("Only proposition questions have expr")
        if (self.mode == "reachable") != (self.within_steps is not None):
            raise ValueError("reachable requires within_steps, and only reachable accepts it")
        if (self.mode == "trace_valid") != (self.trace is not None):
            raise ValueError("trace_valid requires a trace, including an explicit empty trace")
        if self.at_step is not None and self.mode not in {"possible", "necessary"}:
            raise ValueError("at_step is only for possible/necessary")
        if self.mode in {"consistent", "reachable"} and any(
            obs.at == "final" for obs in self.given
        ):
            raise ValueError("This slice permits only static/initial givens for these modes")
        return self


class Bounds(Record):
    objects: dict[str, Count]


class World(Record):
    # These are semantic fixture records, not an implemented author-language AST.
    # Hashes lock their content; the adapter must type-check and translate them later.
    entries: list[dict[str, Any]]
    scene: dict[str, Any] | None
    modules: list[dict[str, Any]]


class TrialInput(Record):
    format: Literal["pcw-backend-input-v1"]
    case: Text
    features: list[Text]
    world: World
    bounds: Bounds
    questions: list[Question] = Field(min_length=1)

    @model_validator(mode="after")
    def question_ids(self) -> Self:
        unique([q.id for q in self.questions], "question IDs")
        unique(self.features, "features")
        for q in self.questions:
            if self.world.scene is None:
                if q.at_step is not None or q.within_steps is not None or q.trace is not None:
                    raise ValueError("Temporal question requires an explicit scene")
                if any(obs.at != "static" for obs in q.given):
                    raise ValueError("Static question requires static assumptions")
            elif q.mode in {"possible", "necessary"} and q.at_step is None:
                raise ValueError("Dynamic proposition question requires an explicit at_step")
        return self


class Outcome(Record):
    status: Status
    answer: bool | None
    satisfiable: bool | None
    diagnostic: Text | None

    @model_validator(mode="after")
    def consistent_fields(self) -> Self:
        if self.status == "answered":
            if self.answer is None or self.satisfiable is None or self.diagnostic is not None:
                raise ValueError("An answer requires a Boolean answer and context status")
        elif self.status == "no_models":
            if self.answer is not None or self.satisfiable is not False or self.diagnostic is None:
                raise ValueError("No models must not produce a vacuous Boolean answer")
        elif self.answer is not None or self.satisfiable is not None or self.diagnostic is None:
            raise ValueError("Unfinished/unsupported/invalid/error outcomes carry no verdict")
        return self


class Expected(Record):
    case: Text
    question: Text
    outcome: Outcome
    rationale: Text


class Expectations(Record):
    format: Literal["pcw-backend-expectations-v1"]
    provenance: Literal["design-expectations-not-measurements"]
    items: list[Expected]


class Case(Record):
    id: Text
    title: Text
    group: Literal["core", "extension", "boundary"]
    input: Text
    input_sha256: Digest


class Comparison(Record):
    title: Text
    before: Text
    after: Text
    questions: list[Text] = Field(min_length=1)
    change: Text


class Suite(Record):
    format: Literal["pcw-backend-suite-v1"]
    status: Literal["prepared-not-run"]
    semantics: Text
    semantics_sha256: Digest
    expectations: Text
    expectations_sha256: Digest
    cases: list[Case] = Field(min_length=1)
    comparisons: list[Comparison]


class Artifact(Record):
    role: Literal[
        "base_witness", "witness", "counterexample", "exclusion", "diagnostic",
        "translated_input", "run_log", "verification_report",
    ]
    path: Text
    sha256: Digest
    assurance: Literal["unverified", "replayable", "independently_checked"]
    verifier: Text | None

    @model_validator(mode="after")
    def assurance_claim(self) -> Self:
        if self.assurance == "independently_checked" and self.verifier is None:
            raise ValueError("Independent verification requires a named, versioned verifier")
        return self


class Result(Record):
    case: Text
    question: Text
    input_sha256: Digest
    outcome: Outcome
    elapsed_ms: Count
    peak_memory_kib: Count | None
    evidence: list[Artifact]


class IntegerValue(Record):
    args: list[str]
    value: int


class Valuation(Record):
    relations: dict[str, list[list[str]]]
    integers: dict[str, list[IntegerValue]]


class Witness(Record):
    format: Literal["pcw-backend-witness-v1"]
    input_sha256: Digest
    question: Text
    domains: dict[str, list[Text]]
    static: Valuation
    states: list[Valuation]
    actions: list[ActionCall]


class Run(Record):
    format: Literal["pcw-backend-results-v1"]
    suite_sha256: Digest
    backend: Text
    backend_version: Text
    adapter_revision: Text
    encoding_revision: Text
    translation: Literal["deterministic", "manual", "model_assisted"]
    command: list[Text] = Field(min_length=1)
    environment: Text
    # Runtime quotas are not semantic bounds and are not fixed by this package.
    wall_seconds_per_question: Annotated[int, Field(gt=0)]
    memory_mib: Annotated[int, Field(gt=0)]
    selection: list[Text] = Field(min_length=1)
    results: list[Result]


def unique(values: list, label: str) -> None:
    if len(values) != len(set(values)):
        raise ValueError(f"Duplicate {label}")


def canonical_hash(value: Any) -> str:
    data = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def read_json(path: Path) -> Any:
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f"Duplicate JSON key: {key}")
            result[key] = value
        return result

    def constant(value):
        raise ValueError(f"Invalid JSON constant: {value}")

    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=pairs, parse_constant=constant)


def contained(root: Path, name: str) -> Path:
    path = (root / name).resolve()
    if Path(name).is_absolute() or not path.is_relative_to(root.resolve()):
        raise ValueError(f"Path escapes package: {name}")
    return path


def check_question_outcome(q: Question, outcome: Outcome) -> None:
    if outcome.status == "answered":
        if q.mode in {"consistent", "trace_valid"}:
            if outcome.answer != outcome.satisfiable:
                raise ValueError("Existence verdict must agree with satisfiable")
        elif outcome.satisfiable is not True:
            raise ValueError("Proposition answers require a nonempty context")
    if outcome.status == "no_models" and q.mode in {"consistent", "trace_valid"}:
        raise ValueError("Existence questions answer false for an empty context")


def evidence_roles(q: Question, outcome: Outcome) -> set[str]:
    if outcome.status == "no_models":
        return {"exclusion"}
    if outcome.status != "answered":
        return {"diagnostic"}
    if q.mode in {"consistent", "trace_valid"}:
        return {"witness"} if outcome.answer else {"exclusion"}
    if q.mode == "necessary":
        return {"base_witness", "exclusion"} if outcome.answer else {"counterexample"}
    return {"witness"} if outcome.answer else {"base_witness", "exclusion"}


def check_witness_envelope(inp: TrialInput, q: Question, result: Result, path: Path) -> None:
    witness = Witness.model_validate(read_json(path))
    if witness.input_sha256 != result.input_sha256 or witness.question != q.id:
        raise ValueError("Witness is bound to a different input/question")
    if witness.domains.keys() != inp.bounds.objects.keys():
        raise ValueError("Witness domain types differ from object bounds")
    for name, members in witness.domains.items():
        unique(members, "witness objects")
        if len(members) > inp.bounds.objects[name]:
            raise ValueError("Witness exceeds object bound")
    if inp.world.scene is None:
        if witness.states or witness.actions:
            raise ValueError("Static witness cannot contain a history")
    else:
        if len(witness.states) != len(witness.actions) + 1:
            raise ValueError("History requires one more state than actions")
        if q.at_step is not None and len(witness.actions) != q.at_step:
            raise ValueError("Witness must reach the exact queried step")
        if q.within_steps is not None and len(witness.actions) > q.within_steps:
            raise ValueError("Witness exceeds history bound")
        if q.trace is not None and witness.actions != q.trace:
            raise ValueError("Witness changed the recorded actions")
        if q.mode == "consistent" and witness.actions:
            raise ValueError("Consistency witness contains just an initial state")


def load_suite(root: Path) -> tuple[Suite, dict[str, TrialInput], Expectations]:
    suite = Suite.model_validate(read_json(root / "suite.json"))
    unique([c.id for c in suite.cases], "case IDs")
    unique([c.input for c in suite.cases], "input paths")
    semantics = contained(root, suite.semantics).read_bytes()
    if hashlib.sha256(semantics).hexdigest() != suite.semantics_sha256:
        raise ValueError("Semantic contract hash mismatch")
    raw_expected = read_json(contained(root, suite.expectations))
    if canonical_hash(raw_expected) != suite.expectations_sha256:
        raise ValueError("Expectations hash mismatch")
    expected = Expectations.model_validate(raw_expected)
    inputs = {}
    questions = {}
    for case in suite.cases:
        raw = read_json(contained(root, case.input))
        if canonical_hash(raw) != case.input_sha256:
            raise ValueError(f"Input hash mismatch: {case.id}")
        inp = TrialInput.model_validate(raw)
        if inp.case != case.id:
            raise ValueError(f"Case identity mismatch: {case.id}")
        inputs[case.id] = inp
        questions.update({(case.id, q.id): q for q in inp.questions})
    keys = [(e.case, e.question) for e in expected.items]
    unique(keys, "expectations")
    if set(keys) != set(questions):
        raise ValueError("Expectations must cover exactly every question")
    for exp in expected.items:
        check_question_outcome(questions[exp.case, exp.question], exp.outcome)
    for pair in suite.comparisons:
        if pair.before not in inputs or pair.after not in inputs or pair.before == pair.after:
            raise ValueError(f"Invalid comparison endpoints: {pair.title}")
        before, after = inputs[pair.before], inputs[pair.after]
        if before.bounds != after.bounds:
            raise ValueError(f"Comparison changed bounds: {pair.title}")
        unique(pair.questions, "comparison questions")
        for qid in pair.questions:
            if (pair.before, qid) not in questions or (pair.after, qid) not in questions:
                raise ValueError(f"Missing comparison question: {pair.title}/{qid}")
            if questions[pair.before, qid] != questions[pair.after, qid]:
                raise ValueError(f"Comparison changed question: {pair.title}/{qid}")
    return suite, inputs, expected


def check_results(root: Path, path: Path) -> dict[str, Any]:
    suite, inputs, expected = load_suite(root)
    run = Run.model_validate(read_json(path))
    if run.suite_sha256 != canonical_hash(read_json(root / "suite.json")):
        raise ValueError("Results refer to a different suite")
    unique(run.selection, "selected cases")
    if not set(run.selection) <= set(inputs):
        raise ValueError("Unknown selected case")
    expected_keys = {(cid, q.id) for cid in run.selection for q in inputs[cid].questions}
    actual_keys = [(r.case, r.question) for r in run.results]
    unique(actual_keys, "results")
    if set(actual_keys) != expected_keys:
        raise ValueError("Return every question of every selected case, including unsupported ones")
    cases = {c.id: c for c in suite.cases}
    outcomes = {(e.case, e.question): e.outcome for e in expected.items}
    tally: dict[str, Counter] = {group: Counter() for group in ("core", "extension", "boundary")}
    for case in suite.cases:
        tally[case.group]["total"] += len(inputs[case.id].questions)
        if case.id not in run.selection:
            tally[case.group]["not_run"] += len(inputs[case.id].questions)
    for result in run.results:
        case = cases[result.case]
        if result.input_sha256 != case.input_sha256:
            raise ValueError(f"Result input hash mismatch: {case.id}")
        q = next(q for q in inputs[case.id].questions if q.id == result.question)
        check_question_outcome(q, result.outcome)
        roles = {e.role for e in result.evidence}
        required_roles = evidence_roles(q, result.outcome) | {"run_log"}
        if result.outcome.status in {"answered", "no_models", "incomplete"}:
            required_roles.add("translated_input")
        if not required_roles <= roles:
            raise ValueError(f"Missing evidence roles: {case.id}/{q.id}")
        for artifact in result.evidence:
            artifact_path = contained(path.parent, artifact.path)
            data = artifact_path.read_bytes()
            if hashlib.sha256(data).hexdigest() != artifact.sha256:
                raise ValueError(f"Artifact hash mismatch: {artifact.path}")
            if artifact.role in {"witness", "base_witness", "counterexample"}:
                check_witness_envelope(inputs[case.id], q, result, artifact_path)
            if artifact.assurance == "independently_checked" and "verification_report" not in roles:
                raise ValueError("Independent verification claim requires a verification report")
        goal = outcomes[result.case, result.question]
        if result.outcome == goal:
            bucket = "matches_expectation_unverified"
        elif result.outcome.status in {"unsupported", "incomplete", "invalid_input", "error"}:
            bucket = result.outcome.status
        else:
            bucket = "wrong_verdict"
        tally[case.group][bucket] += 1
    return {"evidence_semantics_verified": False, "groups": tally}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--suite", type=Path,
        default=Path(__file__).resolve().parents[1] / "benchmarks/backend-contract-v1",
    )
    parser.add_argument("--results", type=Path, help="Check an existing run; does not execute it")
    parser.add_argument("--result-schema", action="store_true")
    parser.add_argument("--witness-schema", action="store_true")
    args = parser.parse_args()
    if args.result_schema:
        print(json.dumps(Run.model_json_schema(), ensure_ascii=False, indent=2))
        return
    if args.witness_schema:
        print(json.dumps(Witness.model_json_schema(), ensure_ascii=False, indent=2))
        return
    if args.results:
        summary = check_results(args.suite, args.results)
    else:
        suite, inputs, expected = load_suite(args.suite)
        summary = {
            "status": suite.status,
            "cases": len(inputs),
            "questions": len(expected.items),
            "comparisons": len(suite.comparisons),
            "groups": dict(Counter(c.group for c in suite.cases)),
            "semantic_answers_checked": False,
        }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
