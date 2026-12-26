"""Internal typed solver input; author submissions are mapped into this format."""

from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


def unique(values, label):
    if len(values) != len(set(values)):
        raise ValueError(f"Duplicate {label}")


Text = Annotated[str, Field(min_length=1)]
Count = Annotated[int, Field(ge=0)]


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
