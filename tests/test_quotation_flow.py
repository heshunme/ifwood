"""Application quotation semantics, provenance and acceptance; OS gate is audited separately."""

import hashlib
import json

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from pcw.app import create_app
from pcw.cli.main import app
from pcw.formal.common import digest as formal_digest
from pcw.formal.reference.semantics import verify as source_verify
from pcw.formal.runtime import solve
from pcw.models import PCWError, digest, encode
from pcw.quotation_presets import draft, questions
from pcw.service import PCWService


@pytest.fixture(autouse=True)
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
            response = solve(inp, budget, folder)
        except TimeoutError as exc:
            response = dict(status="incomplete", reason=str(exc))
        artifacts = {
            str(p.relative_to(folder)): p.read_text() for p in folder.rglob("*") if p.is_file()
        }
        return dict(
            **response,
            request=dict(input=inp, limits=budget, sources=sources, route="idp"),
            input_sha256=formal_digest(inp),
            artifacts=artifacts,
            artifact_hashes={
                k: hashlib.sha256(v.encode()).hexdigest() for k, v in artifacts.items()
            },
        )

    monkeypatch.setattr("pcw.formal.supervisor.execute", execute)


@pytest.fixture
def svc(tmp_path):
    service = PCWService(tmp_path / "worlds.sqlite3")
    service.create_world("test", "引用体验", "世界")
    return service


def submit(svc, step, accept=False):
    c = svc.submit("test", draft(svc.read("test"), step), "test-author")
    if accept:
        svc.accept("test", c["id"], "test-decider")
    return c


def answers(candidate):
    return [r["answer"] for r in candidate["report"]["questions"]]


def replace(view, name, **updates):
    entry = next(e for e in view["snapshot"]["entries"] if e["item"]["name"] == name)
    return dict(op="replace", target=entry["id"], item={**entry["item"], **updates})


def test_fixed_eight_questions_only_reality_changes_and_reopen(svc):
    before = submit(svc, "beliefs-start", True)
    old_revision = svc.read("test")["revision"]
    after = submit(svc, "beliefs-reality", True)
    assert answers(before) == [True, False, True, True, True, False, True, True]
    assert answers(after) == [True, True, True, True, True, False, True, True]
    assert before["submission"]["checks"] == after["submission"]["checks"]
    reopened = PCWService(svc.repo.path)
    assert [
        r["answer"] for r in reopened.query("test", questions("beliefs"))["results"]
    ] == answers(after)
    assert (
        "not 通行"
        in next(
            e for e in reopened.read("test", old_revision)["view"] if e["name"] == "桥的实际情况"
        )["meaning"]
    )
    c = after["report"]["consistency"]
    assert len(c["quotation_bindings"]) == 2
    assert all("引用：" not in b for b in c["basis"])


def test_required_belief_failure_restoration_and_no_vacuity(svc):
    submit(svc, "beliefs-start", True)
    submit(svc, "beliefs-require", True)
    head = svc.read("test")["revision"]
    denied = submit(svc, "beliefs-deny")
    assert denied["report"]["consistency"]["answer"] is True
    assert denied["report"]["requirements"][0]["met"] is False
    with pytest.raises(PCWError, match="要求"):
        svc.accept("test", denied["id"])
    assert svc.read("test")["revision"] == head
    submit(svc, "beliefs-restore", True)
    view = svc.read("test")
    doc = draft(view, "beliefs-restore")
    q = dict(
        name="矛盾假设", mode="possible", expr="通行(石桥)", given=["通行(石桥)", "not 通行(石桥)"]
    )
    doc["changes"] = [replace(view, "保留诺拉相信桥可通", question=q, expect=False)]
    result = svc.submit("test", doc)["report"]
    assert result["requirements"][0]["met"] is False and not result["eligible"]


def test_binding_redefinition_deletion_and_atomic_dependencies(svc):
    submit(svc, "beliefs-start", True)
    view = svc.read("test")
    doc = draft(view, "beliefs-reality")
    doc["source"] = "内容改为桥不可通"
    doc["changes"] = [
        replace(view, "引用：桥可通", expr="not 通行(石桥)", source=dict(start=0, end=8))
    ]
    c = svc.submit("test", doc)
    assert answers(c) == [True, False, True, True, True, False, True, True]
    binding = c["report"]["consistency"]["quotation_bindings"][0]
    assert binding["positive"] is False and binding["source_text"] == doc["source"]
    assert binding["source_span"] == dict(start=0, end=8)
    assert "not 通行" in c["changes_view"][0]["after"]
    svc.accept("test", c["id"])
    assert svc.read("test", view["revision"])["snapshot"] == view["snapshot"]
    view = svc.read("test")
    entries = {e["item"]["name"]: e for e in view["snapshot"]["entries"]}
    doc = draft(view, "beliefs-reality")
    doc["changes"] = [dict(op="remove", target=entries["通行"]["id"])]
    with pytest.raises(PCWError):
        svc.submit("test", doc)
    # Removing both bindings leaves the statement objects and their beliefs intact.
    doc["changes"] = [
        dict(op="remove", target=entries[n]["id"]) for n in ["引用：桥可通", "引用：桥不可通"]
    ]
    doc["checks"].update(
        profile="static-v1",
        limits=dict(
            objects=doc["checks"]["limits"]["objects"],
            max_interpretations=10000,
            max_operations=1000000,
        ),
    )
    c = svc.submit("test", doc)
    svc.accept("test", c["id"])
    assert answers(c) == [True, False, True, True, True, False, True, True]
    assert any(e["name"] == "桥可通" for e in svc.read("test")["view"])


@pytest.mark.parametrize(
    "change",
    [
        "duplicate",
        "unknown",
        "compound",
        "nested",
        "free",
        "double",
        "quantified",
        "definition",
        "base",
        "wrong-type",
    ],
)
def test_invalid_binding_is_rejected_at_author_source(svc, change):
    doc = draft(svc.read("test"), "beliefs-start")
    items = [c["item"] for c in doc["changes"]]
    quote = next(e for e in items if e["kind"] == "quotation")
    if change == "duplicate":
        doc["changes"].append(dict(op="add", item={**quote, "name": "第二绑定"}))
    elif change == "unknown":
        quote["object"] = "不存在"
    elif change in {"definition", "base"}:
        relation = next(e for e in items if e["name"] == "通行")
        if change == "definition":
            relation.update(kind="definition", semantics="equivalence", expr="true")
        else:
            relation["temporal"] = "base"
    else:
        quote["expr"] = {
            "compound": "通行(石桥) and 通行(石桥)",
            "nested": "相信(诺拉, 桥可通)",
            "free": "通行(x)",
            "double": "not not 通行(石桥)",
            "quantified": "forall x: 桥 . 通行(x)",
            "wrong-type": "通行(诺拉)",
        }[change]
    with pytest.raises(PCWError) as exc:
        svc.submit("test", doc)
    if change not in {"base", "definition"}:
        assert exc.value.diagnostic.path.startswith("changes[")


def test_dynamic_hold_explicit_update_and_definition_composition(svc):
    doc = draft(svc.read("test"), "beliefs-dynamic")
    doc["changes"].append(
        dict(
            op="add",
            item=dict(
                kind="definition",
                name="持有正信念",
                parameters=[],
                temporal="derived-state",
                semantics="equivalence",
                expr="相信(诺拉, 桥可通)",
            ),
        )
    )
    doc["checks"]["questions"].append(
        dict(
            name="更新后派生重算",
            mode="trace_valid",
            trace=[dict(action="改信桥不通", args=[])],
            given=[dict(at="final", expr="持有正信念()")],
        )
    )
    c = svc.submit("test", doc)
    assert answers(c) == [True, False, True, False, False]
    svc.accept("test", c["id"])


def test_static_definition_and_duplicate_content_do_not_copy_belief(svc):
    doc = draft(svc.read("test"), "beliefs-start")
    # Same content, different object identity. Add no law copying beliefs.
    next(c["item"] for c in doc["changes"] if c["item"]["name"] == "引用：桥不可通")["expr"] = (
        "通行(石桥)"
    )
    doc["changes"].append(
        dict(
            op="add",
            item=dict(
                kind="definition",
                name="正信念",
                parameters=[],
                temporal="static",
                semantics="equivalence",
                expr="相信(诺拉, 桥可通)",
            ),
        )
    )
    doc["checks"]["profile"] = "defined-static-v1"
    doc["checks"]["questions"] += [
        dict(name="身份不合并", mode="necessary", expr="桥可通 != 桥不可通"),
        dict(name="派生读取信念", mode="necessary", expr="正信念()"),
    ]
    c = svc.submit("test", doc)
    assert answers(c) == [True, False, True, True, True, False, True, True, True, True]
    svc.accept("test", c["id"])


def corrupt(svc, c):
    c.pop("accepted_revision", None)
    with svc.repo.connection() as conn:
        conn.execute(
            "UPDATE candidates SET document=?,hash=? WHERE id=?", (encode(c), digest(c), c["id"])
        )


@pytest.mark.parametrize("where", ["consistency", "question", "requirement"])
@pytest.mark.parametrize(
    "change", ["drop", "polarity", "identity", "symbol", "source", "map", "missing-map", "input"]
)
def test_accept_rejects_corrupted_quote_metadata_even_with_updated_hashes(svc, where, change):
    doc = draft(svc.read("test"), "beliefs-start")
    doc["checks"]["questions"] = doc["checks"]["questions"][:1]
    doc["changes"].append(
        dict(
            op="add",
            item=dict(
                kind="requirement",
                name="相容要求",
                question=dict(name="仍相容", mode="consistent"),
                profile="quoted-static-v1",
                limits=doc["checks"]["limits"],
                expect=True,
                required=True,
            ),
        )
    )
    c = svc.submit("test", doc)
    result = (
        c["report"]["consistency"]
        if where == "consistency"
        else c["report"]["questions"][0]
        if where == "question"
        else c["report"]["requirements"][0]["result"]
    )
    if change == "drop":
        result["quotation_bindings"].pop()
    elif change in {"polarity", "identity", "symbol", "source"}:
        key, value = {
            "polarity": ("positive", False),
            "identity": ("object", "桥不可通"),
            "symbol": ("symbol", "声称"),
            "source": ("source_path", "changes[0].item.expr"),
        }[change]
        result["quotation_bindings"][0][key] = value
    elif change == "input":
        result["solver_evidence"]["request"]["sources"]["entries"][0]["path"] = "lost"
    else:
        bundle = result["solver_evidence"]
        path = next(p for p in bundle["artifacts"] if p.endswith("source-map.json"))
        if change == "missing-map":
            del bundle["artifacts"][path]
            del bundle["artifact_hashes"][path]
        else:
            mapping = json.loads(bundle["artifacts"][path])
            mapping["quotations"][0]["positive"] = False
            text = json.dumps(mapping)
            bundle["artifacts"][path] = text
            bundle["artifact_hashes"][path] = hashlib.sha256(text.encode()).hexdigest()
    corrupt(svc, c)
    with pytest.raises(PCWError, match="引用"):
        svc.accept("test", c["id"])
    assert not svc.read("test")["view"]


def test_accept_rechecks_required_answer_even_if_saved_boolean_is_forged(svc):
    submit(svc, "beliefs-start", True)
    submit(svc, "beliefs-require", True)
    c = submit(svc, "beliefs-deny")
    c["report"].update(eligible=True, blockers=[])
    c["report"]["requirements"][0]["met"] = True
    corrupt(svc, c)
    with pytest.raises(PCWError, match="复查"):
        svc.accept("test", c["id"])


@pytest.mark.parametrize("budget", ["max_subchecks", "max_positions"])
def test_exhaustion_is_incomplete_not_unsatisfiable(svc, budget):
    doc = draft(svc.read("test"), "beliefs-start")
    doc["checks"]["limits"][budget] = 0
    c = svc.submit("test", doc)
    assert c["report"]["consistency"]["state"] == "incomplete"
    assert c["report"]["consistency"]["answer"] is None
    assert not c["report"]["eligible"]


def test_api_cli_presets_and_readable_content(tmp_path, svc):
    client = TestClient(create_app(svc.repo.path))
    response = client.post("/worlds/test/candidates", json=draft(svc.read("test"), "beliefs-start"))
    assert response.status_code == 201
    runner = CliRunner()
    r = runner.invoke(app, ["--database", str(svc.repo.path), "accept", "test", "--latest"])
    assert r.exit_code == 0 and "不自动" in r.stdout
    path = tmp_path / "query.json"
    r = runner.invoke(app, ["questions", "--preset", "beliefs", "--output", str(path)])
    assert r.exit_code == 0 and json.loads(path.read_text()) == questions("beliefs")
    r = runner.invoke(app, ["--database", str(svc.repo.path), "query", "test", str(path)])
    assert r.exit_code == 0 and "内容绑定：桥可通" in r.stdout


@pytest.mark.parametrize("symbol,rows", [("通行", [["石桥"]]), ("相信", []), ("声称", [])])
def test_boolean_witness_is_rechecked_even_when_all_saved_copies_agree(svc, symbol, rows):
    doc = draft(svc.read("test"), "beliefs-start")
    doc["checks"]["questions"] = []
    c = svc.submit("test", doc)
    result = c["report"]["consistency"]
    result["witness"]["relations"][symbol] = rows
    bundle = result["solver_evidence"]
    bundle["witness"]["static"]["relations"][symbol] = rows
    text = json.dumps(bundle["witness"])
    bundle["artifacts"]["witness.json"] = text
    bundle["artifact_hashes"]["witness.json"] = hashlib.sha256(text.encode()).hexdigest()
    corrupt(svc, c)
    with pytest.raises(PCWError, match="见证"):
        svc.accept("test", c["id"])
    assert not svc.read("test")["view"]


def test_optional_incomplete_query_does_not_block_acceptance(svc, monkeypatch):
    from pcw.formal import supervisor

    original = supervisor.execute

    def execute(inp, *args, **kwargs):
        if inp["questions"][0]["id"] == "环境失败":
            return dict(status="incomplete", reason="受限环境不可用")
        return original(inp, *args, **kwargs)

    monkeypatch.setattr(supervisor, "execute", execute)
    doc = draft(svc.read("test"), "beliefs-start")
    doc["checks"]["questions"] = [dict(name="环境失败", mode="consistent")]
    c = svc.submit("test", doc)
    assert c["report"]["questions"][0]["state"] == "incomplete"
    assert c["report"]["eligible"]
    svc.accept("test", c["id"])


def test_adding_quotation_requires_explicit_requirement_profile_and_budget(svc):
    doc = draft(svc.read("test"), "beliefs-start")
    req = dict(
        kind="requirement",
        name="原静态要求",
        profile="static-v1",
        limits=dict(
            objects=doc["checks"]["limits"]["objects"],
            max_interpretations=10000,
            max_operations=1000000,
        ),
        question=dict(name="相容", mode="consistent"),
        expect=True,
        required=True,
    )
    doc["changes"].append(dict(op="add", item=req))
    with pytest.raises(PCWError, match="quoted-static-v1"):
        svc.submit("test", doc)
    req.update(profile="quoted-static-v1", limits=doc["checks"]["limits"])
    assert svc.submit("test", doc)["report"]["eligible"]


def test_complete_belief_table_closes_only_explicitly_listed_relationships(svc):
    doc = draft(svc.read("test"), "beliefs-start")
    doc["changes"].append(
        dict(
            op="add",
            item=dict(
                kind="table",
                name="全部信念",
                symbol="相信",
                rows=[["诺拉", "桥可通"], ["伊沃", "桥不可通"]],
                complete=True,
            ),
        )
    )
    c = svc.submit("test", doc)
    assert answers(c) == [True, False, True, True, True, True, False, True]
    svc.accept("test", c["id"])


def test_batch_dependency_removal_is_checked_after_all_changes(svc):
    submit(svc, "beliefs-start", True)
    view = svc.read("test")
    doc = draft(view, "beliefs-reality")
    names = {"石桥", "全部桥", "引用：桥可通", "引用：桥不可通", "桥的实际情况", "通行"}
    doc["changes"] = [
        dict(op="remove", target=e["id"])
        for e in view["snapshot"]["entries"]
        if e["item"]["name"] in names
    ]
    doc["checks"] = dict(
        profile="static-v1",
        limits=dict(
            objects=doc["checks"]["limits"]["objects"],
            max_interpretations=10000,
            max_operations=1000000,
        ),
        questions=[dict(name="信念仍可存在", mode="necessary", expr="相信(诺拉, 桥可通)")],
    )
    c = svc.submit("test", doc)
    assert answers(c) == [True]
    svc.accept("test", c["id"])
