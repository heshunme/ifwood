"""Author lifecycle for definitions; OS isolation alone is replaced for portable tests."""

import copy
import json

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from pcw.app import create_app
from pcw.cli.main import app
from pcw.derived_presets import draft, questions
from pcw.formal.reference.semantics import verify as source_verify
from pcw.formal.runtime import solve
from pcw.models import PCWError, digest, encode
from pcw.service import PCWService


@pytest.fixture
def solver(monkeypatch, tmp_path):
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
        folder = tmp_path / f"solver-{count}"
        folder.mkdir()
        try:
            return solve(inp, budget, folder)
        except TimeoutError as exc:
            return dict(status="incomplete", reason=str(exc))

    monkeypatch.setattr("pcw.formal.supervisor.execute", execute)


def service(tmp_path):
    svc = PCWService(tmp_path / "worlds.sqlite3")
    svc.create_world("test", "定义体验", "世界")
    return svc


def submit(svc, step, *, accept=False):
    c = svc.submit("test", draft(svc.read("test"), step), "test-writer")
    if accept:
        svc.accept("test", c["id"], "test-decider")
    return c


def answers(c):
    return [r["answer"] for r in c["report"]["questions"]]


def test_static_closed_partial_cut_and_reopen_use_same_questions(tmp_path, solver):
    svc = service(tmp_path)
    closed = submit(svc, "roads-start", accept=True)
    head = svc.read("test")
    assert head["profile"] == "defined-static-v1"
    assert not any(e["kind"] == "scene" for e in head["view"])
    assert answers(closed) == [True, False, True, False]
    partial = submit(svc, "roads-partial")
    assert answers(partial) == [True, True, True, True]
    cut = submit(svc, "roads-cut")
    assert answers(cut) == [False, False, True, False]
    assert [r["question"] for r in closed["report"]["questions"]] == [
        r["question"] for r in cut["report"]["questions"]
    ]
    assert svc.read("test") == head
    svc.accept("test", partial["id"])
    reopened = PCWService(svc.repo.path)
    assert len(reopened.read("test")["view"]) == len(head["view"])
    result = reopened.query("test", questions("roads"))
    assert [r["answer"] for r in result["results"]] == answers(partial)
    assert result["results"][1]["witness"]["derived_relations"] == ["连通"]
    assert all(
        e["item"]["kind"] != "table" or e["item"]["symbol"] != "连通"
        for e in reopened.read("test")["snapshot"]["entries"]
    )


def test_definition_edit_rechecks_its_meaning_and_deletion_has_a_source(tmp_path, solver):
    svc = service(tmp_path)
    submit(svc, "roads-start", accept=True)
    view = svc.read("test")
    entry = next(e for e in view["snapshot"]["entries"] if e["item"]["kind"] == "definition")
    item = dict(entry["item"], semantics="equivalence", expr="道路(x, y)", rules=None)
    doc = draft(view, "roads-partial")
    doc["changes"] = [dict(op="replace", target=entry["id"], item=item)]
    changed = svc.submit("test", doc)
    assert answers(changed) == [False, False, True, False]
    doc["changes"] = [dict(op="remove", target=entry["id"])]
    doc["checks"]["profile"] = "static-v1"
    doc["checks"]["limits"] = dict(
        objects={"地点": 4}, max_interpretations=1000, max_operations=10000
    )
    with pytest.raises(PCWError, match="连通"):
        svc.submit("test", doc)


def test_dynamic_recomputation_and_derived_action_precondition(tmp_path, solver):
    svc = service(tmp_path)
    c = submit(svc, "roads-dynamic", accept=True)
    assert answers(c) == [True, False, True, True, False]
    restored = c["report"]["questions"][3]["witness"]
    assert restored["derived_relations"] == ["连通"]
    assert [["甲", "丙"] in s["连通"] for s in restored["states"]] == [True, False, True]
    assert all(
        a["item"]["modifies"] == ["道路(乙, 丙)"]
        for a in c["snapshot"]["entries"]
        if a["item"]["name"] in {"关闭道路", "恢复道路"}
    )


def test_required_derived_condition_blocks_accept_and_cause_restores_it(tmp_path, solver):
    svc = service(tmp_path)
    start = submit(svc, "roads-backup", accept=True)
    before = svc.read("test")
    cut = submit(svc, "roads-remove-backup")
    assert cut["report"]["consistency"]["answer"] is True
    assert cut["report"]["requirements"][0]["met"] is False
    with pytest.raises(PCWError, match="要求"):
        svc.accept("test", cut["id"])
    assert svc.read("test") == before
    restored = submit(svc, "roads-restore-backup")
    assert restored["report"]["requirements"][0]["met"] is True
    assert answers(start) == answers(restored) != answers(cut)
    assert (
        start["report"]["requirements"][0]["result"]["question"]
        == (cut["report"]["requirements"][0]["result"]["question"])
    )


def test_equivalence_recomputes_while_independent_base_record_persists(tmp_path, solver):
    c = submit(service(tmp_path), "titles-start", accept=True)
    assert answers(c) == [True, True, True]
    model = c["report"]["questions"][1]["base_witness"]
    assert model["states"][0]["入门者"] == []
    assert model["states"][1]["入门者"] == [["阿岚"]]
    assert model["states"][0]["荣誉导师"] == model["states"][1]["荣誉导师"] == [["阿岚"]]


@pytest.mark.parametrize("mode", ["witness", "possible", "necessary", "consistent"])
def test_static_definition_questions_preserve_assumptions_and_empty_context(tmp_path, solver, mode):
    svc = service(tmp_path)
    submit(svc, "roads-start", accept=True)
    doc = questions("roads")
    q = dict(name="固定问法", mode=mode, given=["not 连通(甲, 丙)"])
    if mode != "consistent":
        q["expr"] = "连通(丁, 丙)"
    doc["questions"] = [q]
    r = svc.query("test", doc)["results"][0]
    assert r["state"] == "no_models" and r["satisfiable"] is False
    assert r["answer"] is (None if mode == "necessary" else False)
    q["given"] = []
    if mode == "witness":
        assert svc.query("test", doc)["results"][0]["answer"] is False
        q["expr"] = "连通(甲, 丙)"
        assert svc.query("test", doc)["results"][0]["witness"]["relations"]["连通"]
        del q["expr"]
        assert svc.query("test", doc)["results"][0]["answer"] is True


@pytest.mark.parametrize(
    "mutation",
    [
        "negative",
        "equivalence_cycle",
        "unbound",
        "unknown_type",
        "both_bodies",
        "no_body",
        "duplicate_parameter",
        "derived_table",
        "modifies",
        "after",
        "static_reads_state",
        "state_without_scene",
        "static_time",
        "wrong_profile",
        "wrong_budget",
        "function",
    ],
)
def test_invalid_definition_contract_rejected_before_solving(tmp_path, mutation):
    svc = service(tmp_path)
    dynamic = mutation in {"modifies", "after", "static_reads_state"}
    doc = draft(svc.read("test"), "roads-dynamic" if dynamic else "roads-start")
    entries = {e["item"]["name"]: e["item"] for e in doc["changes"]}
    d = entries["连通"]
    if mutation == "negative":
        d["rules"] = ["not 连通(x, y)"]
    elif mutation == "equivalence_cycle":
        d.update(semantics="equivalence", expr="连通(x, y)", rules=None)
    elif mutation == "unbound":
        d["rules"] = ["道路(未知, y)"]
    elif mutation == "unknown_type":
        d["parameters"][0]["type"] = "未知"
    elif mutation == "both_bodies":
        d["expr"] = "true"
    elif mutation == "no_body":
        del d["rules"]
    elif mutation == "duplicate_parameter":
        d["parameters"][1]["name"] = "x"
    elif mutation == "derived_table":
        entries["道路名单"]["symbol"] = "连通"
    elif mutation == "modifies":
        entries["关闭道路"]["modifies"] = ["连通(甲, 丙)"]
    elif mutation == "after":
        entries["关闭道路"]["outcomes"] = ["after(连通(甲, 丙))"]
    elif mutation == "static_reads_state":
        d["temporal"] = "static"
    elif mutation == "state_without_scene":
        d["temporal"] = "derived-state"
    elif mutation == "static_time":
        doc["checks"]["questions"][0]["at_step"] = 0
    elif mutation == "wrong_profile":
        doc["checks"]["profile"] = "history-v1"
    elif mutation == "wrong_budget":
        doc["checks"]["limits"] = dict(
            objects={"地点": 4}, max_interpretations=100, max_operations=100
        )
    elif mutation == "function":
        d["returns"] = "integer"
    with pytest.raises(PCWError):
        svc.submit("test", doc)
    assert not svc.read("test")["view"]


def test_definition_diagnostic_maps_to_original_body(tmp_path):
    svc = service(tmp_path)
    doc = draft(svc.read("test"), "roads-start")
    i = next(i for i, c in enumerate(doc["changes"]) if c["item"]["kind"] == "definition")
    doc["changes"][i]["item"]["rules"] = ["not 连通(x, y)"]
    with pytest.raises(PCWError) as exc:
        svc.submit("test", doc)
    assert exc.value.diagnostic.path == f"changes[{i}].item.rules[0]"


@pytest.mark.parametrize("step", ["roads-start", "roads-dynamic"])
def test_tampered_derived_tables_rejected_at_accept(tmp_path, solver, step):
    svc = service(tmp_path)
    c = submit(svc, step)
    c.pop("accepted_revision")
    model = c["report"]["consistency"]["witness"]
    values = model["relations"] if step == "roads-start" else model["states"][0]
    values["连通"] = []
    with svc.repo.connection() as conn:
        conn.execute(
            "UPDATE candidates SET document=?,hash=? WHERE id=?", (encode(c), digest(c), c["id"])
        )
    with pytest.raises(PCWError, match="见证"):
        svc.accept("test", c["id"])
    assert not svc.read("test")["view"]


@pytest.mark.parametrize("field", ["max_positions", "max_subchecks"])
def test_definition_budget_exhaustion_is_incomplete(tmp_path, solver, field):
    svc = service(tmp_path)
    doc = draft(svc.read("test"), "roads-start")
    doc["checks"]["limits"][field] = 0
    c = svc.submit("test", doc)
    assert c["report"]["consistency"]["state"] == "incomplete"
    assert not c["report"]["eligible"]


def test_asserting_derived_truth_filters_bases_instead_of_writing_the_table(tmp_path, solver):
    svc = service(tmp_path)
    doc = draft(svc.read("test"), "roads-start")
    doc["changes"].append(
        dict(op="add", item=dict(kind="fact", name="丁必须连通丙", expr="连通(丁, 丙)"))
    )
    assert svc.submit("test", doc)["report"]["consistency"]["state"] == "no_models"
    next(c["item"] for c in doc["changes"] if c["item"]["name"] == "道路名单")["complete"] = False
    c = svc.submit("test", doc)
    assert c["report"]["eligible"]
    model = c["report"]["consistency"]["witness"]
    assert ["丁", "丙"] in model["relations"]["连通"]
    assert any(row[0] == "丁" for row in model["relations"]["道路"])


def test_definition_requirement_keeps_satisfiable_context_guard(tmp_path, solver):
    svc = service(tmp_path)
    doc = draft(svc.read("test"), "roads-start")
    doc["changes"].append(
        dict(
            op="add",
            item=dict(
                kind="requirement",
                name="矛盾假设",
                profile="defined-static-v1",
                limits=doc["checks"]["limits"],
                question=dict(
                    name="q", mode="possible", expr="连通(丁, 丙)", given=["not 连通(甲, 丙)"]
                ),
                expect=False,
                required=True,
            ),
        )
    )
    c = svc.submit("test", doc)
    assert c["report"]["consistency"]["answer"] is True
    assert c["report"]["requirements"][0]["met"] is False
    assert not c["report"]["eligible"]


def test_same_definition_flow_through_api_cli_and_saved_query(tmp_path, solver):
    svc = service(tmp_path)
    client = TestClient(create_app(svc.repo.path))
    response = client.post("/worlds/test/candidates", json=draft(svc.read("test"), "roads-start"))
    assert response.status_code == 201
    runner = CliRunner()
    r = runner.invoke(app, ["--database", str(svc.repo.path), "accept", "test", "--latest"])
    assert r.exit_code == 0 and "只读派生" in r.stdout
    file = tmp_path / "query.json"
    r = runner.invoke(app, ["questions", "--preset", "roads", "--output", str(file)])
    assert r.exit_code == 0
    r = runner.invoke(app, ["--database", str(svc.repo.path), "query", "test", str(file)])
    assert r.exit_code == 0 and "派生（只读）" in r.stdout
    assert json.loads(file.read_text()) == questions("roads")


def test_static_requirement_budget_must_be_updated_when_adding_definition(tmp_path, solver):
    svc = service(tmp_path)
    doc = draft(svc.read("test"), "roads-start")
    req = dict(
        kind="requirement",
        name="旧静态要求",
        profile="static-v1",
        limits=dict(objects={"地点": 4}, max_interpretations=1000, max_operations=10000),
        question=dict(name="有路", mode="possible", expr="道路(甲, 乙)"),
        expect=True,
        required=True,
    )
    doc["changes"].append(dict(op="add", item=req))
    with pytest.raises(PCWError, match="defined-static-v1"):
        svc.submit("test", copy.deepcopy(doc))
    req.update(profile="defined-static-v1", limits=doc["checks"]["limits"])
    assert svc.submit("test", doc)["report"]["eligible"]


@pytest.mark.parametrize("kind", ["fact", "constraint"])
@pytest.mark.parametrize("dynamic", [False, True])
def test_omitted_static_scope_is_rechecked_even_when_forged_derived_table_matches_base(
    tmp_path, solver, kind, dynamic
):
    svc = service(tmp_path)
    items = [
        dict(kind="relation", name="P", parameters=[], temporal="static"),
        dict(
            kind="definition",
            name="D",
            parameters=[],
            temporal="static",
            semantics="equivalence",
            expr="P()",
        ),
        dict(kind=kind, name="必须有P", expr="P()"),
    ]
    if dynamic:
        items.append(
            dict(
                kind="scene",
                name="场景",
                step="one-ground-action",
                frame="unmodified-base-locations-persist",
                domain="fixed-within-history",
                actions=[],
                actions_complete=True,
            )
        )
    doc = dict(
        schema_version="pcw-defined-1",
        base=svc.read("test")["revision"],
        scope="世界",
        changes=[dict(op="add", item=e) for e in items],
        checks=dict(
            profile="history-v1" if dynamic else "defined-static-v1",
            limits=dict(
                objects={}, timeout_ms=30000, memory_mib=2048, max_subchecks=100, max_positions=100
            ),
            questions=[],
        ),
    )
    c = svc.submit("test", doc)
    assert c["report"]["eligible"]
    c.pop("accepted_revision")
    model = c["report"]["consistency"]["witness"]
    assert model["relations"] == {"P": [[]], "D": [[]]}
    model["relations"] = {"P": [], "D": []}
    with svc.repo.connection() as conn:
        conn.execute(
            "UPDATE candidates SET document=?,hash=? WHERE id=?", (encode(c), digest(c), c["id"])
        )
    with pytest.raises(PCWError, match="见证"):
        svc.accept("test", c["id"])
    assert not svc.read("test")["view"]


@pytest.mark.parametrize("numeric_in", ["fact", "question"])
def test_legacy_candidate_first_accept_requires_current_language(
    svc, solver, monkeypatch, numeric_in
):
    from pcw.formal.contract import load

    doc = draft(svc.read("test"), "roads-start")
    question = dict(name="对象等式", mode="necessary", expr="甲 = 甲")
    doc["checks"]["questions"] = [question]
    if numeric_in == "fact":
        doc["changes"].append(
            dict(op="add", item=dict(kind="fact", name="旧算式", expr="3 - 1 = 2"))
        )
        path = f"changes[{len(doc['changes']) - 1}].item.expr"
    else:
        question["given"] = ["3 - 1 = 2"]
        path = "checks.questions[0].given[0]"

    # Write an eligible candidate with the original formal grammar and real solver evidence.
    with monkeypatch.context() as legacy:
        legacy.setattr("pcw.logic.history.load", lambda inp, **kw: load(inp))
        candidate = svc.submit("test", doc)
    assert candidate["report"]["eligible"]
    with pytest.raises(PCWError, match="数值") as error:
        svc.accept("test", candidate["id"])
    assert error.value.diagnostic.path == path
    assert svc.candidate("test", candidate["id"])["accepted_revision"] is None
    assert svc.read("test")["revision"] == doc["base"]


def test_read_retry_and_explicitly_revise_legacy_numeric_fact(svc, solver, monkeypatch):
    from pcw.formal.contract import load

    doc = draft(svc.read("test"), "roads-start")
    fact = dict(kind="fact", name="旧算式", expr="3 - 1 = 2")
    doc["changes"].append(dict(op="add", item=fact))
    doc["checks"]["questions"] = []
    with monkeypatch.context() as legacy:
        legacy.setattr("pcw.logic.history.load", lambda inp, **kw: load(inp))
        old = svc.submit("test", doc)
        revision = svc.accept("test", old["id"])["revision"]

    saved = svc.read("test", revision)
    assert svc.accept("test", old["id"]) == saved
    entry = next(e for e in saved["snapshot"]["entries"] if e["item"]["name"] == "旧算式")
    assert entry["item"]["expr"] == fact["expr"]
    doc.update(
        base=revision,
        changes=[dict(op="replace", target=entry["id"], item=dict(fact, expr="甲 != 乙"))],
    )
    fixed = svc.accept("test", svc.submit("test", doc)["id"])
    assert fixed["revision"] != revision
    assert svc.read("test", revision)["snapshot"] == saved["snapshot"]
    query = doc["checks"]
    query["questions"] = [dict(name="旧算式", mode="possible", expr=fact["expr"])]
    with pytest.raises(PCWError, match="数值") as error:
        svc.query("test", query)
    assert error.value.diagnostic.path == "questions[0].expr"
    query["questions"][0]["expr"] = "甲 != 乙"
    assert svc.query("test", query)["results"][0]["answer"] is True
