"""Offline semantic checks for the experiment harness; no backend installations required."""

import copy
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from backend_calibration import encodings, worker  # noqa: E402
from backend_calibration.common import (  # noqa: E402
    SUITE,
    domain_options,
    manual_config,
    read,
    renamed,
    symbol_map,
)
from backend_calibration.semantics import reference, verify, witness  # noqa: E402
from run_backend_calibration import alpha_suite, collect, interrupted  # noqa: E402

SELECTION = read(ROOT / "benchmarks/backend-pilot-v1.json")["phases"][0]["selection"]
EXPECTED = {
    (e["case"], e["question"]): e["outcome"] for e in read(SUITE / "expectations.json")["items"]
}


@pytest.mark.parametrize("case", SELECTION)
@pytest.mark.parametrize("alpha", [False, True])
def test_source_enumeration_matches_frozen_expectations(case, alpha):
    inp = read(SUITE / "inputs" / f"{case}.json")
    if alpha:
        inp = renamed(inp, symbol_map(inp))
    for q in inp["questions"]:
        assert reference(inp, q)["outcome"] == EXPECTED[case, q["id"]]


def key_witness():
    inp = read(SUITE / "inputs/key-consume.json")
    q = inp["questions"][1]
    domains = next(domain_options(inp))
    values = {
        ("持钥匙", 0): {("阿岚", "铜门")},
        ("门开", 0): set(),
        ("持钥匙", 1): set(),
        ("门开", 1): {("铜门",)},
    }
    data = witness(inp, q, domains, values, [dict(action="开门", args=["阿岚", "铜门"])])
    assert verify(inp, q, data, "witness")
    return inp, q, data


@pytest.mark.parametrize(
    "mutation", ["effect", "precondition", "argument", "domain", "length", "binding"]
)
def test_mutated_history_witness_is_rejected(mutation):
    inp, q, data = key_witness()
    if mutation == "effect":
        data["states"][1]["relations"]["持钥匙"] = [["阿岚", "铜门"]]
    elif mutation == "precondition":
        data["states"][0]["relations"]["持钥匙"] = []
    elif mutation == "argument":
        data["actions"][0]["args"] = ["铜门", "阿岚"]
    elif mutation == "domain":
        data["domains"]["人物"] = []
    elif mutation == "length":
        data["states"].pop()
    else:
        data["question"] = "another question"
    with pytest.raises(ValueError):
        verify(inp, q, data, "witness")


def test_wait_does_not_allow_unmentioned_changes():
    inp, q, data = key_witness()
    q = {**q, "trace": [dict(action="等待", args=[])]}
    data["actions"] = copy.deepcopy(q["trace"])
    data["states"][1] = copy.deepcopy(data["states"][0])
    assert verify(inp, q, data, "witness")
    data["states"][1]["relations"]["门开"] = [["铜门"]]
    with pytest.raises(ValueError, match="violates original"):
        verify(inp, q, data, "witness")


def test_outcome_conjunctions_cannot_be_mixed():
    inp = read(SUITE / "inputs/branches-paired.json")
    q = {**inp["questions"][0], "mode": "trace_valid", "trace": [dict(action="进入", args=[])]}
    domains = next(domain_options(inp))
    values = {
        ("位于", 0): {("访客", "门外")},
        ("持有", 0): set(),
        ("位于", 1): {("访客", "红室")},
        ("持有", 1): {("访客", "金签")},
    }
    data = witness(inp, q, domains, values, q["trace"])
    assert verify(inp, q, data, "witness")
    data["states"][1]["relations"]["持有"] = [["访客", "银签"]]
    with pytest.raises(ValueError, match="violates original"):
        verify(inp, q, data, "witness")


def test_derived_self_support_is_rejected():
    inp = read(SUITE / "inputs/ancestor-chain.json")
    q = inp["questions"][0]
    values = {
        ("亲子", None): {("甲", "乙"), ("乙", "丙")},
        ("祖先", None): {("甲", "乙"), ("乙", "丙"), ("甲", "丙")},
    }
    data = witness(inp, q, next(domain_options(inp)), values, [])
    assert verify(inp, q, data, "witness")
    data["static"]["relations"]["祖先"].append(["丁", "丁"])
    with pytest.raises(ValueError, match="least fixed point"):
        verify(inp, q, data, "witness")


def test_terminal_world_has_prefixes_but_no_vacuous_necessity():
    inp = read(SUITE / "inputs/key-terminal.json")
    assert reference(inp, inp["questions"][1])["outcome"]["answer"] is True
    result = reference(inp, inp["questions"][3])
    assert result["counts"]["contexts"] == 0
    assert result["outcome"] == dict(
        status="no_models", answer=None, satisfiable=False, diagnostic="empty_history_context"
    )


def test_manual_translation_rejects_unreviewed_input():
    inp = read(SUITE / "inputs/heir-bella.json")
    assert manual_config(inp)["family"] == "heir"
    assert manual_config(renamed(inp, symbol_map(inp)))["family"] == "heir"
    inp["world"]["entries"][3]["expr"] = "true"
    with pytest.raises(ValueError, match="Only the frozen input"):
        manual_config(inp)


def test_alpha_suite_preserves_before_after_question_and_bound_identity(tmp_path):
    root = alpha_suite(tmp_path, SELECTION)
    suite = read(root / "suite.json")
    assert len(suite["cases"]) == 9
    assert len(suite["comparisons"]) == 3
    assert len(read(root / "expectations.json")["items"]) == 41


@pytest.mark.parametrize(
    "stderr,timeout,expected",
    [
        ("Result: timeout", False, "wall_timeout"),
        ("Result: oom-kill", False, "memory_limit"),
        ("", True, "wall_timeout"),
    ],
)
def test_supervisor_interruption_cannot_produce_false_or_unsat(tmp_path, stderr, timeout, expected):
    inp = read(SUITE / "inputs/heir-bella.json")
    log = dict(returncode=1, stderr=stderr, supervisor_timeout=timeout, elapsed_ms=1000)
    from backend_calibration.common import write

    write(tmp_path / "run-log.json", log)
    result = collect(inp, inp["questions"][0], tmp_path, tmp_path, log)
    assert result["outcome"] == dict(
        status="incomplete", answer=None, satisfiable=None, diagnostic=expected
    )
    assert {e["role"] for e in result["evidence"]} == {"diagnostic", "run_log", "translated_input"}


def test_worker_launch_failure_is_an_error():
    assert (
        interrupted(dict(stderr="service manager unavailable", supervisor_timeout=False))["status"]
        == "error"
    )


def test_backend_unknown_is_incomplete(monkeypatch, tmp_path):
    class Unknown:
        def __init__(self, layout):
            pass

        def solve(self, folder):
            return "unknown", None, "resource limit"

    monkeypatch.setattr(encodings, "SMT", Unknown)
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
            "smt",
            "--output",
            str(tmp_path),
        ],
    )
    worker.main()
    result = read(tmp_path / "raw-result.json")
    assert result["outcome"]["status"] == "incomplete"
    assert result["outcome"]["answer"] is None
    assert result["outcome"]["satisfiable"] is None


@pytest.mark.parametrize("case,index", [("heir-bella", 0), ("key-consume", 2)])
def test_empty_existence_context_has_exclusion_and_no_null_witness(
    monkeypatch, tmp_path, case, index
):
    class Unsat:
        def __init__(self, layout):
            pass

        def expression(self, text, step):
            return None

        def add_constraint(self, expr):
            pass

        def force_action(self, t, call):
            pass

        def solve(self, folder):
            return "unsat", None, ""

    monkeypatch.setattr(encodings, "SMT", Unsat)
    monkeypatch.setitem(sys.modules, "z3", SimpleNamespace(get_version_string=lambda: "test-stub"))
    inp = read(SUITE / "inputs" / f"{case}.json")
    result = worker.solve(inp, inp["questions"][index], "smt", tmp_path)
    assert result["outcome"] == dict(
        status="answered", answer=False, satisfiable=False, diagnostic=None
    )
    assert result["witness_roles"] == []
    assert result["exclusion"] is True
    assert not (tmp_path / "base_witness.json").exists()
