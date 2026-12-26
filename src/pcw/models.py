"""Versioned authoring contract. No model or storage dependencies."""

from __future__ import annotations

import hashlib
import json
import unicodedata
from typing import Annotated, Literal, Self
from uuid import uuid4

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

PROFILE = "static-v1"
ENGINE = "checked-quotations-v1"
POLICY = "checked-v1"
RESERVED = {"and", "or", "not", "iff", "exists", "forall", "exists_one", "true", "false"}


def identifier(value: str) -> str:
    if (
        not value.isidentifier()
        or value in RESERVED
        or unicodedata.normalize("NFC", value) != value
    ):
        raise ValueError("名称须为 NFC 规范的标识符，不能是逻辑保留字。")
    return value


Name = Annotated[str, AfterValidator(identifier)]
Label = Annotated[str, Field(min_length=1), AfterValidator(lambda s: s if s.strip() else _empty())]


def _empty() -> str:
    raise ValueError("内容不能为空白。")


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Diagnostic(Model):
    code: str
    message: str
    path: str = "$"
    start: int | None = None
    end: int | None = None


class PCWError(Exception):
    def __init__(self, code: str, message: str, path: str = "$", start=None, end=None):
        self.diagnostic = Diagnostic(code=code, message=message, path=path, start=start, end=end)
        super().__init__(message)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex}"


def encode(value) -> str:
    if isinstance(value, BaseModel):
        value = value.model_dump(mode="json")
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def digest(value) -> str:
    return hashlib.sha256(encode(value).encode()).hexdigest()


def read_json(text: str):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f"重复 JSON 字段：{key}")
            result[key] = value
        return result

    def constant(value):
        raise ValueError(f"非法 JSON 数值：{value}")

    try:
        return json.loads(text, object_pairs_hook=pairs, parse_constant=constant)
    except ValueError as exc:
        raise PCWError("invalid_json", str(exc)) from exc


class Limits(Model):
    objects: dict[Name, Annotated[int, Field(ge=0)]]
    max_interpretations: Annotated[int, Field(ge=0)]
    max_operations: Annotated[int, Field(ge=0)]


class SolverLimits(Model):
    objects: dict[Name, Annotated[int, Field(ge=0)]]
    timeout_ms: Annotated[int, Field(ge=1, le=300000)]
    memory_mib: Annotated[int, Field(ge=64, le=8192)]
    max_subchecks: Annotated[int, Field(ge=0)]
    max_positions: Annotated[int, Field(ge=0)]


class Observation(Model):
    at: Literal["static", "initial", "final"]
    expr: Annotated[str, Field(min_length=1, max_length=8192)]


class ActionCall(Model):
    action: Name
    args: list[Name]


class Question(Model):
    name: Label
    mode: Literal["consistent", "witness", "possible", "necessary", "trace_valid", "reachable"]
    expr: str | None = None
    given: list[str | Observation] = Field(default_factory=list)
    at_step: Annotated[int, Field(ge=0)] | None = None
    within_steps: Annotated[int, Field(ge=0)] | None = None
    trace: list[ActionCall] | None = None

    @model_validator(mode="after")
    def check_mode(self) -> Self:
        if self.mode in {"possible", "necessary", "reachable"} and not self.expr:
            raise ValueError("可能／必然问题必须有 expr。")
        if self.mode in {"consistent", "trace_valid"} and self.expr is not None:
            raise ValueError("相容性问题使用 given，不接受 expr。")
        return self


class Checks(Model):
    profile: Literal["static-v1", "quoted-static-v1", "defined-static-v1", "history-v1"]
    limits: Limits | SolverLimits
    questions: list[Question] = Field(default_factory=list)

    @model_validator(mode="after")
    def names_unique(self) -> Self:
        if (self.profile != "static-v1") != isinstance(self.limits, SolverLimits):
            raise ValueError("profile 与预算类型不一致。")
        if len({q.name for q in self.questions}) != len(self.questions):
            raise ValueError("同次请求的问题名称不可重复。")
        return self


class SourceSpan(Model):
    start: Annotated[int, Field(ge=0)]
    end: Annotated[int, Field(ge=0)]


class ItemBase(Model):
    name: Label
    source: SourceSpan | None = None


class TypeItem(ItemBase):
    kind: Literal["type"]
    name: Name


class ObjectItem(ItemBase):
    kind: Literal["object"]
    name: Name
    type: Name


class QuotationItem(ItemBase):
    kind: Literal["quotation"]
    object: Name
    expr: Annotated[str, Field(min_length=1, max_length=8192)]


class Parameter(Model):
    name: Name
    type: Name


class RelationItem(ItemBase):
    kind: Literal["relation"]
    name: Name
    parameters: list[Parameter]
    temporal: Literal["static", "base"]

    @model_validator(mode="after")
    def unique_parameters(self) -> Self:
        if len({p.name for p in self.parameters}) != len(self.parameters):
            raise ValueError("关系参数名不可重复。")
        return self


class TableItem(ItemBase):
    kind: Literal["table"]
    symbol: Name
    rows: list[list[Name]]
    complete: bool
    at: Literal["static", "initial"] = "static"


class DefinitionItem(ItemBase):
    kind: Literal["definition"]
    name: Name
    parameters: list[Parameter]
    temporal: Literal["static", "derived-state"]
    semantics: Literal["equivalence", "least-positive-fixed-point"]
    expr: Annotated[str, Field(min_length=1, max_length=8192)] | None = None
    rules: list[Annotated[str, Field(min_length=1, max_length=8192)]] | None = None

    @model_validator(mode="after")
    def definition_shape(self) -> Self:
        if len({p.name for p in self.parameters}) != len(self.parameters):
            raise ValueError("定义参数名不可重复。")
        if self.semantics == "equivalence":
            valid = self.expr is not None and self.rules is None
        else:
            valid = self.rules is not None and self.expr is None
        if not valid:
            raise ValueError("等价定义须只提供 expr；正归纳定义须只提供 rules。")
        return self


class FormulaItem(ItemBase):
    kind: Literal["fact", "constraint"]
    expr: Annotated[str, Field(min_length=1, max_length=8192)]
    at: Literal["static", "initial", "all_states", "each_transition"] | None = None


class ActionItem(ItemBase):
    kind: Literal["action"]
    name: Name
    parameters: list[Parameter]
    requires: Annotated[str, Field(min_length=1, max_length=8192)]
    modifies: list[str]
    outcomes: Annotated[list[str], Field(min_length=1)]


class SceneItem(ItemBase):
    kind: Literal["scene"]
    step: Literal["one-ground-action"]
    frame: Literal["unmodified-base-locations-persist"]
    domain: Literal["fixed-within-history"]
    actions: list[Name]
    actions_complete: bool


class RequirementItem(ItemBase):
    kind: Literal["requirement"]
    question: Question
    profile: Literal["static-v1", "quoted-static-v1", "defined-static-v1", "history-v1"]
    limits: Limits | SolverLimits
    expect: bool
    required: bool

    @model_validator(mode="after")
    def boolean_question(self) -> Self:
        if (self.profile != "static-v1") != isinstance(self.limits, SolverLimits):
            raise ValueError("要求的 profile 与预算类型不一致。")
        if self.question.mode == "witness":
            raise ValueError("持久布尔要求不接受 witness；请使用 consistent 或 possible。")
        return self


Item = Annotated[
    TypeItem
    | ObjectItem
    | QuotationItem
    | RelationItem
    | TableItem
    | FormulaItem
    | RequirementItem
    | ActionItem
    | DefinitionItem
    | SceneItem,
    Field(discriminator="kind"),
]


class Add(Model):
    op: Literal["add"]
    item: Item


class Replace(Model):
    op: Literal["replace"]
    target: str
    item: Item


class Remove(Model):
    op: Literal["remove"]
    target: str


Change = Annotated[Add | Replace | Remove, Field(discriminator="op")]


class Submission(Model):
    schema_version: Literal[
        "pcw-static-1", "pcw-history-1", "pcw-defined-1", "pcw-quotation-1"
    ] = "pcw-static-1"
    base: str
    scope: Name
    source: str = ""
    changes: Annotated[list[Change], Field(min_length=1, max_length=1000)]
    checks: Checks


class Entry(Model):
    id: str
    item: Item
    source_text: str
    source_path: str
    submitted_by: str


class Snapshot(Model):
    world: str
    scope: Name
    entries: list[Entry]
    profile: Literal["static-v1", "quoted-static-v1", "defined-static-v1", "history-v1"] = PROFILE


class QuotationBinding(Model):
    entry: str
    object: Name
    object_ref: str
    type: Name
    symbol: Name
    args: list[Name]
    positive: bool
    source_path: str
    source_text: str
    source_span: SourceSpan | None = None


class Interpretation(Model):
    # Object tokens are local to this evidence, never accepted as author references.
    domains: dict[str, list[str]]
    named_objects: dict[str, str]
    relations: dict[str, list[list[str]]]
    derived_relations: list[str] = Field(default_factory=list)
    complete: Literal[True] = True


class HistoryAction(Model):
    action: str
    args: list[str]


class HistoryInterpretation(Model):
    kind: Literal["history"] = "history"
    domains: dict[str, list[str]]
    named_objects: dict[str, str]
    relations: dict[str, list[list[str]]]
    states: list[dict[str, list[list[str]]]]
    actions: list[HistoryAction]
    derived_relations: list[str] = Field(default_factory=list)
    complete: Literal[True] = True


class Result(Model):
    question: Question
    state: Literal["answered", "no_models", "incomplete", "invalid_range"]
    answer: bool | None
    satisfiable: bool | None
    limits: Limits | SolverLimits
    profile: str = PROFILE
    engine: str = ENGINE
    base_witness: Interpretation | HistoryInterpretation | None = None
    witness: Interpretation | HistoryInterpretation | None = None
    counterexample: Interpretation | HistoryInterpretation | None = None
    exhausted: bool = False
    interpretations: int = 0
    operations: int = 0
    reason: str
    basis: list[str]
    quotation_bindings: list[QuotationBinding] = Field(default_factory=list)
    solver_evidence: dict | None = None


class RequirementResult(Model):
    entry: str
    name: str
    required: bool
    expect: bool
    met: bool | None
    result: Result


class Report(Model):
    consistency: Result
    questions: list[Result]
    requirements: list[RequirementResult]
    eligible: bool
    blockers: list[str]
    binding: str
    reused_checks: dict[str, str] = Field(default_factory=dict)
    engine: str = ENGINE
    policy: str = POLICY

    @model_validator(mode="after")
    def valid_reuse(self) -> Self:
        results = {"consistency": self.consistency}
        results.update({f"questions/{i}": r for i, r in enumerate(self.questions)})
        results.update({
            f"requirements/{i}/result": r.result for i, r in enumerate(self.requirements)
        })
        seen = {}
        for path, result in results.items():
            if path in self.reused_checks:
                origin = self.reused_checks[path]
                if (
                    origin not in seen
                    or origin in self.reused_checks
                    or result.state not in {"answered", "no_models"}
                    or result != seen[origin]
                ):
                    raise ValueError("复用检查须指向本报告前面已完成的相同问题、限额和证据。")
            seen[path] = result
        if self.reused_checks.keys() - results.keys():
            raise ValueError("复用检查的位置不存在。")
        return self
