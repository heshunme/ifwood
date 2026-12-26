"""Validate and type-check the finite Boolean history experiment contract.

No case names, expectations, manual mappings or solver imports occur in this layer.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Literal

from pydantic import ValidationError, model_validator

from pcw.logic.syntax import Node
from pcw.models import PCWError, identifier

from .input import Record, TrialInput
from .reference.semantics import parse
from .reference.syntax import qualified_identifier


class Rejected(Exception):
    def __init__(self, code: str, path: str, message: str, status: str = "invalid_input"):
        super().__init__(message)
        self.code, self.path, self.status = code, path, status

    def outcome(self) -> dict:
        return dict(status=self.status, answer=None, satisfiable=None, diagnostic=self.code)


class Parameter(Record):
    name: str
    type: str


class Type(Record):
    kind: Literal["type"]
    name: str


class Object(Record):
    kind: Literal["object"]
    name: str
    type: str


class Relation(Record):
    kind: Literal["relation"]
    name: str
    parameters: list[Parameter]
    temporal: Literal["static", "base"]


class Function(Record):
    kind: Literal["function"]
    name: str
    parameters: list[Parameter]
    returns: Literal["integer"]
    unit: str
    temporal: Literal["base"]


class Definition(Record):
    kind: Literal["definition"]
    name: str
    parameters: list[Parameter]
    temporal: Literal["static", "derived-state"]
    semantics: Literal["least-positive-fixed-point", "equivalence"]
    rules: list[str] | None = None
    expr: str | None = None

    @model_validator(mode="after")
    def body_shape(self):
        if self.semantics == "equivalence":
            valid = self.expr is not None and self.rules is None
        else:
            valid = self.rules is not None and self.expr is None
        if not valid:
            raise ValueError("Equivalence requires expr; positive induction requires rules")
        return self


class Table(Record):
    kind: Literal["table"]
    name: str
    symbol: str
    rows: list[list[str]]
    complete: bool
    at: Literal["static", "initial"]


class Formula(Record):
    kind: Literal["fact", "constraint"]
    name: str
    expr: str
    at: Literal["static", "initial", "all_states", "each_transition"] | None = None


class Action(Record):
    kind: Literal["action"]
    name: str
    parameters: list[Parameter]
    requires: str
    modifies: list[str]
    outcomes: list[str]


class Quotation(Record):
    kind: Literal["quotation"]
    name: str
    expr: str


class Scene(Record):
    step: str
    frame: str
    domain: str
    actions: list[str]
    actions_complete: bool


KINDS = {
    "type": Type,
    "object": Object,
    "relation": Relation,
    "definition": Definition,
    "function": Function,
    "table": Table,
    "fact": Formula,
    "constraint": Formula,
    "action": Action,
    "quotation": Quotation,
}


@dataclass
class Checked:
    input: dict
    types: dict[str, Type]
    objects: dict[str, Object]
    relations: dict[str, Relation | Definition | Function]
    actions: dict[str, Action]
    entries: list
    scene: Scene | None
    expressions: dict[str, Node]
    definition_groups: list[list[str]] = field(default_factory=list)
    quotations: list[dict] = field(default_factory=list)
    module_sources: list[dict] = field(default_factory=list)
    allow_integers: bool = True

    def expression(
        self,
        text: str,
        path: str,
        context: str | None,
        parameters: list[Parameter] = (),
        *,
        location: bool = False,
    ) -> Node:
        try:
            tree = parse(text, allow_integers=self.allow_integers)
        except PCWError as exc:
            code = "numeric_formula" if exc.diagnostic.code == "numeric_formula" else "invalid_expression"
            raise Rejected(code, path, str(exc)) from exc
        env = {p.name: p.type for p in parameters}

        def fail(code, message):
            raise Rejected(code, path, message)

        def term(node, scope):
            if node.op != "name":
                fail("invalid_term", "Expected an object or bound variable")
            if node.name in scope:
                return replace(node, op="var", type_name=scope[node.name])
            if node.name in self.objects:
                return replace(node, op="object", type_name=self.objects[node.name].type)
            fail("unknown_name", f"Undeclared object or unbound variable {node.name}")

        def visit(node, scope, after=False):
            if node.op in {"true", "false"}:
                return replace(node, type_name="#boolean")
            if node.op == "name":
                return term(node, scope)
            if node.op == "integer":
                return replace(node, type_name="#integer")
            if node.op == "after":
                if context != "transition" or after or node.args[0].op != "call":
                    fail("invalid_after", "after requires a base call in a transition context")
                child = visit(node.args[0], scope, True)
                if self.relations[child.name].temporal != "base":
                    fail("invalid_after", "after may only read a base location")
                return replace(node, args=(child,), type_name=child.type_name)
            if node.op == "call":
                relation = self.relations.get(node.name)
                if relation is None:
                    fail("unknown_relation", f"Undeclared relation {node.name}")
                if relation.temporal != "static" and context is None:
                    fail(
                        "missing_time_context", "A state relation requires an explicit time context"
                    )
                if len(node.args) != len(relation.parameters):
                    fail("arity", f"Wrong arity for {node.name}")
                args = tuple(term(a, scope) for a in node.args)
                if any(
                    a.type_name != p.type for a, p in zip(args, relation.parameters, strict=True)
                ):
                    fail("type_mismatch", f"Ill-typed arguments for {node.name}")
                return replace(
                    node,
                    args=args,
                    type_name="#integer" if isinstance(relation, Function) else "#boolean",
                )
            if node.op in {"eq", "neq", "lt", "le", "gt", "ge", "sub"}:
                args = tuple(visit(a, scope) for a in node.args)
                if kind(args[0]) != kind(args[1]) or kind(args[0]) == "#boolean":
                    fail("type_mismatch", "Equality requires operands of the same type")
                if node.op not in {"eq", "neq"} and kind(args[0]) != "#integer":
                    fail("type_mismatch", "Arithmetic/comparison requires integer operands")
                return replace(
                    node, args=args, type_name="#integer" if node.op == "sub" else "#boolean"
                )
            if node.op in {"forall", "exists", "exists_one"}:
                if node.type_name not in self.types:
                    fail("unknown_type", f"Undeclared quantified type {node.type_name}")
                if "::" in node.name:
                    fail("invalid_parameter", "A binder cannot be module-qualified")
                child = visit(node.args[0], {**scope, node.name: node.type_name})
                if kind(child) != "#boolean":
                    fail("type_mismatch", "Quantifier body requires a proposition")
                return replace(node, args=(child,))
            if node.op not in {"and", "or", "not", "implies", "iff"}:
                fail("invalid_expression", f"Unsupported Boolean operation {node.op}")
            args = tuple(visit(a, scope) for a in node.args)
            if any(kind(a) != "#boolean" for a in args):
                fail("type_mismatch", "Boolean operators require propositions")
            return replace(node, args=args, type_name="#boolean")

        def kind(node):
            return "#boolean" if node.op in {"forall", "exists", "exists_one"} else node.type_name

        result = visit(tree, env)
        if kind(result) != "#boolean" and not (location and result.op == "call"):
            fail("type_mismatch", "Expected a proposition, not a value")
        self.expressions[path] = result
        return result

    def question(self, index: int) -> dict:
        q = self.input["questions"][index]
        root = f"questions[{index}]"
        if q["expr"] is not None:
            self.expression(q["expr"], root + ".expr", "state" if self.scene else None)
        for i, obs in enumerate(q["given"]):
            self.expression(
                obs["expr"], f"{root}.given[{i}].expr", None if obs["at"] == "static" else "state"
            )
        for i, call in enumerate(q["trace"] or []):
            action = self.actions.get(call["action"])
            if not self.scene or action is None or action.name not in self.scene.actions:
                raise Rejected(
                    "unknown_action", f"{root}.trace[{i}]", "Trace action is not enabled"
                )
            if len(call["args"]) != len(action.parameters) or any(
                arg not in self.objects or self.objects[arg].type != p.type
                for arg, p in zip(call["args"], action.parameters, strict=False)
            ):
                raise Rejected(
                    "invalid_action_arguments",
                    f"{root}.trace[{i}]",
                    "Trace arguments must be declared objects of the parameter types",
                )
        return q


def load(inp: dict, *, resolved: bool = False, allow_integers: bool = True) -> Checked:
    try:
        TrialInput.model_validate(inp)
        scene = (
            Scene.model_validate(inp["world"]["scene"])
            if inp["world"]["scene"] is not None
            else None
        )
    except ValidationError as exc:
        raise Rejected("invalid_structure", "$", str(exc)) from exc
    if inp["world"]["modules"]:
        from .modules import flatten

        flat, sources = flatten(inp)
        world = load(flat, resolved=True, allow_integers=allow_integers)
        world.module_sources = sources
        return world
    entries = []
    for i, entry in enumerate(inp["world"]["entries"]):
        path = f"world.entries[{i}]"
        if entry.get("kind") not in KINDS:
            raise Rejected(
                "unsupported_construct",
                path,
                f"Unsupported entry kind: {entry.get('kind')}",
                "unsupported",
            )
        try:
            entries.append(KINDS[entry["kind"]].model_validate(entry))
        except ValidationError as exc:
            raise Rejected("invalid_structure", path, str(exc)) from exc

    def by_kind(cls):
        return {e.name: e for e in entries if isinstance(e, cls)}

    world = Checked(
        inp,
        by_kind(Type),
        by_kind(Object),
        {**by_kind(Relation), **by_kind(Definition), **by_kind(Function)},
        by_kind(Action),
        entries,
        scene,
        {},
        allow_integers=allow_integers,
    )
    seen = set()
    for i, entry in enumerate(entries):
        path = f"world.entries[{i}]"
        try:
            if isinstance(
                entry, Type | Object | Relation | Definition | Function | Action | Quotation
            ):
                (qualified_identifier if resolved else identifier)(entry.name)
                if entry.name == "after":
                    raise ValueError("after is reserved by this history profile")
            elif not entry.name.strip():
                raise ValueError("Entry labels cannot be empty")
        except ValueError as exc:
            raise Rejected("invalid_name", path + ".name", str(exc)) from exc
        if not isinstance(entry, Quotation):
            if entry.name in seen:
                raise Rejected(
                    "duplicate_name", path + ".name", f"Duplicate entry name {entry.name}"
                )
            seen.add(entry.name)
        if isinstance(entry, Object) and entry.type not in world.types:
            raise Rejected("unknown_type", path + ".type", "Object type was not declared")
        if isinstance(entry, Relation | Definition | Function | Action):
            names = set()
            for j, parameter in enumerate(entry.parameters):
                try:
                    identifier(parameter.name)
                except ValueError as exc:
                    raise Rejected(
                        "invalid_name", f"{path}.parameters[{j}].name", str(exc)
                    ) from exc
                if (
                    parameter.type not in world.types
                    or parameter.name in names
                    or parameter.name == "after"
                ):
                    raise Rejected(
                        "invalid_parameter",
                        f"{path}.parameters[{j}]",
                        "Unknown type, duplicate or reserved binder",
                    )
                names.add(parameter.name)
    if set(inp["bounds"]["objects"]) != set(world.types):
        raise Rejected(
            "invalid_bounds", "bounds.objects", "Supply exactly one bound for every type"
        )
    if not scene and (
        world.actions or any(r.temporal != "static" for r in world.relations.values())
    ):
        raise Rejected("missing_scene", "world.scene", "Base state and actions require a scene")
    if scene:
        if (
            scene.step != "one-ground-action"
            or scene.frame != "unmodified-base-locations-persist"
            or scene.domain != "fixed-within-history"
        ):
            raise Rejected(
                "unsupported_scene", "world.scene", "Unsupported history policy", "unsupported"
            )
        if len(scene.actions) != len(set(scene.actions)) or any(
            a not in world.actions for a in scene.actions
        ):
            raise Rejected(
                "invalid_action_catalogue", "world.scene.actions", "Duplicate or undeclared action"
            )
        if not scene.actions_complete:
            raise Rejected(
                "incomplete_action_catalogue",
                "world.scene.actions_complete",
                "This profile requires a complete action catalogue",
                "unsupported",
            )
    quotes = [e for e in entries if isinstance(e, Quotation)]
    quotation_types = {world.objects[e.name].type for e in quotes if e.name in world.objects}
    quoted = set()
    for i, entry in enumerate(entries):
        path = f"world.entries[{i}]"
        if isinstance(entry, Formula):
            if entry.at not in {None, "static"} and not scene:
                raise Rejected(
                    "invalid_time_context", path + ".at", "Temporal scope requires a scene"
                )
            world.expression(
                entry.expr,
                path + ".expr",
                "transition"
                if entry.at == "each_transition"
                else None
                if entry.at in {None, "static"}
                else "state",
            )
        elif isinstance(entry, Table):
            if entry.symbol in world.types:
                types = [entry.symbol]
                allowed = "static"
            elif entry.symbol in world.relations:
                relation = world.relations[entry.symbol]
                if isinstance(relation, Definition | Function):
                    raise Rejected(
                        "derived_table",
                        path + ".symbol",
                        "Use a formula for derived or integer positions",
                    )
                types = [p.type for p in relation.parameters]
                allowed = "static" if relation.temporal == "static" else "initial"
            else:
                raise Rejected("unknown_symbol", path + ".symbol", "Table target was not declared")
            if entry.at != allowed:
                raise Rejected(
                    "invalid_time_context", path + ".at", "Table scope conflicts with target"
                )
            if len({tuple(row) for row in entry.rows}) != len(entry.rows):
                raise Rejected("duplicate_row", path + ".rows", "Table rows must be unique")
            for row in entry.rows:
                if len(row) != len(types) or any(
                    x not in world.objects or world.objects[x].type != typ
                    for x, typ in zip(row, types, strict=False)
                ):
                    raise Rejected(
                        "invalid_table_row",
                        path + ".rows",
                        "Rows require declared, correctly typed objects",
                    )
        elif isinstance(entry, Definition):
            expressions = (
                [(path + ".expr", entry.expr)]
                if entry.semantics == "equivalence"
                else [(f"{path}.rules[{j}]", expr) for j, expr in enumerate(entry.rules)]
            )
            for location, expr in expressions:
                world.expression(
                    expr,
                    location,
                    None if entry.temporal == "static" else "state",
                    entry.parameters,
                )
        elif isinstance(entry, Action):
            if not entry.outcomes:
                raise Rejected(
                    "missing_outcome", path + ".outcomes", "An action requires at least one outcome"
                )
            world.expression(entry.requires, path + ".requires", "state", entry.parameters)
            for j, expr in enumerate(entry.outcomes):
                world.expression(expr, f"{path}.outcomes[{j}]", "transition", entry.parameters)
            for j, expr in enumerate(entry.modifies):
                loc = world.expression(
                    expr, f"{path}.modifies[{j}]", "state", entry.parameters, location=True
                )
                if loc.op != "call" or world.relations[loc.name].temporal != "base":
                    raise Rejected(
                        "invalid_modifies",
                        f"{path}.modifies[{j}]",
                        "modifies lists individual base locations",
                    )
        elif isinstance(entry, Quotation):
            if entry.name in quoted:
                raise Rejected("duplicate_quotation", path, "An object has one quotation binding")
            quoted.add(entry.name)
            if entry.name not in world.objects:
                raise Rejected(
                    "unknown_quotation_object", path, "A quotation must bind a declared object"
                )
            node = world.expression(entry.expr, path + ".expr", None)
            atom = node.args[0] if node.op == "not" else node
            if atom.op != "call":
                raise Rejected(
                    "unsupported_quotation",
                    path,
                    "Only ground atomic quotations are recognized",
                    "unsupported",
                )
            if isinstance(world.relations[atom.name], Definition):
                raise Rejected(
                    "unsupported_quotation",
                    path,
                    "Quote a base relation, not a definition",
                    "unsupported",
                )
            if any(p.type in quotation_types for p in world.relations[atom.name].parameters):
                raise Rejected(
                    "nested_quotation",
                    path,
                    "Quoting a relation with statement arguments is nested",
                    "unsupported",
                )
            world.quotations.append(
                dict(
                    object=entry.name,
                    type=world.objects[entry.name].type,
                    symbol=atom.name,
                    args=[a.name for a in atom.args],
                    positive=node.op != "not",
                    source=path + ".expr",
                )
            )
    unknown = set(inp["features"]) - {
        "finite-static",
        "discrete-actions",
        "positive-recursion",
        "derived-state",
        "ground-quotations",
        "local-integers",
        "versioned-modules",
    }
    if unknown:
        raise Rejected(
            "unsupported_feature",
            "features",
            f"Unsupported requested capabilities: {sorted(unknown)}",
            "unsupported",
        )
    from .definitions import check_definitions

    check_definitions(world)
    return world
