"""Packaging/protocol checks only. Synthetic artifacts below are not solver results."""

import copy
import hashlib
import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACK = ROOT / "benchmarks/backend-contract-v1"
spec = importlib.util.spec_from_file_location(
    "backend_contract", ROOT / "scripts/check_backend_contract.py"
)
contract = importlib.util.module_from_spec(spec)
# Pydantic resolves postponed annotations through the defining module.
sys.modules[spec.name] = contract
spec.loader.exec_module(contract)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


@pytest.fixture
def pack(tmp_path):
    path = tmp_path / "pack"
    shutil.copytree(PACK, path)
    return path


def rehash_input(pack, case_id, mutate):
    suite = contract.read_json(pack / "suite.json")
    case = next(c for c in suite["cases"] if c["id"] == case_id)
    path = pack / case["input"]
    inp = contract.read_json(path)
    mutate(inp)
    write_json(path, inp)
    case["input_sha256"] = contract.canonical_hash(inp)
    write_json(pack / "suite.json", suite)


def synthetic_run(tmp_path, case_id="heir-open", override=None):
    suite, inputs, expectations = contract.load_suite(PACK)
    case = next(c for c in suite.cases if c.id == case_id)
    inp = inputs[case_id]
    exp = {e.question: e.outcome for e in expectations.items if e.case == case_id}
    results = []
    for index, q in enumerate(inp.questions):
        outcome = override or exp[q.id]
        roles = contract.evidence_roles(q, outcome) | {"run_log"}
        if outcome.status in {"answered", "no_models", "incomplete"}:
            roles.add("translated_input")
        artifacts = []
        for role in sorted(roles):
            name = f"{index}-{role}.json"
            path = tmp_path / name
            content = {"synthetic_test_fixture": True, "role": role}
            if role in {"base_witness", "witness", "counterexample"}:
                # Enough structure to test the envelope. This is deliberately NOT a
                # semantically valid heir model; this checker must not claim it is.
                content = {
                    "format": "pcw-backend-witness-v1",
                    "input_sha256": case.input_sha256,
                    "question": q.id,
                    "domains": {key: [] for key in inp.bounds.objects},
                    "static": {"relations": {}, "integers": {}},
                    "states": [],
                    "actions": [],
                }
            write_json(path, content)
            artifacts.append({
                "role": role, "path": name,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "assurance": "unverified", "verifier": None,
            })
        results.append({
            "case": case_id, "question": q.id, "input_sha256": case.input_sha256,
            "outcome": outcome.model_dump(), "elapsed_ms": 0, "peak_memory_kib": None,
            "evidence": artifacts,
        })
    run = {
        "format": "pcw-backend-results-v1",
        "suite_sha256": contract.canonical_hash(contract.read_json(PACK / "suite.json")),
        "backend": "synthetic-protocol-test-not-a-solver", "backend_version": "test",
        "adapter_revision": "test", "encoding_revision": "test", "translation": "manual",
        "command": ["not-executed"], "environment": "pytest fixture, no solver",
        "wall_seconds_per_question": 1, "memory_mib": 1,
        "selection": [case_id], "results": results,
    }
    path = tmp_path / "results.json"
    write_json(path, run)
    return path, run


def test_prepared_corpus_has_separate_complete_expectations():
    suite, inputs, expected = contract.load_suite(PACK)
    assert suite.status == "prepared-not-run"
    assert len(inputs) == 35
    assert len(expected.items) == 122
    assert len(suite.comparisons) == 15
    for case in suite.cases:
        raw = contract.read_json(PACK / case.input)
        assert "outcome" not in raw and "rationale" not in raw


def test_changed_input_and_semantics_are_detected(pack):
    path = pack / "inputs/key-consume.json"
    inp = contract.read_json(path)
    inp["bounds"]["objects"]["人物"] = 2
    write_json(path, inp)
    with pytest.raises(ValueError, match="Input hash mismatch"):
        contract.load_suite(pack)
    (pack / "SEMANTICS.md").write_text("silently weakened semantics")
    with pytest.raises(ValueError, match="Semantic contract hash mismatch"):
        contract.load_suite(pack)


@pytest.mark.parametrize("change", ["question", "assumption", "bounds"])
def test_rehashed_inputs_cannot_silently_change_comparison_question(pack, change):
    def mutate(inp):
        if change == "question":
            inp["questions"][2]["mode"] = "consistent"
            inp["questions"][2]["trace"] = None
            inp["questions"][2]["given"] = []
        elif change == "assumption":
            inp["questions"][2]["given"][0]["expr"] = "门开(铜门)"
        else:
            inp["bounds"]["objects"]["人物"] = 2
    rehash_input(pack, "key-preserve-effect", mutate)
    with pytest.raises(ValueError, match="Comparison changed"):
        contract.load_suite(pack)


def test_missing_expectation_cannot_be_hidden_by_rehash(pack):
    path = pack / "expectations.json"
    exp = contract.read_json(path)
    exp["items"].pop()
    write_json(path, exp)
    suite = contract.read_json(pack / "suite.json")
    suite["expectations_sha256"] = contract.canonical_hash(exp)
    write_json(pack / "suite.json", suite)
    with pytest.raises(ValueError, match="exactly every question"):
        contract.load_suite(pack)


@pytest.mark.parametrize("bad", [
    {"status": "no_models", "answer": True, "satisfiable": False, "diagnostic": "empty"},
    {"status": "incomplete", "answer": False, "satisfiable": None, "diagnostic": "timeout"},
    {"status": "answered", "answer": None, "satisfiable": True, "diagnostic": None},
])
def test_no_vacuous_answer_or_timeout_as_false(bad):
    with pytest.raises(ValueError):
        contract.Outcome.model_validate(bad)


def test_proposition_verdict_requires_nonempty_context():
    _, inputs, _ = contract.load_suite(PACK)
    q = inputs["heir-open"].questions[1]
    bad = contract.Outcome(status="answered", answer=True, satisfiable=False, diagnostic=None)
    with pytest.raises(ValueError, match="nonempty context"):
        contract.check_question_outcome(q, bad)


def test_synthetic_matching_answers_are_explicitly_unverified(tmp_path):
    path, _ = synthetic_run(tmp_path)
    report = contract.check_results(PACK, path)
    assert report["evidence_semantics_verified"] is False
    assert report["groups"]["core"]["matches_expectation_unverified"] == 2
    assert report["groups"]["core"]["not_run"] > 0


@pytest.mark.parametrize("mutation, message", [
    ("omit", "every question"),
    ("duplicate", "Duplicate results"),
    ("stale_input", "Result input hash"),
    ("stale_suite", "different suite"),
    ("no_exclusion", "Missing evidence roles"),
    ("claim_proof", "verification report"),
])
def test_protocol_failures_even_when_answers_match(tmp_path, mutation, message):
    path, run = synthetic_run(tmp_path)
    if mutation == "omit":
        run["results"].pop()
    elif mutation == "duplicate":
        run["results"].append(copy.deepcopy(run["results"][0]))
    elif mutation == "stale_input":
        run["results"][0]["input_sha256"] = "0" * 64
    elif mutation == "stale_suite":
        run["suite_sha256"] = "0" * 64
    elif mutation == "no_exclusion":
        run["results"][1]["evidence"] = [
            e for e in run["results"][1]["evidence"] if e["role"] != "exclusion"
        ]
    else:
        artifact = run["results"][0]["evidence"][0]
        artifact["assurance"] = "independently_checked"
        artifact["verifier"] = "imagined-checker-v1"
    write_json(path, run)
    with pytest.raises(ValueError, match=message):
        contract.check_results(PACK, path)


def test_tampered_evidence_rejected(tmp_path):
    path, run = synthetic_run(tmp_path)
    artifact = run["results"][0]["evidence"][0]
    (tmp_path / artifact["path"]).write_text("tampered")
    with pytest.raises(ValueError, match="Artifact hash mismatch"):
        contract.check_results(PACK, path)


def test_rehashed_witness_for_different_question_rejected(tmp_path):
    path, run = synthetic_run(tmp_path)
    artifact = next(e for e in run["results"][0]["evidence"] if e["role"] == "witness")
    witness_path = tmp_path / artifact["path"]
    witness = contract.read_json(witness_path)
    witness["question"] = "another-question"
    write_json(witness_path, witness)
    artifact["sha256"] = hashlib.sha256(witness_path.read_bytes()).hexdigest()
    write_json(path, run)
    with pytest.raises(ValueError, match="different input/question"):
        contract.check_results(PACK, path)


@pytest.mark.parametrize("status", ["unsupported", "incomplete", "error"])
def test_support_and_completion_are_not_scored_as_wrong_boolean_answers(tmp_path, status):
    outcome = contract.Outcome(status=status, answer=None, satisfiable=None, diagnostic="test")
    path, _ = synthetic_run(tmp_path, override=outcome)
    report = contract.check_results(PACK, path)["groups"]["core"]
    assert report[status] == 2
    assert not report["matches_expectation_unverified"]
    assert not report["wrong_verdict"]


def test_correct_boundary_diagnostic_is_separate_from_core_coverage(tmp_path):
    path, _ = synthetic_run(tmp_path, case_id="boundary-open-actions")
    report = contract.check_results(PACK, path)["groups"]
    assert report["boundary"]["matches_expectation_unverified"] == 1
    assert not report["core"]["matches_expectation_unverified"]
    assert report["core"]["not_run"] == report["core"]["total"]


def test_temporal_question_requires_explicit_scene_and_step():
    raw = contract.read_json(PACK / "inputs/key-terminal.json")
    raw["questions"][2]["at_step"] = None
    with pytest.raises(ValueError, match="explicit at_step"):
        contract.TrialInput.model_validate(raw)
    raw["world"]["scene"] = None
    with pytest.raises(ValueError, match="explicit scene"):
        contract.TrialInput.model_validate(raw)


def test_history_witness_cannot_omit_states_or_change_recorded_actions(tmp_path):
    _, inputs, _ = contract.load_suite(PACK)
    inp = inputs["key-consume"]
    q = inp.questions[1]
    result = contract.Result(
        case=inp.case, question=q.id, input_sha256="1" * 64,
        outcome=contract.Outcome(status="answered", answer=True, satisfiable=True, diagnostic=None),
        elapsed_ms=0, peak_memory_kib=None, evidence=[],
    )
    witness = {
        "format": "pcw-backend-witness-v1", "input_sha256": "1" * 64, "question": q.id,
        "domains": {"人物": ["阿岚"], "门": ["铜门"]},
        "static": {"relations": {}, "integers": {}},
        "states": [{"relations": {}, "integers": {}}],
        "actions": [a.model_dump() for a in q.trace],
    }
    path = tmp_path / "witness.json"
    write_json(path, witness)
    with pytest.raises(ValueError, match="one more state"):
        contract.check_witness_envelope(inp, q, result, path)
    witness["states"].append(copy.deepcopy(witness["states"][0]))
    witness["actions"][0]["action"] = "等待"
    write_json(path, witness)
    with pytest.raises(ValueError, match="changed the recorded actions"):
        contract.check_witness_envelope(inp, q, result, path)


def test_paths_and_duplicate_json_keys_are_rejected(tmp_path):
    with pytest.raises(ValueError, match="escapes package"):
        contract.contained(tmp_path, "../outside.json")
    path = tmp_path / "duplicate.json"
    path.write_text('{"answer": true, "answer": false}')
    with pytest.raises(ValueError, match="Duplicate JSON key"):
        contract.read_json(path)
