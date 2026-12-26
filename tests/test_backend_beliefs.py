"""Ground quotation and qualitative semantics without backend packages or model calls."""

import copy
import itertools
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from backend_automatic import worker  # noqa: E402
from backend_automatic.contract import Rejected, load  # noqa: E402
from backend_automatic.encoding import IDP, Layout, compile_world  # noqa: E402
from backend_calibration.common import SUITE, domain_options, read, write  # noqa: E402
from backend_calibration.semantics import (  # noqa: E402
    legal,
    quotation_registry,
    reference,
    verify,
    witness,
)
from run_backend_automatic import alpha_input  # noqa: E402
from test_backend_definitions import SymbolicSMT  # noqa: E402

EXTRA = ROOT / "benchmarks/backend-automatic/belief-challenges"
OLD = ROOT / "benchmarks/backend-automatic/definition-challenges"
NEW_CASES = sorted(
    {c["id"] for c in read(EXTRA / "suite.json")["cases"]}
    - {c["id"] for c in read(OLD / "suite.json")["cases"]}
)


def fixture(case, suite=EXTRA):
    return read(suite / f"inputs/{case}.json")


@pytest.mark.parametrize("case", ["belief-broken", "belief-working", "qualitative-order"])
def test_frozen_questions_and_alpha_match_original_source(case):
    original = fixture(case, SUITE)
    expected = {
        e["question"]: e["outcome"]
        for e in read(SUITE / "expectations.json")["items"]
        if e["case"] == case
    }
    for inp in (original, alpha_input(original)[0]):
        world = load(inp)
        assert world.quotations == quotation_registry(inp)
        for i, q in enumerate(inp["questions"]):
            world.question(i)
            assert reference(inp, q)["outcome"] == expected[q["id"]]


@pytest.mark.parametrize("case", NEW_CASES)
def test_extra_expectations_follow_source_not_case_names(case):
    inp = fixture(case)
    expected = {
        e["question"]: e["outcome"]
        for e in read(EXTRA / "expectations.json")["items"]
        if e["case"] == case
    }
    inp["case"] = "arbitrary-unrelated-name"
    world = load(inp)
    for i, q in enumerate(inp["questions"]):
        world.question(i)
        assert reference(inp, q)["outcome"] == expected[q["id"]]


@pytest.mark.parametrize(
    "case",
    [
        "quotation-no-truth",
        "contradictory-beliefs",
        "explicit-truth-bridge",
        "quotation-object-identity",
        "order-partial",
        "order-cycle-rejected",
        "order-transitivity-removed",
        "belief-persists",
        "belief-explicit-update",
    ],
)
def test_compiled_constraints_have_exactly_source_legal_models(case):
    inp = fixture(case)
    world = load(inp)
    steps = int(bool(world.scene))
    layout = Layout(world, next(domain_options(inp)), steps)
    engine = SymbolicSMT(layout)
    compile_world(engine)
    actions = [layout.calls[0]] if steps else []
    q = dict(inp["questions"][0], expr=None, given=[], trace=None)
    for bits in itertools.product((False, True), repeat=len(layout.slots)):
        values = {(name, t): set() for name, _, t in layout.slots}
        assignment = dict(zip(layout.aliases.values(), bits, strict=True))
        assignment.update({a: True for a in layout.choices.values()})
        for (name, args, t), bit in zip(layout.slots, bits, strict=True):
            if bit:
                values[name, t].add(args)
        assert engine.accepts(assignment) == legal(inp, q, layout.domains, values, actions)


@pytest.mark.parametrize(
    "change",
    [
        "duplicate",
        "missing-object",
        "quantified",
        "free-variable",
        "compound",
        "double-negation",
        "nested",
        "definition",
        "wrong-type",
        "state-literal",
    ],
)
def test_unsupported_or_malformed_quotations_fail_before_solving(change):
    inp = fixture("quotation-no-truth")
    entries = inp["world"]["entries"]
    quote = next(e for e in entries if e["kind"] == "quotation")
    if change == "duplicate":
        entries.append(copy.deepcopy(quote))
    elif change == "missing-object":
        quote["name"] = "missing"
    elif change == "quantified":
        quote["expr"] = "forall x: Statement . (Holds(x))"
    elif change == "free-variable":
        quote["expr"] = "Holds(x)"
    elif change == "compound":
        quote["expr"] = "P() and P()"
    elif change == "double-negation":
        quote["expr"] = "not not P()"
    elif change == "nested":
        quote["expr"] = "Holds(n)"
    elif change == "definition":
        next(e for e in entries if e.get("name") == "P").update(
            kind="definition", semantics="equivalence", expr="true"
        )
    elif change == "wrong-type":
        quote["expr"] = "P(p)"
    else:
        inp = fixture("belief-persists")
        quote = next(e for e in inp["world"]["entries"] if e["kind"] == "quotation")
        quote["expr"] = "Holds(p)"
    with pytest.raises(Rejected):
        load(inp)
    with pytest.raises(ValueError):
        quotation_registry(inp)


def test_native_idp_preserves_objects_without_asserting_quoted_truth():
    inp = fixture("quotation-no-truth")
    world = load(inp)
    engine = IDP(Layout(world, next(domain_options(inp)), 0))
    compile_world(engine)
    assert len(engine.layout.objects) == 3
    assert len(engine.layout.slots) == 4
    bare = copy.deepcopy(inp)
    bare["world"]["entries"] = [e for e in bare["world"]["entries"] if e["kind"] != "quotation"]
    plain = IDP(Layout(load(bare), next(domain_options(bare)), 0))
    compile_world(plain)
    assert engine.formulas == plain.formulas
    assert engine.layout.source_map()["quotations"] == quotation_registry(inp)


@pytest.mark.parametrize("change", ["drop", "polarity", "identity", "content", "missing-map"])
def test_verification_detects_lost_or_corrupted_quote_metadata(change, tmp_path):
    inp = fixture("quotation-no-truth")
    world = load(inp)
    q = inp["questions"][0]
    domains = next(domain_options(inp))
    layout = Layout(world, domains, 0)
    data = witness(inp, q, domains, {("P", None): {()}, ("Holds", None): set()}, [])
    write(tmp_path / "witness.json", data)
    write(
        tmp_path / "raw-result.json",
        dict(outcome=reference(inp, q)["outcome"], witness_roles=["witness"], solver_called=True),
    )
    path = tmp_path / "context-0/source-map.json"
    mapping = layout.source_map()
    write(path, mapping)
    assert worker.check(inp, 0, tmp_path)["quotation_bindings_checked"] == quotation_registry(inp)
    if change == "drop":
        mapping["quotations"].pop()
    elif change == "polarity":
        mapping["quotations"][0]["positive"] = False
    elif change == "identity":
        mapping["quotations"][0]["object"] = "alias"
    elif change == "content":
        mapping["quotations"][0]["symbol"] = "Holds"
    else:
        path.unlink()
    if change != "missing-map":
        write(path, mapping)
    with pytest.raises(ValueError):
        worker.check(inp, 0, tmp_path)


@pytest.mark.parametrize("change", ["reality", "belief", "claim"])
def test_belief_witness_replay_rejects_actual_world_violations(change):
    inp = fixture("belief-broken", SUITE)
    q = inp["questions"][0]
    domains = next(domain_options(inp))
    values = {
        ("通行", None): set(),
        ("相信", None): {("诺拉", "桥可通"), ("伊沃", "桥不可通")},
        ("声称", None): {("地图", "桥可通")},
    }
    data = witness(inp, q, domains, values, [])
    assert verify(inp, q, data, "witness")
    if change == "reality":
        data["static"]["relations"]["通行"] = [["石桥"]]
    elif change == "belief":
        data["static"]["relations"]["相信"] = []
    else:
        data["static"]["relations"]["声称"] = []
    with pytest.raises(ValueError):
        verify(inp, q, data, "witness")


@pytest.mark.parametrize(
    "case,suite,rule_name",
    [
        ("qualitative-order", SUITE, "传递"),
        ("explicit-truth-bridge", EXTRA, "bridge"),
    ],
)
def test_removing_named_cause_changes_the_same_necessity_question(case, suite, rule_name):
    inp = fixture(case, suite)
    q = inp["questions"][0]
    assert q["mode"] == "necessary"
    assert reference(inp, q)["outcome"]["answer"] is True
    modified = copy.deepcopy(inp)
    entries = modified["world"]["entries"]
    removed = [e for e in entries if e["name"] == rule_name]
    assert len(removed) == 1
    modified["world"]["entries"] = [e for e in entries if e["name"] != rule_name]
    assert reference(modified, q)["outcome"]["answer"] is False
