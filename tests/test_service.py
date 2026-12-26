import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

import pytest
from conftest import accepted, payload
from test_semantics import bella, fact

import pcw.service as service
from pcw.models import PCWError, Question, digest, encode
from pcw.presets import BELLA, bella_questions, checks, limits, question
from pcw.service import PCWService


def req(*, required=True, budget=None, expect=True, given=None):
    return {
        "kind": "requirement",
        "name": "保留贝拉不继承的可能",
        "question": question("贝拉可能不继承吗", "not " + BELLA, given=given),
        "profile": "static-v1",
        "limits": budget or limits(),
        "expect": expect,
        "required": required,
    }


def test_same_report_reuses_exact_completed_check_and_keeps_policy(svc, heirs, monkeypatch):
    original = service.check
    calls = []

    def counted(*args):
        calls.append(args[1].name)
        return original(*args)

    monkeypatch.setattr(service, "check", counted)
    requirement = req(expect=False)
    doc = payload(svc, heirs + [bella(), requirement], questions=[requirement["question"]])
    candidate = svc.submit("test", doc)
    report = candidate["report"]
    assert len(calls) == 2
    assert report["reused_checks"] == {"requirements/0/result": "questions/0"}
    assert report["requirements"][0]["result"] == report["questions"][0]
    assert report["requirements"][0]["met"] is False
    assert not report["eligible"]
    assert PCWService(svc.repo.path).candidate("test", candidate["id"])["report"] == report
    svc.submit("test", doc)
    assert len(calls) == 4  # A separate submission must obtain fresh evidence.


@pytest.mark.parametrize("difference", ["limits", "question"])
def test_reuse_never_crosses_limits_or_assumptions(svc, heirs, monkeypatch, difference):
    original = service.check
    calls = []

    def counted(*args):
        calls.append(args[1].name)
        return original(*args)

    monkeypatch.setattr(service, "check", counted)
    requirement = req()
    query = deepcopy(requirement["question"])
    if difference == "limits":
        requirement["limits"] = limits(operations=0)
    else:
        requirement["question"]["given"] = ["false"]
    candidate = svc.submit("test", payload(svc, heirs + [bella(), requirement], questions=[query]))
    assert len(calls) == 3
    assert not candidate["report"]["reused_checks"]
    assert not candidate["report"]["eligible"]


def test_incomplete_check_is_not_reused_for_requirement(svc, heirs, monkeypatch):
    original = service.check
    calls = []

    def interrupted(*args):
        calls.append(args[1].name)
        result = original(*args)
        if len(calls) == 2:
            return result.model_copy(update={
                "state": "incomplete", "answer": None, "satisfiable": None, "witness": None,
            })
        return result

    monkeypatch.setattr(service, "check", interrupted)
    requirement = req()
    candidate = svc.submit("test", payload(
        svc, heirs + [bella(), requirement], questions=[requirement["question"]],
    ))
    report = candidate["report"]
    assert len(calls) == 3
    assert not report["reused_checks"]
    assert report["questions"][0]["state"] == "incomplete"
    assert report["requirements"][0]["met"] is True


def test_reuse_record_cannot_claim_different_or_unfinished_evidence(svc, heirs):
    from pydantic import ValidationError

    from pcw.models import Report

    requirement = req()
    candidate = svc.submit("test", payload(
        svc, heirs + [bella(), requirement], questions=[requirement["question"]],
    ))
    report = deepcopy(candidate["report"])
    report["reused_checks"]["requirements/0/result"] = "consistency"
    with pytest.raises(ValidationError, match="复用检查"):
        Report.model_validate(report)


def test_reopened_accept_replays_bound_questions_and_limits_once(svc, heirs, monkeypatch):
    requirement = req(budget=limits(3, operations=500000), given=["not " + BELLA])
    optional = req(required=False, budget=limits(operations=0))
    optional["name"] = "可选要求"
    doc = payload(
        svc, heirs + [bella(), requirement, optional], cap=4, questions=[question("临时提问", "true")]
    )
    candidate = svc.submit("test", doc)
    assert candidate["report"]["eligible"]
    assert candidate["report"]["requirements"][1]["result"]["state"] == "incomplete"
    calls = []
    check = service.check

    def observed(world, question, limits):
        calls.append((world.profile, question.model_dump(), limits.model_dump()))
        return check(world, question, limits)

    monkeypatch.setattr(service, "check", observed)
    reopened = PCWService(svc.repo.path)
    revision = reopened.accept("test", candidate["id"])["revision"]
    consistency = Question(name="候选整体相容性", mode="consistent")
    assert calls == [
        ("static-v1", consistency.model_dump(), doc["checks"]["limits"]),
        ("static-v1", Question(**requirement["question"]).model_dump(), requirement["limits"]),
        ("static-v1", Question(**optional["question"]).model_dump(), optional["limits"]),
    ]
    calls.clear()
    assert reopened.accept("test", candidate["id"])["revision"] == revision
    assert calls == []
    assert len(reopened.repo.events("test")) == 1


@pytest.mark.parametrize(("mode", "state"), [
    ("consistent", "incomplete"), ("possible", "incomplete"), ("possible", "no_models"),
])
def test_failed_accept_replay_leaves_candidate_pending(svc, heirs, monkeypatch, mode, state):
    # A fresh negative answer only meets expect=False with a satisfiable given-context.
    requirement = req(expect=False, given=[BELLA])
    before = svc.read("test")
    candidate = svc.submit("test", payload(svc, heirs + [bella(), requirement]))
    assert candidate["report"]["eligible"]
    check = service.check

    def interrupted(world, question, limits):
        result = check(world, question, limits)
        if question.mode != mode:
            return result
        answer = False if state == "no_models" else None
        return result.model_copy(update={
            "state": state, "answer": answer, "satisfiable": answer, "witness": None,
        })

    monkeypatch.setattr(service, "check", interrupted)
    reopened = PCWService(svc.repo.path)
    with pytest.raises(PCWError, match="接纳复查未通过") as error:
        reopened.accept("test", candidate["id"])
    assert error.value.diagnostic.code == "not_eligible"
    assert reopened.read("test") == before
    assert reopened.repo.events("test") == []
    assert reopened.candidate("test", candidate["id"]) == candidate
    with reopened.repo.connection() as conn:
        assert conn.execute("SELECT count(*) FROM revisions").fetchone()[0] == 1


def test_entire_lifecycle_persistence_and_provenance(svc):
    empty = svc.read("test")
    initial = svc.submit("test", payload(svc), "agent-writer")
    assert svc.read("test")["revision"] == empty["revision"]
    assert svc.candidate("test")["id"] == initial["id"]
    reopened = PCWService(svc.repo.path)
    after = reopened.accept("test", initial["id"], "test-decider")
    assert len(after["view"]) == 4
    assert [e["name"] for e in after["view"] if e["kind"] == "object"] == ["阿岚"]
    assert all(e["submitted_by"] == "agent-writer" for e in after["view"])
    assert reopened.repo.events("test")[0]["actor"] == "test-decider"
    assert reopened.read("test", empty["revision"])["view"] == []
    assert reopened.accept("test", initial["id"])["revision"] == after["revision"]
    assert len(reopened.repo.events("test")) == 1
    accepted(reopened, [bella()])
    record = reopened.query("test", checks(3, bella_questions()), actor="reader")
    persisted = PCWService(svc.repo.path).repo.query_record(record["id"])
    assert persisted["record"]["queried_by"] == "reader"
    assert [r["answer"] for r in persisted["record"]["results"]] == [True, False, True]


def test_failed_candidate_saved_but_never_partially_accepted(svc):
    accepted(svc)
    before = svc.read("test")
    candidate = svc.submit("test", payload(svc, [fact("false")]))
    assert candidate["report"]["eligible"] is False
    with pytest.raises(PCWError) as exc:
        svc.accept("test", candidate["id"])
    assert exc.value.diagnostic.code == "not_eligible"
    assert svc.read("test") == before
    assert svc.candidate("test")["report"]["consistency"]["state"] == "no_models"
    assert len(svc.repo.events("test")) == 1


def test_invalid_input_does_not_create_candidate_or_change_head(svc):
    before = svc.read("test")
    with pytest.raises(PCWError):
        svc.submit("test", payload(svc, [fact("undeclared(x)")]))
    assert svc.read("test") == before
    with pytest.raises(PCWError, match="没有候选"):
        svc.candidate("test")


def test_stale_base_rejected_both_at_submit_and_accept(svc):
    doc = payload(svc)
    a = svc.submit("test", doc)
    b = svc.submit("test", doc)
    svc.accept("test", a["id"])
    with pytest.raises(PCWError) as exc:
        svc.accept("test", b["id"])
    assert exc.value.diagnostic.code == "stale_base"
    with pytest.raises(PCWError) as exc:
        svc.submit("test", doc)
    assert exc.value.diagnostic.code == "stale_base"
    assert len(svc.repo.events("test")) == 1


def test_concurrent_accepts_have_only_one_winner(svc):
    candidates = [svc.submit("test", payload(svc)) for _ in range(2)]

    def run(ref):
        service = PCWService(svc.repo.path)
        try:
            return service.accept("test", ref)["revision"]
        except PCWError as exc:
            return exc.diagnostic.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, [c["id"] for c in candidates]))
    assert results.count("stale_base") == 1
    assert len(svc.repo.events("test")) == 1


def test_failure_after_revision_insert_rolls_back_everything(svc, monkeypatch):
    candidate = svc.submit("test", payload(svc))
    before = svc.read("test")
    original = svc.repo._insert_revision

    def injected(conn, *args):
        original(conn, *args)
        raise RuntimeError("injected after revision write")

    monkeypatch.setattr(svc.repo, "_insert_revision", injected)
    with pytest.raises(RuntimeError, match="injected"):
        svc.accept("test", candidate["id"])
    assert svc.read("test") == before
    assert svc.repo.events("test") == []
    assert svc.candidate("test")["accepted_revision"] is None
    with svc.repo.connection() as conn:
        assert conn.execute("SELECT count(*) FROM revisions").fetchone()[0] == 1
    monkeypatch.setattr(svc.repo, "_insert_revision", original)
    assert svc.accept("test", candidate["id"])["revision"] != before["revision"]


def test_requirements_are_inherited_but_not_world_axioms(svc, heirs):
    accepted(svc, heirs + [bella(), req()])
    before = svc.read("test")
    c = svc.submit("test", payload(svc, [fact(BELLA, "贝拉继承")]))
    assert c["report"]["consistency"]["answer"] is True
    assert c["report"]["requirements"][0]["met"] is False
    assert not c["report"]["eligible"]  # even though optional questions omitted
    with pytest.raises(PCWError, match="要求"):
        svc.accept("test", c["id"])
    assert svc.read("test") == before
    ref = next(row["ref"] for row in before["view"] if row["kind"] == "requirement")
    doc = payload(
        svc,
        changes=[{"op": "remove", "target": ref}, {"op": "add", "item": fact(BELLA, "贝拉继承")}],
    )
    explicit = svc.submit("test", doc, "test-change-requirement")
    assert explicit["report"]["eligible"]
    after = svc.accept("test", explicit["id"], "test-change-requirement")
    assert not any(row["kind"] == "requirement" for row in after["view"])
    assert svc.candidate("test", explicit["id"])["submission"]["changes"][0]["op"] == "remove"


@pytest.mark.parametrize("required", [True, False])
def test_required_and_optional_incomplete_checks_have_distinct_policy(svc, heirs, required):
    doc = payload(svc, heirs + [bella(), req(required=required, budget=limits(operations=0))])
    c = svc.submit("test", doc)
    assert c["report"]["consistency"]["answer"] is True
    assert c["report"]["requirements"][0]["result"]["state"] == "incomplete"
    assert c["report"]["requirements"][0]["met"] is None
    assert c["report"]["eligible"] is (not required)


def test_optional_question_does_not_block_after_consistency_witness(svc):
    doc = payload(svc, questions=[question("遍历不能完成", "true", "necessary")])
    doc["checks"]["limits"]["max_interpretations"] = 8
    c = svc.submit("test", doc)
    assert c["report"]["consistency"]["answer"] is True
    assert c["report"]["questions"][0]["state"] == "incomplete"
    assert c["report"]["eligible"] is True


def test_inconsistent_given_does_not_satisfy_requirement_expecting_false(svc, heirs):
    c = svc.submit("test", payload(svc, heirs + [bella(), req(expect=False, given=["false"])]))
    assert c["report"]["consistency"]["answer"] is True
    assert c["report"]["requirements"][0]["met"] is False
    assert not c["report"]["eligible"]


def test_positive_negative_add_conflict_but_explicit_replace_works(svc, heirs):
    accepted(svc, heirs + [bella(), fact(BELLA, "身份")])
    old = svc.read("test")
    ref = next(v["ref"] for v in old["view"] if v["name"] == "身份")
    c = svc.submit("test", payload(svc, [fact("not " + BELLA, "相反身份")]))
    assert not c["report"]["eligible"]
    replacement = {"op": "replace", "target": ref, "item": fact("not " + BELLA, "身份")}
    c = svc.submit("test", payload(svc, changes=[replacement]))
    assert c["report"]["eligible"]
    assert c["changes_view"][0]["op"] == "replace"
    assert c["changes_view"][0]["before"] == "继承人(贝拉, 阿岚)"
    assert c["changes_view"][0]["after"] == "not (继承人(贝拉, 阿岚))"
    after = svc.accept("test", c["id"])
    assert next(v for v in after["view"] if v["name"] == "身份")["ref"] == ref
    assert (
        svc.query("test", checks(2, [{"name": "相容", "mode": "consistent"}]))["results"][0][
            "state"
        ]
        == "no_models"
    )
    assert svc.read("test", old["revision"])["snapshot"] == old["snapshot"]


def test_deletion_dependency_and_entire_batch_registration(svc):
    accepted(svc)
    before = svc.read("test")
    relation = next(row["ref"] for row in before["view"] if row["kind"] == "relation")
    constraint = next(row["ref"] for row in before["view"] if row["kind"] == "constraint")
    with pytest.raises(PCWError, match="未声明关系"):
        svc.submit("test", payload(svc, changes=[{"op": "remove", "target": relation}]))
    c = svc.submit(
        "test",
        payload(
            svc,
            changes=[{"op": "remove", "target": relation}, {"op": "remove", "target": constraint}],
        ),
    )
    assert c["report"]["eligible"]
    assert len(svc.accept("test", c["id"])["view"]) == 2


def test_duplicate_modification_and_kind_change_rejected(svc):
    accepted(svc)
    ref = svc.read("test")["view"][0]["ref"]
    with pytest.raises(PCWError, match="同批只能修改一次"):
        svc.submit("test", payload(svc, changes=[{"op": "remove", "target": ref}] * 2))
    with pytest.raises(PCWError, match="保持条目种类"):
        svc.submit(
            "test", payload(svc, changes=[{"op": "replace", "target": ref, "item": fact("true")}])
        )


def test_same_named_worlds_do_not_share_symbols(svc):
    accepted(svc)
    svc.create_world("other", "另一世界", "王国")
    items = [
        {"kind": "type", "name": "人物"},
        {"kind": "relation", "name": "继承人", "temporal": "static", "parameters": []},
        fact("not 继承人()"),
    ]
    accepted(svc, items, world="other")
    assert len(svc.read("test")["view"]) == 4
    r = svc.query("other", checks(3, [question("同名不同意义", "继承人()")]))
    assert r["results"][0]["answer"] is False
    c = svc.candidate("test")
    with pytest.raises(PCWError, match="不属于"):
        svc.accept("other", c["id"])
    with pytest.raises(PCWError, match="不属于"):
        svc.query("other", checks(questions=[question("问", "true")]), candidate=c["id"])


def test_read_is_complete_not_first_fifty_entries(svc):
    items = [{"kind": "type", "name": "人物"}] + [fact("true", f"条件{i}") for i in range(80)]
    accepted(svc, items)
    view = PCWService(svc.repo.path).read("test")
    assert view["complete_snapshot"] and len(view["view"]) == 81
    assert view["view"][-1]["name"] == "条件79"


@pytest.mark.parametrize("field", ["snapshot", "submission", "report"])
def test_persisted_candidate_tampering_rejected(svc, field):
    c = svc.submit("test", payload(svc))
    with svc.repo.connection() as conn:
        stored = json.loads(
            conn.execute("SELECT document FROM candidates WHERE id=?", (c["id"],)).fetchone()[0]
        )
        stored[field]["changed"] = True
        conn.execute("UPDATE candidates SET document=? WHERE id=?", (encode(stored), c["id"]))
    with pytest.raises(PCWError) as exc:
        svc.accept("test", c["id"])
    assert exc.value.diagnostic.code == "evidence_changed"
    assert svc.read("test")["view"] == []


def test_input_change_invalidates_check_binding_even_with_fresh_storage_hash(svc):
    c = svc.submit("test", payload(svc))
    with svc.repo.connection() as conn:
        stored = json.loads(
            conn.execute("SELECT document FROM candidates WHERE id=?", (c["id"],)).fetchone()[0]
        )
        stored["submission"]["checks"]["limits"]["objects"]["人物"] = 4
        conn.execute(
            "UPDATE candidates SET document=?, hash=? WHERE id=?",
            (encode(stored), digest(stored), c["id"]),
        )
    with pytest.raises(PCWError, match="绑定"):
        svc.accept("test", c["id"])


def test_query_given_and_candidate_queries_do_not_change_formal_world(svc, heirs):
    accepted(svc, heirs + [bella()])
    before = svc.read("test")
    c = svc.submit("test", payload(svc, [fact(BELLA)]))
    assert (
        svc.query("test", checks(3, [question("问题", BELLA, "necessary")]), candidate=c["id"])[
            "results"
        ][0]["answer"]
        is True
    )
    assert (
        svc.query("test", checks(3, [question("问题", BELLA, "necessary", [BELLA])]))["results"][0][
            "answer"
        ]
        is True
    )
    assert (
        svc.query("test", checks(3, [question("问题", BELLA, "necessary")]))["results"][0]["answer"]
        is False
    )
    assert svc.read("test") == before


def test_old_or_unrelated_database_is_refused_without_writes(tmp_path):
    path = tmp_path / "old.sqlite3"
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE old_world (value TEXT)")
        conn.execute("INSERT INTO old_world VALUES ('historical')")
    before = path.read_bytes()
    with pytest.raises(PCWError, match="不是当前静态世界库"):
        PCWService(path)
    assert path.read_bytes() == before


def test_init_has_no_domain_seeds_and_environment_is_not_required(tmp_path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    service = PCWService(tmp_path / "empty.sqlite3")
    assert service.repo.worlds() == []
    view = service.create_world("blank", "空白", "模块")
    assert view["view"] == []
    assert view["snapshot"]["entries"] == []


def test_query_record_and_revision_integrity(svc):
    accepted(svc)
    q = svc.query("test", checks(questions=[question("问", "true")]))
    with svc.repo.connection() as conn:
        conn.execute("UPDATE queries SET document='{}' WHERE id=?", (q["id"],))
    with pytest.raises(PCWError, match="查询记录内容"):
        svc.repo.query_record(q["id"])
    revision = svc.read("test")["revision"]
    with svc.repo.connection() as conn:
        conn.execute("UPDATE revisions SET snapshot='{}' WHERE id=?", (revision,))
    with pytest.raises(PCWError, match="版本内容"):
        svc.read("test")


def test_range_change_cannot_be_hidden_in_persistent_requirement(svc, heirs):
    accepted(svc, heirs + [bella(), req()])
    doc = payload(svc, [fact(BELLA)])
    doc["checks"]["limits"]["objects"]["人物"] = 2
    c = svc.submit("test", doc)
    assert c["report"]["requirements"][0]["result"]["limits"]["objects"] == {"人物": 3}
    assert not c["report"]["eligible"]


def test_unsupported_request_profile_does_not_fall_back(svc):
    doc = deepcopy(payload(svc))
    doc["checks"]["profile"] = "lean-auto"
    with pytest.raises(PCWError):
        svc.submit("test", doc)


def test_original_rooms_no_models_regression_blocks_acceptance(svc):
    from pcw.audit import room_cases

    before, after = room_cases()
    accepted(svc, before, cap=1)
    c = svc.submit("test", payload(svc, [after[-1]], cap=1))
    assert c["report"]["consistency"]["state"] == "no_models"
    assert not c["report"]["eligible"]
    with pytest.raises(PCWError, match="暂不可接纳"):
        svc.accept("test", c["id"])
