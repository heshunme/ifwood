"""Offline checks of integer arithmetic, source reference and versioned module identity."""

import copy
import itertools
import random
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from backend_automatic.contract import Rejected, load  # noqa: E402
from backend_automatic.encoding import IDP, SMT, Layout, compile_world  # noqa: E402
from backend_calibration.common import SUITE, domain_options, read  # noqa: E402
from backend_calibration.integers import ZERO, Source, feasible  # noqa: E402
from backend_calibration.modules import metadata, project  # noqa: E402
from backend_calibration.semantics import (  # noqa: E402
    evaluate,
    legal,
    parse,
    reference,
    verify,
    witness,
)
from run_backend_automatic import alpha_input  # noqa: E402

EXTRA = ROOT / "benchmarks/backend-automatic/final-challenges"
PREVIOUS = ROOT / "benchmarks/backend-automatic/belief-challenges"
NEW = sorted(
    {c["id"] for c in read(EXTRA / "suite.json")["cases"]}
    - {c["id"] for c in read(PREVIOUS / "suite.json")["cases"]}
)


def fixture(name, suite=EXTRA):
    return read(suite / f"inputs/{name}.json")


@pytest.mark.parametrize(
    "case",
    [
        "grain-ten",
        "grain-twelve",
        "grain-range",
        "modules-red",
        "modules-blue",
        "modules-merged",
        "modules-independent",
    ],
)
def test_frozen_input_and_alpha_match_source_contract(case):
    inp = fixture(case, SUITE)
    expected = {
        e["question"]: e["outcome"]
        for e in read(SUITE / "expectations.json")["items"]
        if e["case"] == case
    }
    for candidate in (inp, alpha_input(inp)[0]):
        world = load(candidate)
        source = project(candidate)
        if candidate["world"]["modules"]:
            assert world.input == source
            assert world.module_sources == metadata(candidate)
        for i, q in enumerate(source["questions"]):
            world.question(i)
            assert reference(source, q)["outcome"] == expected[q["id"]]


@pytest.mark.parametrize("case", NEW)
def test_new_combinations_with_unrelated_case_name(case):
    inp = fixture(case)
    expected = {
        e["question"]: e["outcome"]
        for e in read(EXTRA / "expectations.json")["items"]
        if e["case"] == case
    }
    inp["case"] = "not-a-catalog-key"
    for candidate in (inp, alpha_input(inp)[0]):
        world = load(candidate)
        source = project(candidate)
        for i, q in enumerate(source["questions"]):
            world.question(i)
            assert reference(source, q)["outcome"] == expected[q["id"]]


@pytest.mark.parametrize("seed", range(10))
def test_difference_graph_matches_bounded_brute_force(seed):
    rng = random.Random(seed)
    nodes = [("x",), ("y",), ("z",)]
    edges = [edge for x in nodes for edge in [(ZERO, x, 2), (x, ZERO, 2)]]
    edges += [
        (rng.choice([ZERO, *nodes]), rng.choice([ZERO, *nodes]), rng.randint(-3, 3))
        for _ in range(8)
    ]
    brute = []
    for vals in itertools.product(range(-2, 3), repeat=3):
        values = {ZERO: 0, **dict(zip(nodes, vals, strict=True))}
        if all(values[v] - values[u] <= c for u, v, c in edges):
            brute.append(values)
    actual = feasible(edges)
    assert (actual is not None) == bool(brute)
    if actual is not None:
        assert all(actual[v] - actual[u] <= c for u, v, c in edges)


@pytest.mark.parametrize("operator", ["=", "!=", "<", "<=", ">", ">="])
@pytest.mark.parametrize("negative", [False, True])
def test_integer_formula_reference_matches_each_concrete_interpretation(operator, negative):
    inp = fixture("integer-unbounded")
    source = Source(inp, {}, {})
    node = parse(f"Stock() - 2 {operator} -1")
    for value in range(-3, 4):
        fixed = [(ZERO, ("Stock", (), 0), value), (("Stock", (), 0), ZERO, -value)]
        actual = any(
            feasible(fixed + edges) is not None for edges in source.dnf(node, 0, negative=negative)
        )
        expected = evaluate(node, {}, {("Stock", 0): {(): value}}, 0)
        assert actual == (not expected if negative else expected)


class Concrete(SMT):
    def __init__(self, layout, values, choices):
        self.layout, self.values, self.choices = layout, values, choices
        self.constraints = []
        self.z = type("Integers", (), dict(IntVal=staticmethod(int)))

    def atom(self, name, args, step):
        table = self.values[
            name, None if self.layout.world.relations[name].temporal == "static" else step
        ]
        return table[tuple(args)] if isinstance(table, dict) else tuple(args) in table

    def operation(self, op, *args):
        return {
            "true": lambda: True,
            "false": lambda: False,
            "and": lambda: all(args),
            "or": lambda: any(args),
            "not": lambda: not args[0],
            "implies": lambda: not args[0] or args[1],
            "iff": lambda: args[0] == args[1],
            "eq": lambda: args[0] == args[1],
            "neq": lambda: args[0] != args[1],
            "lt": lambda: args[0] < args[1],
            "le": lambda: args[0] <= args[1],
            "gt": lambda: args[0] > args[1],
            "ge": lambda: args[0] >= args[1],
            "sub": lambda: args[0] - args[1],
            "exists_one": lambda: sum(args) == 1,
        }[op]()

    def choice(self, step, index):
        return (step, index) in self.choices

    def add(self, expr, source):
        self.constraints.append(expr)


@pytest.mark.parametrize(
    "case", ["integer-readonly", "integer-release", "integer-correlated-branches"]
)
def test_compiled_integer_history_matches_source_for_every_small_assignment(case):
    inp = fixture(case)
    world = load(inp)
    layout = Layout(world, {}, 1)
    flag = case == "integer-correlated-branches"
    for initial, final in itertools.product([-1, 0, 1, 2, 7, 10], repeat=2):
        for flags in itertools.product((False, True), repeat=2 if flag else 0):
            values = {("Stock", 0): {(): initial}, ("Stock", 1): {(): final}}
            if flag:
                values.update({("Flag", t): {()} if b else set() for t, b in enumerate(flags)})
            engine = Concrete(layout, values, {(0, 0)})
            compile_world(engine)
            q = dict(inp["questions"][0], given=[], trace=None)
            assert all(engine.constraints) == legal(
                inp, q, {}, values, [dict(action="tick", args=[])]
            )


def test_idp_emits_native_integer_type_and_numeric_less_equal():
    inp = fixture("grain-range", SUITE)
    world = load(inp)
    engine = IDP(Layout(world, next(domain_options(inp)), 3))
    compile_world(engine)
    assert len(engine.layout.integer_aliases) == 4
    assert any("total D0 * Time -> Int" in text for text in engine.declarations)
    assert any("=< 12" in text for text in engine.formulas)
    assert not any("<= 12" in text for text in engine.formulas)


@pytest.mark.parametrize("change", ["missing", "duplicate", "wrong-value", "bool", "wrong-args"])
def test_integer_witness_must_be_total_exact_and_satisfy_source(change):
    inp = fixture("grain-ten", SUITE)
    q = inp["questions"][2]
    domains = next(domain_options(inp))
    values = {("余粮", 0): {("主仓",): 10}, ("余粮", 1): {("主仓",): 7}}
    data = witness(inp, q, domains, values, [dict(action="过一天", args=[])])
    assert verify(inp, q, data, "witness")
    rows = data["states"][1]["integers"]["余粮"]
    if change == "missing":
        rows.clear()
    elif change == "duplicate":
        rows.append(copy.deepcopy(rows[0]))
    elif change == "wrong-value":
        rows[0]["value"] = 8
    elif change == "bool":
        rows[0]["value"] = True
    else:
        rows[0]["args"] = ["not-the-object"]
    with pytest.raises(ValueError):
        verify(inp, q, data, "witness")


@pytest.mark.parametrize(
    "expr",
    ["Stock()", "Stock() and true", "Stock() = true", "Stock() < true", "after(Stock()) = 1"],
)
def test_integer_values_cannot_be_used_as_propositions_or_outside_transition(expr):
    inp = fixture("integer-unbounded")
    inp["questions"][0]["expr"] = expr
    with pytest.raises(Rejected):
        load(inp).question(0)


@pytest.mark.parametrize(
    "change,code",
    [
        ("missing", "invalid_dependency"),
        ("version", "invalid_dependency"),
        ("no-import", "inaccessible_symbol"),
        ("private", "inaccessible_symbol"),
        ("export", "invalid_export"),
        ("cycle", "cyclic_import"),
        ("duplicate-module", "duplicate_module"),
        ("duplicate-import", "duplicate_import"),
        ("unknown", "invalid_reference"),
    ],
)
def test_module_dependency_and_visibility_errors_are_explicit(change, code):
    inp = fixture("modules-red", SUITE)
    mods = inp["world"]["modules"]
    if change == "missing":
        mods.pop(0)
    elif change == "version":
        mods[1]["imports"][0]["version"] = "2"
    elif change == "no-import":
        mods[1]["imports"] = []
    elif change == "private":
        mods[0]["exports"].remove("居所")
    elif change == "export":
        mods[0]["exports"].append("不存在")
    elif change == "cycle":
        mods[0]["imports"] = [dict(module="红住处", version="1")]
    elif change == "duplicate-module":
        mods.append(copy.deepcopy(mods[0]))
    elif change == "duplicate-import":
        mods[1]["imports"] *= 2
    else:
        mods[1]["entries"][0]["expr"] = "共享::不存在(共享::阿岚)"
    with pytest.raises(Rejected) as err:
        load(inp)
    assert err.value.code == code
    if change != "duplicate-import":
        with pytest.raises(ValueError):
            project(inp)


def test_removing_unexported_law_changes_same_module_consistency_question():
    inp = fixture("modules-merged", SUITE)
    q = inp["questions"][0]
    assert reference(project(inp), q)["outcome"]["answer"] is False
    shared = inp["world"]["modules"][0]
    shared["entries"] = [e for e in shared["entries"] if e["kind"] != "constraint"]
    assert reference(project(inp), q)["outcome"]["answer"] is True


def test_source_interpretation_does_not_depend_on_module_order():
    inp = fixture("modules-distinct-objects")
    before = reference(project(inp), inp["questions"][0])
    inp["world"]["modules"].reverse()
    assert reference(project(inp), inp["questions"][0])["outcome"] == before["outcome"]
    assert load(inp).input == project(inp)


@pytest.mark.parametrize("change", ["dropped-condition", "changed-version", "identity"])
def test_module_verification_reads_original_scope_not_just_flattened_output(change, tmp_path):
    from backend_automatic.worker import check
    from backend_calibration.common import digest, write

    inp = fixture("modules-distinct-objects")
    world = load(inp)
    q = inp["questions"][0]
    domains = next(domain_options(world.input))
    values = {("S::R", None): {("L::a",)}}
    data = witness(inp, q, domains, values, [])
    write(tmp_path / "witness.json", data)
    write(
        tmp_path / "raw-result.json",
        dict(
            outcome=reference(project(inp), q)["outcome"],
            witness_roles=["witness"],
            solver_called=True,
        ),
    )
    resolution = dict(
        input_sha256=digest(inp), flattened_input=world.input, sources=world.module_sources
    )
    write(tmp_path / "module-resolution.json", resolution)
    write(tmp_path / "context-0/source-map.json", Layout(world, domains, 0).source_map())
    assert check(inp, 0, tmp_path)["semantic_verification_passed"]
    if change == "dropped-condition":
        resolution["flattened_input"]["world"]["entries"].pop()
    elif change == "changed-version":
        resolution["sources"][0]["version"] = "2"
    else:
        data["domains"]["S::T"] = ["L::a", "L::a"]
        write(tmp_path / "witness.json", data)
    write(tmp_path / "module-resolution.json", resolution)
    with pytest.raises(ValueError):
        check(inp, 0, tmp_path)


def test_integer_source_unit_metadata_is_not_silently_lost(tmp_path):
    from backend_automatic.worker import check
    from backend_calibration.common import write

    inp = fixture("integer-negative")
    world = load(inp)
    q = inp["questions"][1]
    write(tmp_path / "witness.json", witness(inp, q, {}, {("Stock", 0): {(): -2}}, []))
    write(
        tmp_path / "raw-result.json",
        dict(outcome=reference(inp, q)["outcome"], witness_roles=["witness"], solver_called=True),
    )
    mapping = Layout(world, {}, 0).source_map()
    write(tmp_path / "context-0/source-map.json", mapping)
    assert check(inp, 1, tmp_path)["integer_units_checked"] == {"Stock": "portion"}
    mapping["integer_units"] = {}
    write(tmp_path / "context-0/source-map.json", mapping)
    with pytest.raises(ValueError):
        check(inp, 1, tmp_path)


def test_extended_parser_preserves_unicode_combining_identifier_characters():
    from backend_calibration.common import renamed, symbol_map

    inp = fixture("integer-unbounded")
    names = symbol_map(inp)
    names["Stock"] = "q\u0301reserve"
    translated = renamed(inp, names)
    world = load(translated)
    for i, q in enumerate(translated["questions"]):
        world.question(i)
        assert reference(translated, q)["outcome"] == reference(inp, inp["questions"][i])["outcome"]
