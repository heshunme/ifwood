import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_dynamic_flow import local_solver  # noqa: F401
from typer.testing import CliRunner

from pcw.app import create_app
from pcw.cli.main import app
from pcw.presets import bella_questions, checks, draft
from pcw.service import PCWService

runner = CliRunner()


def invoke(db, *args, json_output=True):
    options = ["--database", str(db)] + (["--json"] if json_output else [])
    return runner.invoke(app, options + list(args))


def data(result):
    assert result.exit_code == 0, result.output + str(result.exception)
    return json.loads(result.output)


def plain(db, *args):
    result = invoke(db, *args, json_output=False)
    assert result.exit_code == 0, result.output + str(result.exception)
    return result.output


def test_cli_guided_flow_can_close_and_resume(tmp_path):
    db = tmp_path / "worlds.sqlite3"
    for step in ("existence", "add-bella", "choose-bella"):
        path = tmp_path / f"{step}.json"
        assert data(invoke(db, "preset", "practice", step, "--output", str(path)))["step"] == step
        candidate = data(invoke(db, "submit", "practice", str(path)))
        assert candidate["report"]["eligible"]
        data(invoke(db, "accept", "practice", "--latest"))
    # A conflicting addition remains a persisted candidate, not accepted history.
    bad = tmp_path / "conflict.json"
    data(invoke(db, "preset", "practice", "conflict", "--output", str(bad)))
    assert not data(invoke(db, "submit", "practice", str(bad)))["report"]["eligible"]
    pending = plain(db, "candidate", "practice")
    assert "本次修改（尚未写入正式世界）" in pending
    assert "接纳资格：暂不可接纳。" in pending
    assert "整体相容性未取得合法见证" in pending
    assert invoke(db, "accept", "practice", "--latest").exit_code == 2
    path = tmp_path / "replace.json"
    data(invoke(db, "preset", "practice", "replace-bella", "--output", str(path)))
    assert data(invoke(db, "submit", "practice", str(path)))["report"]["eligible"]
    after = data(invoke(db, "accept", "practice", "--latest"))
    assert len(after["view"]) == 6
    queryfile = tmp_path / "query.json"
    data(invoke(db, "questions", "--output", str(queryfile), "--cap", "3"))
    results = data(invoke(db, "query", "practice", str(queryfile)))
    assert [r["answer"] for r in results["results"]] == [False, False, True]
    # Plain output uses content names and visible scope, not only opaque references.
    rendered = plain(db, "query", "practice", str(queryfile))
    assert "贝拉可能继承吗：否" in rendered
    assert "对象上限" in rendered
    assert len(data(invoke(db, "history", "practice"))) == 4


def test_cli_candidate_displays_linked_revision_after_head_advances(tmp_path):
    db = tmp_path / "db.sqlite3"
    path = tmp_path / "submit.json"
    data(invoke(db, "preset", "w", "existence", "--output", str(path)))
    submitted = plain(db, "submit", "w", str(path))
    assert "本次修改（尚未写入正式世界）" in submitted
    assert "接纳资格：可以接纳。" in submitted
    assert "accept --latest" in submitted
    assert plain(db, "candidate", "w") == submitted
    pending = data(invoke(db, "candidate", "w"))
    assert pending["accepted_revision"] is None

    accepted = data(invoke(db, "accept", "w", "--latest"))
    reopened = plain(db, "candidate", "w")
    assert f"本次修改（已接纳，写入修订 {accepted['revision']}）" in reopened
    assert "提交时的接纳资格检查：通过。" in reopened
    for misleading in ("尚未写入正式世界", "可以接纳", "accept --latest"):
        assert misleading not in reopened
    assert data(invoke(db, "candidate", "w")) == {
        **pending, "accepted_revision": accepted["revision"]
    }

    next_path = tmp_path / "next.json"
    data(invoke(db, "preset", "w", "add-bella", "--output", str(next_path)))
    plain(db, "submit", "w", str(next_path))
    newer = data(invoke(db, "accept", "w", "--latest"))
    assert data(invoke(db, "show", "w"))["head"] == newer["revision"] != accepted["revision"]
    assert plain(db, "candidate", "w", "--ref", pending["id"]) == reopened


@pytest.mark.parametrize("legacy", [False, True])
def test_cli_requirement_retarget_shows_both_questions(tmp_path, monkeypatch, legacy):
    db = tmp_path / "db.sqlite3"
    path = tmp_path / "submit.json"
    initial = data(invoke(db, "create-world", "w", "--scope", "M"))
    limits = {"objects": {}, "max_interpretations": 4, "max_operations": 100}
    checks = {"profile": "static-v1", "limits": limits}
    question = {"name": "允许开门", "mode": "possible", "expr": "开门()"}
    requirement = {
        **checks, "kind": "requirement", "name": "承诺",
        "question": question, "required": True, "expect": True,
    }
    items = [
        {"kind": "relation", "name": "开门", "temporal": "static", "parameters": []},
        requirement,
    ]
    path.write_text(json.dumps({
        "scope": "M", "base": initial["revision"], "checks": checks,
        "changes": [{"op": "add", "item": item} for item in items],
    }), encoding="utf-8")
    plain(db, "submit", "w", str(path))
    accepted = data(invoke(db, "accept", "w", "--latest"))
    ref = next(row["ref"] for row in accepted["view"] if row["name"] == "承诺")
    path.write_text(json.dumps({
        "scope": "M", "base": accepted["revision"], "checks": checks,
        "changes": [
            {"op": "add", "item": {"kind": "constraint", "name": "闭门", "expr": "not 开门()"}},
            {
                "op": "replace", "target": ref,
                "item": {**requirement, "question": {**question, "expr": "true"}},
            },
        ],
    }), encoding="utf-8")

    with monkeypatch.context() as patch:
        if legacy:
            patch.setattr(
                "pcw.logic.world.requirement_meaning",
                lambda _: "必需要求：允许开门，期望 True，固定范围 {}。",
            )
        submitted = plain(db, "submit", "w", str(path))

    reopened = plain(db, "candidate", "w")
    candidate = data(invoke(db, "candidate", "w"))
    change = candidate["changes_view"][-1]
    assert candidate["report"]["eligible"]
    assert (change["before"] == change["after"]) is legacy
    if not legacy:
        assert reopened == submitted
    details = "必需要求「允许开门」｜期望 True｜模式 possible｜正文 "
    assert f"原内容：{details}开门()" in reopened
    assert f"新内容：{details}true" in reopened
    assert "profile static-v1｜预算 objects={}，max_interpretations=4，max_operations=100" in reopened
    path.write_text(json.dumps({**checks, "questions": [question]}), encoding="utf-8")
    query = data(invoke(db, "query", "w", str(path), "--candidate", candidate["id"]))
    assert query["results"][0]["answer"] is False


def test_cli_query_distinguishes_objects_and_displays_actual_relation_arguments(tmp_path):
    db = tmp_path / "db.sqlite3"
    path = tmp_path / "input.json"
    initial = data(invoke(db, "create-world", "w", "--scope", "M"))
    names = ("未命名人1", "未命名人2")
    items = [
        {"kind": "type", "name": "人"},
        {"kind": "type", "name": "人2"},
        *({"kind": "object", "name": name, "type": "人"} for name in names),
        {
            "kind": "relation", "name": "P", "temporal": "static",
            "parameters": [{"name": "x", "type": "人"}],
        },
        {"kind": "fact", "name": "f", "expr": "not P(未命名人1) and not P(未命名人2)"},
    ]
    checks = {
        "profile": "static-v1",
        "limits": {
            "objects": {"人": 4, "人2": 1},
            "max_operations": 10000,
            "max_interpretations": 100,
        },
        "questions": [],
    }
    path.write_text(json.dumps({
        "base": initial["revision"],
        "scope": "M",
        "changes": [{"op": "add", "item": item} for item in items],
        "checks": checks,
    }), encoding="utf-8")
    plain(db, "submit", "w", str(path))
    accepted = data(invoke(db, "accept", "w", "--latest"))
    checks["questions"] = [
        {
            "name": "匿名者可有P",
            "mode": "possible",
            "expr": "exists x:人 . (P(x) and exists y:人 . "
                    "(y != 未命名人1 and y != 未命名人2 and y != x and not P(y)) "
                    "and exists z:人2 . (z = z))",
        },
        {"name": "具名者可有P", "mode": "possible", "expr": "P(未命名人1)"},
    ]
    path.write_text(json.dumps(checks), encoding="utf-8")
    results = data(invoke(db, "query", "w", str(path)))["results"]
    assert [row["answer"] for row in results] == [True, False]
    witness = results[0]["witness"]
    owners = {token: name for name, token in witness["named_objects"].items()}
    people = witness["domains"]["人"]
    anonymous = [token for token in people if token not in owners]
    assert len(anonymous) == 2 and len(witness["domains"]["人2"]) == 1
    (p_arg,), = witness["relations"]["P"]
    assert p_arg in anonymous

    output = plain(db, "query", "w", str(path))
    positive, negative = output.split("具名者可有P：否", 1)
    assert "匿名者可有P：是" in positive and "P 为真：无" in negative
    people_line = next(line for line in positive.splitlines() if line.startswith("    人："))
    labels = people_line.removeprefix("    人：").split("、")
    by_token = dict(zip(people, labels, strict=True))
    assert all(by_token[token] == name for token, name in owners.items())
    assert [by_token[token] for token in anonymous] == ["【匿名·人·1】", "【匿名·人·2】"]
    assert "    人2：【匿名·人2·1】\n" in positive
    assert f"    P 为真：({by_token[p_arg]})\n" in positive
    world = data(invoke(db, "show", "w"))
    assert world["head"] == accepted["revision"]
    assert {entry["name"] for entry in world["view"] if entry["kind"] == "object"} == set(names)


def query_ref(output: str) -> str:
    line = next(line for line in output.splitlines() if line.startswith("查询引用："))
    return line.removeprefix("查询引用：")


def test_cli_record_reopens_original_revision_without_solving(tmp_path, svc, monkeypatch):
    db = svc.repo.path
    for step in ("existence", "add-bella"):
        candidate = svc.submit("test", draft(svc.read("test"), step))
        original = svc.accept("test", candidate["id"])
    path = tmp_path / "query.json"
    question = {**bella_questions()[1], "given": ["not 继承人(阿岚, 阿岚)"]}
    path.write_text(json.dumps(checks(3, [question])))
    fresh = plain(db, "query", "test", str(path))
    ref = query_ref(fresh)
    assert f"世界：test｜查询目标：修订 {original['revision']}" in fresh
    assert "profile static-v1｜对象上限 {'人物': 3}" in fresh
    assert "模式 necessary｜正文 继承人(贝拉, 阿岚)" in fresh
    assert "临时假设：not 继承人(阿岚, 阿岚)" in fresh
    assert "贝拉必然继承吗：否" in fresh and "命题不成立的反例" in fresh
    assert "【匿名·人物·1】" in fresh
    assert f"record {ref}" in fresh and "--json" in fresh

    chosen = svc.submit("test", draft(original, "choose-bella"))
    newer = svc.accept("test", chosen["id"])
    assert "贝拉必然继承吗：是" in plain(db, "query", "test", str(path))

    def unexpected(*args, **kwargs):
        pytest.fail("record must only read the stored query")

    monkeypatch.setattr("pcw.service.check", unexpected)
    monkeypatch.setattr(type(svc.repo), "world", unexpected)
    monkeypatch.setattr(type(svc.repo), "save_query", unexpected)
    reopened = plain(db, "record", ref)
    assert "重读已保存的查询，未重新计算" in reopened
    assert newer["revision"] not in reopened
    assert fresh.splitlines()[1:] == reopened.splitlines()[1:]


@pytest.mark.usefixtures("local_solver")
def test_cli_record_keeps_candidate_trace_distinct_from_witness(tmp_path, svc):
    db = svc.repo.path
    doc = draft(svc.read("test"), "keys-start")
    doc["checks"]["questions"] = []
    candidate = svc.submit("test", doc)
    open_door = {"action": "开门", "args": ["阿岚", "铜门"]}
    questions = [
        {
            "name": "等候再开门", "mode": "trace_valid",
            "trace": [{"action": "等待", "args": []}, open_door],
            "given": [
                {"at": "initial", "expr": "not 门开(铜门)"},
                {"at": "final", "expr": "门开(铜门)"},
            ],
        },
        {"name": "原地", "mode": "trace_valid", "trace": []},
        {"name": "初态", "mode": "possible", "at_step": 0, "expr": "门开(铜门)"},
        {"name": "不行动", "mode": "reachable", "within_steps": 0, "expr": "门开(铜门)"},
        {"name": "连续开门", "mode": "trace_valid", "trace": [open_door, open_door]},
    ]
    path = tmp_path / "query.json"
    path.write_text(json.dumps({**doc["checks"], "questions": questions}))
    fresh = plain(db, "query", "test", str(path), "--candidate", candidate["id"])
    ref = query_ref(fresh)
    svc.accept("test", candidate["id"])
    reopened = plain(db, "record", ref)
    assert fresh.splitlines()[1:] == reopened.splitlines()[1:]
    assert f"查询目标：候选 {candidate['id']}" in reopened
    assert "profile history-v1" in reopened
    assert "模式 trace_valid｜指定行动串 [等待() → 开门(阿岚, 铜门)]" in reopened
    assert "临时假设：initial: not 门开(铜门)；final: 门开(铜门)" in reopened
    assert "30000 毫秒 / 2048 MiB" in reopened
    assert "100 次子检查、4096 个展开位置" in reopened
    assert "行动 2：开门(阿岚, 铜门)" in reopened
    assert "第 2 步状态：" in reopened and "门开 为真：(铜门)" in reopened
    assert "指定行动串 []" in reopened
    assert "模式 possible｜正文 门开(铜门)｜第 0 步" in reopened
    assert "模式 reachable｜正文 门开(铜门)｜0 步以内" in reopened
    impossible = reopened.split("连续开门：否", 1)[1]
    assert "指定行动串 [开门(阿岚, 铜门) → 开门(阿岚, 铜门)]" in impossible
    assert "行动 1：" not in impossible and "见证" not in impossible
    assert "solver_evidence" not in reopened
    saved = data(invoke(db, "record", ref))
    assert saved["record"]["results"][0]["solver_evidence"]["status"] == "complete"


@pytest.mark.parametrize(
    ("operations", "state", "label"),
    [(0, "incomplete", "计算未完成"), (100, "no_models", "此范围内没有合法情形")],
)
def test_cli_record_preserves_unanswered_results_and_json(tmp_path, svc, operations, state, label):
    db = svc.repo.path
    path = tmp_path / "query.json"
    path.write_text(json.dumps({
        "profile": "static-v1",
        "limits": {"objects": {}, "max_interpretations": 4, "max_operations": operations},
        "questions": [{"name": "矛盾前提", "mode": "necessary", "expr": "true", "given": ["false"]}],
    }))
    query = data(invoke(db, "query", "test", str(path)))
    assert "world" not in query and "record" not in query
    assert query["results"][0]["state"] == state
    ref = query["id"]
    assert data(invoke(db, "record", ref)) == {
        "id": ref, "world": "test", "target": query["target"],
        "record": {k: v for k, v in query.items() if k != "id"},
    }
    reopened = plain(db, "record", ref)
    assert f"矛盾前提：尚不能回答（{label}）" in reopened
    assert f"预算：4 份解释 / {operations} 次操作" in reopened
    assert "见证" not in reopened and "反例" not in reopened


def test_cli_demo_and_machine_schemas_are_offline(tmp_path):
    db = tmp_path / "demo.sqlite3"
    result = data(invoke(db, "demo"))
    assert [r["answer"] for r in result["queries"][0]["results"]] == [True, False, True]
    assert [r["answer"] for r in result["queries"][1]["results"]] == [True, True, False]
    assert "not owner experience" in result["provenance"]
    schema = data(invoke(db, "schema"))
    assert "base" in schema["required"]
    assert schema["additionalProperties"] is False
    assert "questions" in data(invoke(db, "schema", "query"))["properties"]
    assert len(data(invoke(db, "worlds"))) == 1


def test_explicit_base_and_selection_are_required(tmp_path):
    db = tmp_path / "db.sqlite3"
    data(invoke(db, "create-world", "test"))
    assert invoke(db, "accept", "test").exit_code == 2
    assert invoke(db, "accept", "test", "--latest", "--candidate", "arbitrary").exit_code == 2
    path = tmp_path / "input.json"
    path.write_text('{"changes": []}')
    assert invoke(db, "submit", "test", str(path)).exit_code == 2


def test_presets_never_overwrite_user_files(tmp_path):
    db = tmp_path / "db.sqlite3"
    path = tmp_path / "existing.json"
    path.write_text("owner data")
    result = invoke(db, "preset", "test", "existence", "--output", str(path))
    assert result.exit_code == 2
    assert path.read_text() == "owner data"


@pytest.mark.parametrize("json_output", [False, True])
def test_preset_next_is_copyable_in_the_shell_and_keeps_the_database(
    tmp_path, monkeypatch, json_output
):
    monkeypatch.chdir(tmp_path)
    fallback = tmp_path / "fallback.sqlite3"
    monkeypatch.setenv("PCW_DATABASE_PATH", str(fallback))
    db = Path("selected db $'.sqlite3")
    path = Path("new draft $'.json")
    actor = "作者 $' 声明"
    world = "-练习 $(touch CANARY) ' 名称"
    args = ("--actor", actor, "preset", "--output", str(path), "--", world)
    if json_output:
        command = data(invoke(db, *args))["next"]
    else:
        command = plain(db, *args).split("下一步\n", 1)[1]
    elsewhere = tmp_path / "another directory"
    elsewhere.mkdir()
    subprocess.run(
        ["sh", "-c", command],
        cwd=elsewhere,
        env={**os.environ, "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}"},
        check=True,
        capture_output=True,
        text=True,
    )
    candidate = data(invoke(db, "candidate", "--", world))
    assert candidate["report"]["eligible"]
    assert candidate["submitted_by"] == actor
    assert not fallback.exists()
    assert not (elsewhere / "CANARY").exists()


def test_cli_error_returns_source_path(tmp_path):
    db = tmp_path / "db.sqlite3"
    path = tmp_path / "start.json"
    data(invoke(db, "preset", "test", "--output", str(path)))
    document = json.loads(path.read_text())
    document["changes"][-1]["item"]["expr"] = "继承人(谁, 阿岚)"
    path.write_text(json.dumps(document))
    result = invoke(db, "submit", "test", str(path))
    assert result.exit_code == 2
    diagnostic = json.loads(result.output)["error"]
    assert diagnostic["code"] == "unbound_name"
    assert diagnostic["path"].endswith(".expr") and diagnostic["start"] is not None


def test_api_uses_same_flow_and_survives_reopen(tmp_path):
    db = tmp_path / "api.sqlite3"
    client = TestClient(create_app(db))
    headers = {"X-PCW-Actor": "local-test-agent"}
    created = client.post(
        "/worlds", json={"id": "test", "name": "测试", "scope": "王国"}, headers=headers
    )
    assert created.status_code == 201
    original = created.json()
    for step in ("existence", "add-bella"):
        current = client.get("/worlds/test").json()
        response = client.post(
            "/worlds/test/candidates", json=draft(current, step), headers=headers
        )
        assert response.status_code == 201
        ref = response.json()["id"]
        assert client.get("/worlds/test/candidates/latest").json()["id"] == ref
        assert (
            client.get(f"/worlds/test/candidates/{ref}").json()["submitted_by"]
            == "local-test-agent"
        )
        after = client.post("/worlds/test/accept", json={"candidate": ref}, headers=headers)
        assert after.status_code == 200
    client = TestClient(create_app(db))
    query = client.post("/worlds/test/queries", json=checks(3, bella_questions()))
    assert query.status_code == 201
    assert [r["answer"] for r in query.json()["results"]] == [True, False, True]
    saved = client.get("/queries/" + query.json()["id"])
    assert saved.json()["record"]["results"] == query.json()["results"]
    assert (
        client.get("/worlds/test", params={"revision": original["revision"]}).json()["view"] == []
    )
    assert len(client.get("/worlds/test/history").json()) == 2
    assert client.get("/worlds").json()[0]["id"] == "test"
    assert client.get("/docs").status_code == 200


@pytest.mark.parametrize(
    "body", ['{"id":"x","id":"y","scope":"m","name":"x"}', '{"x":NaN}', "null", "\ufffd"]
)
def test_api_rejects_malformed_contract_without_writes(tmp_path, body):
    client = TestClient(create_app(tmp_path / "api.sqlite3"))
    result = client.post(
        "/worlds", content=body.encode("utf-8"), headers={"Content-Type": "application/json"}
    )
    assert result.status_code == 422
    assert "error" in result.json()
    assert client.get("/worlds").json() == []


def test_api_failed_accept_and_stale_base_match_cli(tmp_path):
    db = tmp_path / "api.sqlite3"
    svc = PCWService(db)
    initial = svc.create_world("w", "测试", "王国")
    a = svc.submit("w", draft(initial, "existence"))
    b = svc.submit("w", draft(initial, "existence"))
    svc.accept("w", a["id"])
    client = TestClient(create_app(db))
    result = client.post("/worlds/w/accept", json={"candidate": b["id"]})
    assert result.status_code == 409 and result.json()["error"]["code"] == "stale_base"
    assert client.get("/worlds/missing").status_code == 404
