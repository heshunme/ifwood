"""Definition semantics, malformed inputs and generated constraints without solver dependencies."""

import copy
import itertools
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from backend_automatic.contract import Rejected, load  # noqa: E402
from backend_automatic.encoding import IDP, SMT, Layout, compile_world  # noqa: E402
from backend_calibration.common import SUITE, domain_options, read  # noqa: E402
from backend_calibration.semantics import (  # noqa: E402
    legal,
    recompute,
    reference,
    verify,
    witness,
)
from run_backend_automatic import alpha_input  # noqa: E402

EXTRA = ROOT / "benchmarks/backend-automatic/definition-challenges"
DEFINITION_CASES = [
    c["id"] for c in read(EXTRA / "suite.json")["cases"] if c["group"] == "extension"
]


def fixture(name, suite=EXTRA):
    return read(suite / f"inputs/{name}.json")


@pytest.mark.parametrize("case", ["ancestor-chain", "ancestor-cut", "title-recomputed"])
def test_frozen_definition_questions_and_alpha_match_source_semantics(case):
    original = fixture(case, SUITE)
    expected = {
        e["question"]: e["outcome"]
        for e in read(SUITE / "expectations.json")["items"]
        if e["case"] == case
    }
    for inp in [original, alpha_input(original)[0]]:
        world = load(inp)
        for i, q in enumerate(inp["questions"]):
            world.question(i)
            assert reference(inp, q)["outcome"] == expected[q["id"]]


@pytest.mark.parametrize("case", DEFINITION_CASES)
def test_extra_definition_expectations_are_checked_from_source(case):
    inp = fixture(case)
    world = load(inp)
    expected = {
        e["question"]: e["outcome"]
        for e in read(EXTRA / "expectations.json")["items"]
        if e["case"] == case
    }
    for i, q in enumerate(inp["questions"]):
        world.question(i)
        assert reference(inp, q)["outcome"] == expected[q["id"]]


@pytest.mark.parametrize("expr", ["not D()", "D() => false", "D() iff true"])
def test_non_positive_self_recursion_is_rejected(expr):
    inp = fixture("self-support")
    inp["world"]["entries"][0]["rules"] = [expr]
    with pytest.raises(Rejected, match="monotone") as err:
        load(inp)
    assert err.value.code == "non_positive_recursion"
    assert err.value.status == "unsupported"


def test_recursive_exactly_one_is_not_mistaken_for_positive_recursion():
    inp = fixture("mutual-empty")
    inp["world"]["entries"][-1]["rules"] = ["exists_one y: T . (A(y))"]
    with pytest.raises(Rejected) as err:
        load(inp)
    assert err.value.code == "non_positive_recursion"


@pytest.mark.parametrize("expr", ["not not D()", "not D() => true"])
def test_double_negative_recursive_positions_are_positive(expr):
    inp = fixture("self-support")
    inp["world"]["entries"][0]["rules"] = [expr]
    assert load(inp).definition_groups == [["D"]]


def test_cyclic_equivalence_requires_an_explicit_inductive_meaning():
    inp = fixture("self-support")
    e = inp["world"]["entries"][0]
    e.update(semantics="equivalence", expr=e.pop("rules")[0])
    with pytest.raises(Rejected) as err:
        load(inp)
    assert err.value.code == "recursive_equivalence"


@pytest.mark.parametrize("change", ["missing", "both", "unbound", "arity", "unknown_type"])
def test_bad_definition_shape_or_binding_is_rejected(change):
    inp = fixture("mutual-empty")
    e = inp["world"]["entries"][-1]
    if change == "missing":
        del e["rules"]
    elif change == "both":
        e["expr"] = "true"
    elif change == "unbound":
        e["rules"] = ["A(unbound)"]
    elif change == "arity":
        e["rules"] = ["A(x, x)"]
    else:
        e["parameters"][0]["type"] = "Missing"
    with pytest.raises(Rejected):
        load(inp)


@pytest.mark.parametrize(
    "change,code",
    [
        ("modifies", "invalid_modifies"),
        ("after", "invalid_after"),
        ("static", "missing_time_context"),
        ("table", "derived_table"),
    ],
)
def test_derived_state_is_read_only_and_requires_time(change, code):
    inp = fixture("derived-toggle")
    if change == "modifies":
        inp["world"]["entries"][-1]["modifies"].append("Active()")
    elif change == "after":
        inp["world"]["entries"][-1]["outcomes"] = ["after(Active())"]
    elif change == "static":
        inp["world"]["entries"][2]["temporal"] = "static"
    else:
        inp["world"]["entries"].append(
            dict(
                kind="table", name="force", symbol="Active", rows=[[]], complete=True, at="initial"
            )
        )
    with pytest.raises(Rejected) as err:
        load(inp)
    assert err.value.code == code


class SymbolicSMT(SMT):
    """Interpret actual emitted constraints; no Z3 package, no second definition lowering."""

    def __init__(self, layout):
        self.layout = layout
        self.z = SimpleNamespace(Bool=lambda name: ("atom", name))
        self.variables = {
            name: ("atom", name) for name in [*layout.aliases.values(), *layout.choices.values()]
        }
        self.definition_values = {}
        self.assertions = []

    def operation(self, op, *args):
        return op, args

    def add(self, expr, source):
        self.assertions.append((expr, source))

    def accepts(self, assignment):
        def evaluate(expr):
            op, args = expr
            if op == "atom":
                return assignment[args]
            values = [evaluate(a) for a in args]
            return {
                "true": lambda: True,
                "false": lambda: False,
                "not": lambda: not values[0],
                "and": lambda: all(values),
                "or": lambda: any(values),
                "implies": lambda: not values[0] or values[1],
                "iff": lambda: values[0] == values[1],
                "exists_one": lambda: sum(values) == 1,
            }[op]()

        for expr, source in self.assertions:
            if source.get("rule") == "definition-iteration":
                assignment[expr[1][0][1]] = evaluate(expr[1][1])
            if not evaluate(expr):
                return False
        return True


@pytest.mark.parametrize(
    "case,steps",
    [
        ("self-support", 0),
        ("mutual-empty", 0),
        ("mutual-seeded", 0),
        ("four-rounds-two-objects", 0),
        ("empty-definition-domain", 0),
        ("derived-toggle", 2),
        ("stratified-definitions", 0),
        ("no-defining-rules", 0),
    ],
)
def test_generated_constraints_accept_exactly_recomputed_legal_interpretations(case, steps):
    inp = fixture(case)
    domains = next(domain_options(inp))
    world = load(inp)
    layout = Layout(world, domains, steps)
    backend = SymbolicSMT(layout)
    compile_world(backend)
    actions = [layout.calls[0] for _ in range(steps)]
    q = dict(inp["questions"][0], expr=None, given=[], trace=None)
    for bits in itertools.product((False, True), repeat=len(layout.slots)):
        values = {(name, step): set() for name, _, step in layout.slots}
        assignment = dict(zip(layout.aliases.values(), bits, strict=True))
        assignment.update({alias: True for alias in layout.choices.values()})
        for (name, args, step), bit in zip(layout.slots, bits, strict=True):
            if bit:
                values[name, step].add(args)
        # Empty domains also require explicit empty tables in source witnesses.
        for r in world.relations.values():
            for step in [None] if r.temporal == "static" else range(steps + 1):
                values.setdefault((r.name, step), set())
        rebuilt = copy.deepcopy(values)
        recompute(inp, domains, rebuilt, steps)
        expected = rebuilt == values and legal(inp, q, domains, values, actions)
        assert backend.accepts(assignment) == expected


def test_iteration_bound_counts_ground_atoms_not_objects():
    inp = fixture("four-rounds-two-objects")
    engine = SymbolicSMT(Layout(load(inp), next(domain_options(inp)), 0))
    compile_world(engine)
    stages = [s for _, s in engine.assertions if s.get("rule") == "definition-iteration"]
    assert {s["sufficient_rounds"] for s in stages} == {4}
    assert len(stages) == 16


def test_idp_keeps_native_induction_without_smt_iteration():
    inp = fixture("mutual-empty")
    engine = IDP(Layout(load(inp), next(domain_options(inp)), 0))
    compile_world(engine)
    blocks = [f for f in engine.formulas if "well-founded" in f]
    assert len(blocks) == 1
    assert blocks[0].count("<-") == 2
    assert not any(a["source"].get("rule") == "definition-iteration" for a in engine.assertions)


@pytest.mark.parametrize("mutation", ["stale", "missing", "self-supported"])
def test_derived_witnesses_are_recomputed_not_trusted(mutation):
    inp = fixture("derived-toggle")
    q = inp["questions"][2]
    values = {("On", 0): set(), ("On", 1): {()}, ("On", 2): set()}
    recompute(inp, {}, values, 2)
    data = witness(inp, q, {}, values, [dict(action="flip", args=[])] * 2)
    assert verify(inp, q, data, "witness")
    if mutation == "missing":
        del data["states"][2]["relations"]["Active"]
    elif mutation == "stale":
        data["states"][2]["relations"]["Active"] = [[]]
    else:
        inp = fixture("self-support")
        q = inp["questions"][1]
        data = witness(inp, q, {}, {("D", None): {()}}, [])
    with pytest.raises(ValueError):
        verify(inp, q, data, "witness")
