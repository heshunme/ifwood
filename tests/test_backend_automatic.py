"""Compiler and validation regressions, entirely offline and without backend packages."""

import copy
import itertools
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from backend_automatic import worker  # noqa: E402
from backend_automatic.contract import Rejected, load  # noqa: E402
from backend_automatic.encoding import (  # noqa: E402
    IDP,
    SMT,
    Layout,
    compile_question,
    compile_world,
)
from backend_calibration.common import SUITE, digest, domain_options, read, write  # noqa: E402
from backend_calibration.semantics import legal, reference, witness  # noqa: E402
from run_backend_automatic import alpha_input, alpha_suite, collect  # noqa: E402

SELECTION = read(ROOT / "benchmarks/backend-pilot-v1.json")["phases"][1]["selection"]
CHALLENGES = ROOT / "benchmarks/backend-automatic/challenges"


def fixture(case):
    return read(SUITE / "inputs" / f"{case}.json")


class BooleanEvaluation(SMT):
    """Evaluate compiled constraints directly for one assignment, with no SMT calls."""

    def __init__(self, layout, values, selected=()):
        self.layout, self.values, self.selected, self.constraints = (
            layout,
            values,
            set(selected),
            [],
        )

    def operation(self, op, *args):
        return {
            "true": lambda: True,
            "false": lambda: False,
            "not": lambda: not args[0],
            "and": lambda: all(args),
            "or": lambda: any(args),
            "implies": lambda: not args[0] or args[1],
            "iff": lambda: args[0] == args[1],
            "exists_one": lambda: sum(args) == 1,
        }[op]()

    def atom(self, name, args, step):
        return self.values[self.layout.slot(name, args, step)]

    def choice(self, step, index):
        return (step, index) in self.selected

    def add(self, expr, source):
        self.constraints.append(expr)


@pytest.mark.parametrize(
    "case",
    [
        "key-preserve",
        "key-release",
        "key-readonly",
        "key-unknown",
        "key-local-update",
        "key-initial-table",
        "branches-paired",
        "rooms-conflict",
    ],
)
def test_compiled_world_accepts_exactly_source_legal_assignments(case):
    inp = fixture(case)
    world = load(inp)
    dynamic = bool(world.scene)
    layout = Layout(world, next(domain_options(inp)), int(dynamic))
    q = dict(inp["questions"][0], given=[], trace=None)
    for bits in itertools.product((False, True), repeat=len(layout.slots)):
        assignments = dict(zip(layout.slots, bits, strict=True))
        values = {(n, t): set() for n, _, t in layout.slots}
        for (name, args, step), bit in assignments.items():
            if bit:
                values[name, step].add(args)
        for i in range(len(layout.calls)) if dynamic else [None]:
            engine = BooleanEvaluation(layout, assignments, [(0, i)] if dynamic else [])
            compile_world(engine)
            trace = [layout.calls[i]] if dynamic else []
            assert all(engine.constraints) == legal(inp, q, layout.domains, values, trace)


def test_step_requires_one_action_not_zero_or_two():
    inp = fixture("key-consume")
    world = load(inp)
    layout = Layout(world, next(domain_options(inp)), 1)
    assignments = {slot: True for slot in layout.slots}
    for choices in [[], [(0, 0), (0, 1)]]:
        engine = BooleanEvaluation(layout, assignments, choices)
        compile_world(engine)
        assert not all(engine.constraints)


def test_ground_frames_preserve_permissions_without_forcing_changes():
    inp = fixture("key-local-update")
    inp["world"]["entries"] = [
        e for e in inp["world"]["entries"] if e.get("name") != "两人各持钥匙"
    ]
    action = next(e for e in inp["world"]["entries"] if e.get("name") == "开门")
    action.update(requires="true", outcomes=["true"], modifies=["持钥匙(人, 目标门)"])
    world = load(inp)
    layout = Layout(world, next(domain_options(inp)), 1)
    q = dict(inp["questions"][0], given=[], trace=None)
    for bits in itertools.product((False, True), repeat=len(layout.slots)):
        assignments = dict(zip(layout.slots, bits, strict=True))
        values = {(n, t): set() for n, _, t in layout.slots}
        for (name, args, step), bit in assignments.items():
            if bit:
                values[name, step].add(args)
        for i, call in enumerate(layout.calls):
            engine = BooleanEvaluation(layout, assignments, [(0, i)])
            compile_world(engine)
            assert all(engine.constraints) == legal(inp, q, layout.domains, values, [call])


@pytest.mark.parametrize("case", SELECTION)
def test_frozen_profiles_and_alpha_have_same_typecheck_outcome(case):
    inp = fixture(case)
    alpha, _ = alpha_input(inp)
    expected = {
        "boundary-open-actions": ("unsupported", "incomplete_action_catalogue"),
        "boundary-missing-time": ("invalid_input", "missing_time_context"),
        "boundary-nested-belief": ("unsupported", "nested_quotation"),
    }.get(case)
    for data in [inp, alpha]:
        if expected:
            with pytest.raises(Rejected) as raised:
                load(data)
            assert (raised.value.status, raised.value.code) == expected
            assert worker.diagnostic_basis(data, raised.value.code)
        else:
            world = load(data)
            for i in range(len(data["questions"])):
                world.question(i)


@pytest.mark.parametrize(
    "change,code",
    [
        ("undeclared_type", "unknown_type"),
        ("duplicate", "duplicate_name"),
        ("unknown_call", "unknown_relation"),
        ("wrong_arity", "arity"),
        ("free_variable", "unknown_name"),
        ("wrong_type", "type_mismatch"),
        ("after_in_initial", "invalid_after"),
        ("modify_formula", "invalid_modifies"),
        ("table_scope", "invalid_time_context"),
        ("no_outcomes", "missing_outcome"),
        ("unknown_action", "invalid_action_catalogue"),
        ("missing_bound", "invalid_bounds"),
        ("bad_row", "invalid_table_row"),
        ("extra_field", "invalid_structure"),
    ],
)
def test_invalid_worlds_are_rejected_before_lowering(change, code):
    inp = fixture("key-consume")
    entries = inp["world"]["entries"]
    action = next(e for e in entries if e["kind"] == "action" and e["parameters"])
    fact = next(e for e in entries if e["kind"] == "fact")
    table = next(e for e in entries if e["kind"] == "table")
    if change == "undeclared_type":
        entries[1]["type"] = "不存在"
    elif change == "duplicate":
        entries.append(copy.deepcopy(entries[0]))
    elif change == "unknown_call":
        fact["expr"] = "不存在(阿岚)"
    elif change == "wrong_arity":
        fact["expr"] = "持钥匙(阿岚)"
    elif change == "free_variable":
        fact["expr"] = "持钥匙(x, 铜门)"
    elif change == "wrong_type":
        fact["expr"] = "持钥匙(铜门, 阿岚)"
    elif change == "after_in_initial":
        fact["expr"] = "after(门开(铜门))"
    elif change == "modify_formula":
        action["modifies"] = ["not 门开(目标门)"]
    elif change == "table_scope":
        table["at"] = "initial"
    elif change == "no_outcomes":
        action["outcomes"] = []
    elif change == "unknown_action":
        inp["world"]["scene"]["actions"].append("未定义行动")
    elif change == "missing_bound":
        del inp["bounds"]["objects"]["人物"]
    elif change == "bad_row":
        table["rows"] = [["铜门"]]
    else:
        action["silently_ignore_me"] = True
    with pytest.raises(Rejected) as raised:
        load(inp)
    assert raised.value.code == code


@pytest.mark.parametrize("field", ["args", "action"])
def test_invalid_fixed_trace_is_not_reinterpreted(field):
    inp = fixture("key-consume")
    inp["questions"][1]["trace"][0][field] = ["铜门", "阿岚"] if field == "args" else "未声明行动"
    with pytest.raises(Rejected):
        load(inp).question(1)


@pytest.mark.parametrize(
    "capability,code",
    [
        ("new-feature", "unsupported_feature"),
        ("module", "invalid_module"),
        ("function", "invalid_structure"),
    ],
)
def test_extensions_cannot_be_silently_discarded(capability, code):
    inp = fixture("heir-bella")
    if capability == "new-feature":
        inp["features"].append("future-capability")
    elif capability == "module":
        inp["world"]["modules"] = [{"name": "outside"}]
    elif capability == "function":
        inp["world"]["entries"].append({"kind": "function", "name": "库存"})
    with pytest.raises(Rejected) as raised:
        load(inp)
    assert raised.value.status == (
        "invalid_input" if capability in {"module", "function"} else "unsupported"
    )
    assert raised.value.code == code


@pytest.mark.parametrize(
    "path", sorted((CHALLENGES / "inputs").glob("*.json")), ids=lambda p: p.stem
)
def test_additional_combinations_have_independent_reference_answers(path):
    inp = read(path)
    expected = {
        (e["case"], e["question"]): e["outcome"]
        for e in read(CHALLENGES / "expectations.json")["items"]
    }
    world = load(inp)
    for i, q in enumerate(inp["questions"]):
        world.question(i)
        assert reference(inp, q)["outcome"] == expected[inp["case"], q["id"]]


def idp_formulas(inp):
    world = load(inp)
    world.question(0)
    engine = IDP(Layout(world, next(domain_options(inp)), 0))
    compile_world(engine)
    compile_question(engine, 0, "context")
    return engine.declarations, engine.formulas


def test_translation_is_deterministic_and_cannot_read_case_catalogs(monkeypatch):
    inp = fixture("heir-bella")
    original = copy.deepcopy(inp)
    expected = idp_formulas(inp)

    def forbidden(*args, **kwargs):
        raise AssertionError("Compiler attempted file access")

    monkeypatch.setattr(Path, "read_text", forbidden)
    monkeypatch.setattr(Path, "read_bytes", forbidden)
    assert idp_formulas(inp) == expected
    inp["case"] = "unseen_identity"
    inp["questions"][0]["id"] = "unrelated label"
    assert idp_formulas(inp) == expected
    inp["case"] = original["case"]
    inp["questions"][0]["id"] = original["questions"][0]["id"]
    assert inp == original


def test_alpha_suite_preserves_all_fixed_comparisons(tmp_path):
    root = alpha_suite(tmp_path, SELECTION)
    assert len(read(root / "suite.json")["cases"]) == 22
    assert len(read(root / "expectations.json")["items"]) == 83
    load(read(root / "inputs/heir-bella.json"))
    with pytest.raises(Rejected, match="statement arguments"):
        load(read(root / "inputs/boundary-nested-belief.json"))


def test_unknown_is_incomplete_and_records_backend_entry(monkeypatch, tmp_path):
    monkeypatch.setattr(IDP, "solve", lambda self, path: ("unknown", None, "resource limit"))
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "worker",
            "--input",
            str(SUITE / "inputs/heir-bella.json"),
            "--question",
            "0",
            "--route",
            "idp",
            "--output",
            str(tmp_path),
        ],
    )
    worker.main()
    result = read(tmp_path / "raw-result.json")
    assert result["outcome"]["status"] == "incomplete"
    assert result["outcome"]["answer"] is None
    assert result["solver_called"] is True


def test_rejected_input_never_constructs_backend(monkeypatch, tmp_path):
    def forbidden(*args, **kwargs):
        raise AssertionError("Backend was entered")

    monkeypatch.setattr(worker, "IDP", forbidden)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "worker",
            "--input",
            str(SUITE / "inputs/boundary-open-actions.json"),
            "--question",
            "0",
            "--route",
            "idp",
            "--output",
            str(tmp_path),
        ],
    )
    worker.main()
    raw = read(tmp_path / "raw-result.json")
    assert raw["outcome"]["diagnostic"] == "incomplete_action_catalogue"
    assert raw["solver_called"] is False
    assert read(tmp_path / "diagnostic.json")["original_input"] == fixture("boundary-open-actions")


def test_interruption_preserves_deterministic_provenance(tmp_path):
    inp = fixture("heir-bella")
    log = dict(returncode=1, stderr="Result: timeout", supervisor_timeout=False, elapsed_ms=1000)
    write(tmp_path / "run-log.json", log)
    result = collect(inp, inp["questions"][0], tmp_path, tmp_path, log)
    assert result["outcome"]["status"] == "incomplete"
    assert read(tmp_path / "translated-input.json")["translation"] == "deterministic"


@pytest.mark.parametrize("explicit_null", [False, True])
def test_static_formula_without_time_is_still_checked(explicit_null, tmp_path):
    inp = read(CHALLENGES / "inputs/nullary.json")
    fact = dict(kind="fact", name="on", expr="v0()")
    if explicit_null:
        fact["at"] = None
    inp["world"]["entries"].append(fact)
    world = load(inp)
    q = world.question(0)
    data = witness(inp, q, {}, {("v0", None): {()}}, [])
    write(tmp_path / "witness.json", data)
    write(
        tmp_path / "raw-result.json",
        dict(
            outcome=dict(status="answered", answer=True, satisfiable=True, diagnostic=None),
            witness_roles=["witness"],
        ),
    )
    assert worker.check(inp, 0, tmp_path)["semantic_verification_passed"]
    data["static"]["relations"]["v0"] = []
    write(tmp_path / "witness.json", data)
    with pytest.raises(ValueError):
        worker.check(inp, 0, tmp_path)


def test_shadowing_records_limits_of_additional_static_oracle(tmp_path):
    inp = read(CHALLENGES / "inputs/private-name-collision.json")
    q = inp["questions"][1]
    data = witness(inp, q, {"D0": ["o0", "o1"]}, {("q0", None): {("o0",)}}, [])
    write(tmp_path / "base_witness.json", data)
    write(
        tmp_path / "raw-result.json",
        dict(
            outcome=dict(status="answered", answer=True, satisfiable=True, diagnostic=None),
            witness_roles=["base_witness"],
        ),
    )
    result = worker.check(inp, 1, tmp_path)
    assert result["semantic_verification_passed"]
    assert result["existing_static_reference"] is None
    assert "shadowing" in result["existing_static_skip"]
    assert result["input_sha256"] == digest(inp)


@pytest.mark.parametrize("case", ["heir-closed", "rooms-conflict"])
def test_empty_consistency_translates_static_oracle_status_without_changing_answer(case, tmp_path):
    inp = fixture(case)
    write(
        tmp_path / "raw-result.json",
        dict(
            outcome=dict(status="answered", answer=False, satisfiable=False, diagnostic=None),
            witness_roles=[],
        ),
    )
    result = worker.check(inp, 0, tmp_path)
    assert result["semantic_verification_passed"]
    assert result["existing_static_raw"]["status"] == "no_models"
    assert result["existing_static_reference"]["status"] == "answered"
    assert result["existing_static_reference"]["answer"] is False


@pytest.mark.parametrize("index", [0, 1, 2])
def test_empty_world_keeps_consistency_possibility_and_necessity_distinct(index, tmp_path):
    inp = read(CHALLENGES / "inputs/two-complete-tables.json")
    outcome = dict(
        status="answered" if index == 0 else "no_models",
        answer=False if index == 0 else None,
        satisfiable=False,
        diagnostic=None if index == 0 else "empty_context",
    )
    write(tmp_path / "raw-result.json", dict(outcome=outcome, witness_roles=[]))
    result = worker.check(inp, index, tmp_path)
    assert result["semantic_verification_passed"]
    assert result["existing_static_raw"]["status"] == "no_models"
    assert result["existing_static_raw"]["answer"] is (None if index == 1 else False)
    assert result["existing_static_reference"] == outcome
