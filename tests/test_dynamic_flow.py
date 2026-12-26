"""Application lifecycle and source-level behavior, with real solvers but no model/network."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from typer.testing import CliRunner

from pcw.app import create_app
from pcw.cli.main import app
from pcw.dynamic_presets import draft, fixture, limits, questions
from pcw.formal.common import digest
from pcw.formal.reference.semantics import reference
from pcw.formal.reference.semantics import verify as source_verify
from pcw.formal.runtime import solve
from pcw.logic.history import input_for
from pcw.logic.world import World
from pcw.models import Entry, PCWError, Question, Snapshot, SolverLimits
from pcw.service import PCWService

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def local_solver(monkeypatch, tmp_path):
    """Only replace OS supervision; exercise the real compiler, IDP, and source verifier."""
    count = 0

    def execute(inp, budget, sources, *, verify_witness=None):
        nonlocal count
        if verify_witness is not None:
            try:
                source_verify(inp, inp["questions"][0], verify_witness, "witness")
                return dict(status="complete", verified=True)
            except ValueError:
                return dict(status="error", verified=False)
        count += 1
        output = tmp_path / f"solve-{count}"
        output.mkdir()
        try:
            return solve(inp, budget, output)
        except TimeoutError as exc:
            return dict(status="incomplete", reason=str(exc))

    monkeypatch.setattr("pcw.formal.supervisor.execute", execute)


def service(tmp_path, name="test"):
    svc = PCWService(tmp_path / "world.sqlite3")
    svc.create_world(name, name, "世界")
    return svc


def start(svc, step="keys-start"):
    c = svc.submit("test", draft(svc.read("test"), step), "test-writer")
    assert c["report"]["eligible"]
    svc.accept("test", c["id"], "test-decider")
    return c


def answers(c):
    return {r["question"]["name"]: r["answer"] for r in c["report"]["questions"]}


def test_keys_persist_same_questions_and_histories_never_become_facts(tmp_path, local_solver):
    svc = service(tmp_path)
    a = start(svc)
    initial = svc.read("test")
    assert initial["snapshot"]["profile"] == "history-v1"
    reopened = PCWService(svc.repo.path)
    b = reopened.submit("test", draft(reopened.read("test"), "keys-preserve"), "test-writer")
    assert answers(a)["开门后仍持钥匙"] is False
    assert answers(b)["开门后仍持钥匙"] is True
    assert answers(a)["连续开门两次"] is answers(b)["连续开门两次"] is False
    assert [r["question"] for r in a["report"]["questions"]] == [
        r["question"] for r in b["report"]["questions"]
    ]
    assert reopened.read("test") == initial
    after = reopened.accept("test", b["id"], "test-decider")
    assert len(after["view"]) == len(initial["view"])
    assert not any(e["kind"] == "history" for e in after["view"])
    record = reopened.query("test", questions("keys"), actor="test-reader")
    assert record["profile"] == "history-v1"
    assert PCWService(svc.repo.path).repo.query_record(record["id"])["record"] == {
        k: v for k, v in record.items() if k != "id"
    }
    assert all(e["submitted_by"] == "test-writer" for e in after["view"])


def test_required_reachability_blocks_only_the_candidate(tmp_path, local_solver):
    svc = service(tmp_path)
    a = start(svc, "branches-start")
    before = svc.read("test")
    doc = draft(before, "branches-gold")
    doc["checks"]["questions"] = []
    c = svc.submit("test", doc)
    assert c["report"]["consistency"]["answer"] is True
    assert c["report"]["requirements"][0]["met"] is False
    with pytest.raises(PCWError, match="要求"):
        svc.accept("test", c["id"])
    assert svc.read("test") == before
    assert answers(a)["红室配银签"] is False
    req = next(e for e in before["view"] if e["kind"] == "requirement")
    doc["changes"].append(dict(op="remove", target=req["ref"]))
    explicit = svc.submit("test", doc)
    assert explicit["report"]["eligible"]
    svc.accept("test", explicit["id"])


@pytest.mark.parametrize(
    "step,expected", [("keys-release", (True, True)), ("keys-unknown", (False, True))]
)
def test_unknown_effects_and_initial_state(tmp_path, local_solver, step, expected):
    svc = service(tmp_path)
    start(svc)
    c = svc.submit("test", draft(svc.read("test"), step))
    a = answers(c)
    assert (a["开门后仍持钥匙"], a["开门后不持钥匙"]) == expected
    assert a["开门记录可补全"] is True
    model = c["report"]["questions"][1]["witness"]
    assert model["states"][0]["持钥匙"] == [["阿岚", "铜门"]]


def test_terminated_prefix_and_no_vacuous_necessity(tmp_path, local_solver):
    svc = service(tmp_path)
    start(svc)
    c = svc.submit("test", draft(svc.read("test"), "keys-terminal"))
    assert c["report"]["eligible"]
    short, exact = c["report"]["questions"]
    assert short["answer"] is True and len(short["witness"]["actions"]) == 1
    assert exact["state"] == "no_models" and exact["answer"] is None
    assert not any(a["action"] == "等待" for a in short["witness"]["actions"])


@pytest.mark.parametrize("field,value", [("max_subchecks", 0), ("max_positions", 0)])
def test_incomplete_candidate_is_saved_but_not_accepted(tmp_path, local_solver, field, value):
    svc = service(tmp_path)
    doc = draft(svc.read("test"), "keys-start")
    doc["checks"]["limits"][field] = value
    c = svc.submit("test", doc)
    assert c["report"]["consistency"]["state"] == "incomplete"
    assert c["report"]["consistency"]["answer"] is None
    with pytest.raises(PCWError):
        svc.accept("test", c["id"])
    assert not svc.read("test")["view"]


@pytest.mark.parametrize(
    "mutation",
    [
        "missing_scene",
        "incomplete_actions",
        "numeric_complete",
        "missing_time",
        "static_modifies",
        "unknown_action",
        "duplicate_parameter",
        "unknown_type",
        "wrong_trace_type",
        "missing_step",
        "step_on_reach",
        "unscoped_assumption",
        "final_on_reach",
        "extra_time",
        "function",
        "no_after_context",
    ],
)
def test_invalid_dynamic_contract_is_not_silently_weakened(tmp_path, mutation):
    svc = service(tmp_path)
    doc = draft(svc.read("test"), "keys-start")
    byname = {x["item"]["name"]: x["item"] for x in doc["changes"]}
    if mutation == "missing_scene":
        doc["changes"] = [x for x in doc["changes"] if x["item"]["kind"] != "scene"]
    elif mutation == "incomplete_actions":
        byname["变化场景"]["actions_complete"] = False
    elif mutation == "numeric_complete":
        byname["变化场景"]["actions_complete"] = 1
    elif mutation == "missing_time":
        byname["初始持钥匙且门关闭"].pop("at")
    elif mutation == "static_modifies":
        byname["持钥匙"]["temporal"] = "static"
    elif mutation == "unknown_action":
        byname["变化场景"]["actions"].append("飞行")
    elif mutation == "duplicate_parameter":
        byname["开门"]["parameters"].append(byname["开门"]["parameters"][0])
    elif mutation == "unknown_type":
        byname["持钥匙"]["parameters"][0]["type"] = "未知"
    elif mutation == "wrong_trace_type":
        doc["checks"]["questions"][1]["trace"][0]["args"] = ["铜门", "阿岚"]
    elif mutation == "missing_step":
        doc["checks"]["questions"] = [dict(name="q", mode="necessary", expr="门开(铜门)")]
    elif mutation == "step_on_reach":
        doc["checks"]["questions"] = [
            dict(name="q", mode="reachable", expr="门开(铜门)", at_step=1, within_steps=2)
        ]
    elif mutation == "unscoped_assumption":
        doc["checks"]["questions"][1]["given"] = ["门开(铜门)"]
    elif mutation == "final_on_reach":
        doc["checks"]["questions"] = [
            dict(
                name="q",
                mode="reachable",
                expr="门开(铜门)",
                within_steps=2,
                given=[dict(at="final", expr="true")],
            )
        ]
    elif mutation == "extra_time":
        doc["checks"]["questions"][1]["given"] = [dict(at="step", step=9, expr="true")]
    elif mutation == "function":
        doc["changes"].append(dict(op="add", item=dict(kind="function", name="整数")))
    elif mutation == "no_after_context":
        byname["开门"]["requires"] = "after(门开(目标门))"
    with pytest.raises(PCWError):
        svc.submit("test", doc)
    assert not svc.read("test")["view"]
    with pytest.raises(PCWError):
        svc.candidate("test")


def test_validated_source_path_points_back_to_the_submission(tmp_path):
    svc = service(tmp_path)
    doc = draft(svc.read("test"), "keys-start")
    index = next(i for i, c in enumerate(doc["changes"]) if c["item"]["kind"] == "action")
    doc["changes"][index]["item"]["requires"] = "未知()"
    with pytest.raises(PCWError) as exc:
        svc.submit("test", doc)
    assert exc.value.diagnostic.path == f"changes[{index}].item.requires"


def test_tampered_history_rejected_on_accept_even_with_new_storage_hash(tmp_path, local_solver):
    svc = service(tmp_path)
    c = svc.submit("test", draft(svc.read("test"), "keys-start"))
    c.pop("accepted_revision")
    c["report"]["consistency"]["witness"]["states"][0]["持钥匙"] = []
    with svc.repo.connection() as conn:
        from pcw.models import encode

        conn.execute(
            "UPDATE candidates SET document=?,hash=? WHERE id=?", (encode(c), digest(c), c["id"])
        )
    with pytest.raises(PCWError, match="见证"):
        svc.accept("test", c["id"])
    assert not svc.read("test")["view"]


def test_same_flow_through_api_and_cli(tmp_path, local_solver):
    svc = service(tmp_path)
    client = TestClient(create_app(svc.repo.path))
    doc = draft(svc.read("test"), "keys-start")
    r = client.post("/worlds/test/candidates", json=doc, headers={"X-PCW-Actor": "test-api"})
    assert r.status_code == 201
    ref = r.json()["id"]
    runner = CliRunner()
    result = runner.invoke(
        app, ["--database", str(svc.repo.path), "accept", "test", "--candidate", ref]
    )
    assert result.exit_code == 0, result.output
    question_file = tmp_path / "query.json"
    assert (
        runner.invoke(
            app, ["questions", "--preset", "keys", "--output", str(question_file)]
        ).exit_code
        == 0
    )
    result = runner.invoke(
        app, ["--database", str(svc.repo.path), "query", "test", str(question_file)]
    )
    assert result.exit_code == 0, result.output
    assert "第 0 步状态" in result.output and "行动 1" in result.output
    assert "开门后仍持钥匙：否" in result.output
    assert client.get("/worlds/test").json()["profile"] == "history-v1"


def test_reference_and_smt_check_the_application_mapping(tmp_path):
    from pcw.formal.encoding import SMT

    data = fixture("branches")
    items = data["items"]
    world = World(
        Snapshot(
            world="check",
            scope="世界",
            entries=[
                Entry(
                    id=str(i),
                    item=item,
                    source_text="",
                    source_path=f"items[{i}]",
                    submitted_by="test",
                )
                for i, item in enumerate(items)
            ],
        )
    )
    for i, raw in enumerate(data["questions"]):
        q = Question.model_validate(raw)
        budget = SolverLimits.model_validate(limits(data["objects"]))
        inp, _ = input_for(world, q, budget)
        folder = tmp_path / str(i)
        folder.mkdir()
        result = solve(inp, budget.model_dump(), folder, backend_class=SMT)
        assert result["outcome"] == reference(inp, inp["questions"][0])["outcome"]


@pytest.mark.parametrize("failure", ["missing", "timeout", "killed"])
def test_supervisor_failure_is_never_a_negative_answer(monkeypatch, failure):
    import subprocess

    from pcw.formal.supervisor import execute

    calls = []

    def run(command, **kwargs):
        calls.append(command)
        if command[0] == "systemctl":
            return subprocess.CompletedProcess(command, 0, "", "")
        if failure == "missing":
            raise FileNotFoundError("no manager")
        if failure == "timeout":
            raise subprocess.TimeoutExpired(command, 1)
        return subprocess.CompletedProcess(command, 137, "", "memory limit")

    monkeypatch.setattr("pcw.formal.supervisor.subprocess.run", run)
    result = execute({}, limits({}), {})
    assert result["status"] == "incomplete" and "outcome" not in result
    if failure == "timeout":
        assert any("--signal=KILL" in c for c in calls)
        assert any("stop" in c for c in calls)


def test_parameter_local_frame_and_unknown_wait_are_verified(tmp_path):
    from pcw.formal.encoding import SMT

    for case in ["key-local-update", "key-unknown", "key-initial-table"]:
        inp = json.loads(
            (ROOT / "benchmarks/backend-contract-v1/inputs" / f"{case}.json").read_text()
        )
        for i, q in enumerate(inp["questions"]):
            one = {**inp, "questions": [q]}
            out = tmp_path / f"{case}-{i}"
            out.mkdir()
            response = solve(one, limits(inp["bounds"]["objects"]), out, backend_class=SMT)
            assert response["outcome"] == reference(one, q)["outcome"]


def test_anonymous_action_arguments_are_evidence_only(tmp_path, local_solver):
    from pcw.logic.history import check
    from pcw.models import HistoryInterpretation

    data = fixture("keys")
    # Keep one named person, permit a second anonymous one, and use an unconditionally enabled action.
    items = [e for e in data["items"] if e["name"] != "全部人物"]
    action = next(e for e in items if e["kind"] == "action" and e["name"] == "开门")
    action["requires"] = "true"
    world = World(
        Snapshot(
            world="anon",
            scope="世界",
            entries=[
                Entry(
                    id=str(i),
                    item=e,
                    source_text="",
                    source_path=f"items[{i}]",
                    submitted_by="test",
                )
                for i, e in enumerate(items)
            ],
        )
    )
    budget = SolverLimits.model_validate(limits({"人物": 2, "门": 1}))
    q = Question(
        name="新增人物也能行动",
        mode="possible",
        at_step=1,
        expr="exists p: 人物 . (p != 阿岚 and not 持钥匙(p, 铜门))",
    )
    result = check(world, q, budget)
    assert result.answer is True
    # Evidence accepts unnamed object tokens; author trace inputs do not.
    doc = result.witness.model_dump()
    doc["actions"][0]["args"] = ["@人物-anonymous0", "铜门"]
    HistoryInterpretation.model_validate(doc)
    with pytest.raises(ValidationError):
        Question(name="bad", mode="trace_valid", trace=doc["actions"])


def test_cli_history_uses_same_anonymous_label_in_domain_state_and_action(tmp_path, local_solver):
    svc = service(tmp_path)
    doc = draft(svc.read("test"), "keys-start")
    doc["changes"] = [
        change for change in doc["changes"] if change["item"]["name"] != "全部人物"
    ]
    doc["checks"]["limits"]["objects"]["人物"] = 2
    doc["checks"]["questions"] = []
    c = svc.submit("test", doc)
    svc.accept("test", c["id"])
    question_file = tmp_path / "query.json"
    question_file.write_text(json.dumps({
        **doc["checks"],
        "questions": [{
            "name": "另一人开门",
            "mode": "possible",
            "at_step": 1,
            "expr": "门开(铜门) and 持钥匙(阿岚, 铜门)",
        }],
    }), encoding="utf-8")
    result = CliRunner().invoke(
        app, ["--database", str(svc.repo.path), "query", "test", str(question_file)]
    )
    assert result.exit_code == 0, result.output
    assert "另一人开门：是" in result.output
    label = "【匿名·人物·1】"
    assert any(label in line for line in result.output.splitlines() if line.startswith("    人物："))
    before, after = result.output.split(f"    行动 1：开门({label}, 铜门)\n")
    assert f"({label}, 铜门)" in before.split("第 0 步状态：", 1)[1]
    assert f"({label}, 铜门)" not in after


def test_false_trace_with_impossible_context_does_not_satisfy_requirement(tmp_path, local_solver):
    svc = service(tmp_path)
    doc = draft(svc.read("test"), "keys-start")
    q = dict(
        name="矛盾记录", mode="trace_valid", trace=[], given=[dict(at="initial", expr="false")]
    )
    doc["changes"].append(
        dict(
            op="add",
            item=dict(
                kind="requirement",
                name="不能靠空上下文通过",
                question=q,
                profile="history-v1",
                limits=doc["checks"]["limits"],
                expect=False,
                required=True,
            ),
        )
    )
    c = svc.submit("test", doc)
    r = c["report"]["requirements"][0]
    assert r["result"]["answer"] is False and r["result"]["satisfiable"] is False
    assert r["met"] is False and c["report"]["eligible"] is False
    shown = CliRunner().invoke(
        app, ["--database", str(svc.repo.path), "candidate", "test", "--ref", c["id"]]
    )
    assert shown.exit_code == 0, shown.output
    assert "指定行动串和假设没有合法补全" in shown.output
    assert "把 trace_valid 的期望设为假无法持续禁止这串行动" in shown.output
