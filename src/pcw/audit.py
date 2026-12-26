"""Recomputable semantic regression readings for the current static contract."""

from copy import deepcopy

from pcw.logic.checker import Budget, check, evidence, interpretations, verify
from pcw.logic.syntax import tokenize
from pcw.logic.world import World
from pcw.models import ENGINE, PROFILE, Entry, Limits, Question, Snapshot
from pcw.presets import BELLA, EXISTENCE, UNIQUE, initial_items, limits, question


def world_of(items):
    entries = [
        Entry.model_validate(
            {
                "id": f"entry_{i}",
                "item": item,
                "source_text": "",
                "source_path": f"items[{i}]",
                "submitted_by": "static-audit-program",
            }
        )
        for i, item in enumerate(items)
    ]
    return World(Snapshot(world="audit", scope="模块", entries=entries))


def formula_rename(expr, names):
    return " ".join(names.get(t.text, t.text) for t in tokenize(expr, "audit") if t.text)


def rename(items, requested, bounds):
    names = {"人物": "Being", "阿岚": "alpha", "贝拉": "OMEGA", "继承人": "Link", "x": "Witness"}
    renamed = deepcopy(items)
    for item in renamed:
        item["name"] = names.get(item["name"], item["name"])
        if "type" in item:
            item["type"] = names.get(item["type"], item["type"])
        for p in item.get("parameters", []):
            p["type"] = names.get(p["type"], p["type"])
        if "expr" in item:
            item["expr"] = formula_rename(item["expr"], names)
        if "symbol" in item:
            item["symbol"] = names.get(item["symbol"], item["symbol"])
            item["rows"] = [[names.get(v, v) for v in row] for row in item["rows"]]
    q = requested.model_dump()
    if q["expr"] is not None:
        q["expr"] = formula_rename(q["expr"], names)
    q["given"] = [formula_rename(f, names) for f in q["given"]]
    changed_limits = bounds.model_dump()
    changed_limits["objects"] = {names.get(k, k): v for k, v in changed_limits["objects"].items()}
    return renamed, Question.model_validate(q), Limits.model_validate(changed_limits)


def signature(result):
    return {"state": result.state, "answer": result.answer, "satisfiable": result.satisfiable}


def fixture_cases():
    initial = initial_items()
    bella = {"kind": "object", "name": "贝拉", "type": "人物"}
    closed = {
        "kind": "table",
        "name": "完整人物",
        "symbol": "人物",
        "rows": [["阿岚"]],
        "complete": True,
    }
    variants = [
        ("开放存在", initial),
        ("新增人物", initial + [bella]),
        ("完整单人名单", initial + [closed]),
        ("已定身份", initial + [bella, {"kind": "fact", "name": "身份", "expr": BELLA}]),
    ]
    cases = []
    for label, items in variants:
        for cap in (2, 3):
            queries = [
                Question(name="相容", mode="consistent"),
                Question(name="至少有人", mode="necessary", expr=EXISTENCE),
                Question(name="唯一性", mode="necessary", expr=UNIQUE),
                Question(name="允许自继承", mode="possible", expr="继承人(阿岚, 阿岚)"),
            ]
            if any(item["name"] == "贝拉" for item in items):
                queries += [
                    Question.model_validate(question("可能继承", BELLA)),
                    Question.model_validate(question("必然继承", BELLA, "necessary")),
                ]
            for query in queries:
                cases.append(
                    (
                        f"{label} / 最多{cap}人 / {query.name}",
                        items,
                        query,
                        Limits.model_validate(limits(cap)),
                    )
                )
    return cases


def room_cases():
    """The original static no-models regression, restated in the current contract."""
    items = [
        {"kind": "type", "name": "人物"},
        {"kind": "object", "name": "住户", "type": "人物"},
        {
            "kind": "table",
            "name": "完整住户",
            "symbol": "人物",
            "rows": [["住户"]],
            "complete": True,
        },
    ]
    for name in ("住红室", "住蓝室"):
        items.append(
            {
                "kind": "relation",
                "name": name,
                "temporal": "static",
                "parameters": [{"name": "人", "type": "人物"}],
            }
        )
    items.append(
        {
            "kind": "constraint",
            "name": "恰好一室",
            "expr": "(住红室(住户) or 住蓝室(住户)) and not (住红室(住户) and 住蓝室(住户))",
        }
    )
    after = items + [
        {"kind": "constraint", "name": "同住或同空", "expr": "住红室(住户) iff 住蓝室(住户)"}
    ]
    return items, after


def room_audit():
    output = []
    bounds = Limits.model_validate(limits(1))
    q = Question(name="住户安排是否相容", mode="consistent")
    for label, items, expected in zip(
        ("恰好一室", "再加同住或同空"), room_cases(), (2, 0), strict=True
    ):
        world = world_of(items)
        budget = Budget(bounds)
        models = [evidence(world, d, r) for d, r in interpretations(world, bounds, budget)]
        result = check(world, q, bounds)
        verified = all(verify(world, model, q, bounds) for model in models)
        output.append(
            {
                "case": label,
                "models": [m.model_dump() for m in models],
                "count": len(models),
                "expected_count": expected,
                "result": result.model_dump(),
                "passed": len(models) == expected and result.answer == bool(expected) and verified,
            }
        )
    return output


def run_audit():
    alpha = []
    evidence_failures = []
    for label, items, q, bounds in fixture_cases():
        original_world = world_of(items)
        original = check(original_world, q, bounds)
        changed, renamed_q, renamed_bounds = rename(items, q, bounds)
        renamed_result = check(world_of(changed), renamed_q, renamed_bounds)
        alpha.append(
            {
                "case": label,
                "original": signature(original),
                "renamed": signature(renamed_result),
                "changed": signature(original) != signature(renamed_result),
            }
        )
        if original.witness and not verify(original_world, original.witness, q, bounds):
            evidence_failures.append(label + " / witness")
        if original.counterexample:
            negated = q.model_copy(update={"expr": f"not ({q.expr})", "mode": "possible"})
            if not verify(original_world, original.counterexample, negated, bounds):
                evidence_failures.append(label + " / counterexample")
    initial = initial_items()
    bella = {"kind": "object", "name": "贝拉", "type": "人物"}
    before = world_of(initial + [bella])
    after = world_of(initial + [bella, {"kind": "fact", "name": "身份", "expr": BELLA}])
    comparison = []
    for mode, expr in [
        ("consistent", None),
        ("possible", BELLA),
        ("necessary", BELLA),
        ("possible", "not " + BELLA),
    ]:
        q = Question(name=f"{mode}: {expr}", mode=mode, expr=expr)
        bounds = Limits.model_validate(limits())
        a, b = check(before, q, bounds), check(after, q, bounds)
        comparison.append(
            {
                "question": q.model_dump(),
                "before": signature(a),
                "after": signature(b),
                "answer_changed": a.answer != b.answer,
            }
        )
    closed = {
        "kind": "table",
        "name": "完整人物",
        "symbol": "人物",
        "rows": [["阿岚"]],
        "complete": True,
    }
    relaxed = deepcopy(initial)
    relaxed[-1]["expr"] = "exists x: 人物 . (继承人(x, 阿岚))"
    ablations = []
    for label, items, expected in [
        ("完整名单与不同身份共同存在", initial + [closed], False),
        ("撤去完整名单", initial, True),
        ("撤去不同身份条件", relaxed + [closed], True),
    ]:
        result = check(
            world_of(items),
            Question(name=label, mode="consistent"),
            Limits.model_validate(limits()),
        )
        ablations.append(
            {
                "case": label,
                "expected": expected,
                "result": result.model_dump(),
                "passed": result.answer == expected,
            }
        )
    flips = sum(row["changed"] for row in alpha)
    changes = sum(row["answer_changed"] for row in comparison)
    rooms = room_audit()
    passed = (
        all(r["passed"] for r in rooms)
        and flips == 0
        and not evidence_failures
        and changes == 2
        and all(row["passed"] for row in ablations)
        and all(row["original"]["state"] not in {"incomplete", "invalid_range"} for row in alpha)
    )
    return {
        "engine": ENGINE,
        "profile": PROFILE,
        "provenance": "deterministic-program-audit",
        "passed": passed,
        "alpha": {"flips": flips, "total": len(alpha), "cases": alpha},
        "fixed_questions": {
            "answer_changes": changes,
            "total": len(comparison),
            "cases": comparison,
        },
        "cause_ablation": ablations,
        "evidence_failures": evidence_failures,
        "rooms_regression": rooms,
        "note": "旧 forgotten_gods 合同已撤下；此读数来自当前静态语料，不与旧分数混合。",
    }
