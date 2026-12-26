from copy import deepcopy

import pytest
from conftest import make_world

from pcw.logic.checker import check, verify
from pcw.models import Interpretation, Limits, PCWError, Question
from pcw.presets import BELLA, EXISTENCE, UNIQUE, limits


def ask(world, expr=None, mode="consistent", *, cap=3, given=None, bounds=None, **budget):
    return check(
        world,
        Question(name="测试问题", mode=mode, expr=expr, given=given or []),
        Limits.model_validate(bounds or limits(cap, **budget)),
    )


def fact(expr, name="测试约束"):
    return {"kind": "constraint", "name": name, "expr": expr}


def bella():
    return {"kind": "object", "name": "贝拉", "type": "人物"}


def table(symbol, rows, complete=True, name="测试表"):
    return {"kind": "table", "name": name, "symbol": symbol, "rows": rows, "complete": complete}


def test_existence_is_not_a_named_object(heirs):
    world = make_world(heirs)
    result = ask(world)
    assert result.answer is True
    assert len(result.witness.domains["人物"]) == 2
    assert set(result.witness.named_objects) == {"阿岚"}
    assert verify(world, result.witness, result.question, result.limits)
    assert len(world.snapshot.entries) == 4
    with pytest.raises(PCWError):
        world.formula("继承人(@anonymous:人物:1, 阿岚)")


def test_all_domain_sizes_and_bounded_uniqueness(heirs):
    world = make_world(heirs)
    assert ask(world, cap=1).state == "no_models"
    assert ask(world, UNIQUE, "necessary", cap=2).answer is True
    assert ask(world, UNIQUE, "necessary", cap=3).answer is False
    # Only the smallest possible domain satisfies this goal; checking exactly cap loses it.
    result = ask(world, UNIQUE, "possible", cap=3)
    assert result.answer is True
    assert len(result.witness.domains["人物"]) == 2


def test_bella_remains_unknown_until_scope_or_fact_decides(heirs):
    world = make_world(heirs + [bella()])
    possible = ask(world, BELLA, "possible")
    necessary = ask(world, BELLA, "necessary")
    assert possible.answer is True and necessary.answer is False
    assert ask(world, "not " + BELLA, "possible").answer is True
    assert verify(world, possible.witness, possible.question, possible.limits)
    negated = Question(name="反例复核", mode="possible", expr="not " + BELLA)
    assert verify(world, necessary.counterexample, negated, necessary.limits)
    assert ask(world, BELLA, "necessary", cap=2).answer is True
    assert ask(world, "not " + BELLA, "possible", cap=2).answer is False
    assert "上限" in necessary.reason


def test_closed_extent_and_reason_cause_ablation(heirs):
    closed = table("人物", [["阿岚"]])
    result = ask(make_world(heirs + [closed]))
    assert result.state == "no_models" and result.exhausted
    assert ask(make_world(heirs)).answer is True  # remove completeness condition
    relaxed = deepcopy(heirs)
    relaxed[-1]["expr"] = "exists x: 人物 . (继承人(x, 阿岚))"
    assert ask(make_world(relaxed + [closed])).answer is True  # remove distinctness
    assert ask(make_world(heirs + [closed]), cap=8).answer is False


def test_complete_types_and_relations_are_independent(heirs):
    world = make_world(heirs + [bella(), table("人物", [["阿岚"], ["贝拉"]])])
    assert ask(world, BELLA, "necessary").answer is True
    assert ask(world, "继承人(阿岚, 阿岚)", "possible").answer is True
    assert ask(world, "继承人(阿岚, 阿岚)", "necessary").answer is False
    open_relation = table("继承人", [["贝拉", "阿岚"]], complete=False)
    closed_relation = {**open_relation, "complete": True}
    for complete, expected in [(open_relation, True), (closed_relation, False)]:
        w = make_world(heirs + [bella(), complete])
        assert ask(w, "继承人(阿岚, 阿岚)", "possible").answer is expected
        assert ask(w, "exists x: 人物 . (x != 阿岚 and x != 贝拉)", "possible").answer is True


def test_named_objects_exist_and_are_distinct(heirs):
    world = make_world(heirs + [bella()])
    assert ask(world, "阿岚 = 贝拉", "possible").answer is False
    assert ask(world, "阿岚 != 贝拉", "necessary").answer is True
    assert ask(world, cap=1).state == "invalid_range"
    assert ask(make_world(heirs + [bella(), table("人物", [["阿岚"]])])).state == "no_models"


@pytest.mark.parametrize(
    ("mode", "expected"),
    [("consistent", False), ("possible", False), ("necessary", None), ("witness", False)],
)
def test_inconsistent_context_never_gives_vacuous_necessity(heirs, mode, expected):
    result = ask(make_world(heirs), None if mode == "consistent" else "true", mode, given=["false"])
    assert result.state == "no_models" and result.answer is expected
    assert result.satisfiable is False
    assert result.witness is None and result.base_witness is None


def test_goal_false_is_distinct_from_no_models(heirs):
    result = ask(make_world(heirs), "false", "witness")
    assert result.state == "answered" and result.answer is False and result.satisfiable is True
    assert result.base_witness is not None and result.witness is None


@pytest.mark.parametrize("budget", [{"interpretations": 0}, {"operations": 0}, {"operations": 10}])
def test_budget_exhaustion_is_never_unsatisfiable(heirs, budget):
    result = ask(make_world(heirs), **budget)
    assert result.state == "incomplete" and result.answer is None and not result.exhausted
    assert result.satisfiable is None


def test_partial_evidence_survives_unfinished_necessity(heirs):
    result = ask(make_world(heirs), EXISTENCE, "necessary", interpretations=8)
    assert result.state == "incomplete" and result.satisfiable is True
    assert result.witness is not None and result.answer is None


@pytest.mark.parametrize(
    ("expr", "answer"),
    [
        ("true or false and false", True),
        ("not true or false", False),
        ("false => false", True),
        ("true => false", False),
        ("true iff false", False),
        ("(true iff false) iff false", True),
        ("not (false or false)", True),
        ("forall X: 人物 . (X = X)", True),
        ("exists X: 人物 . (X != X)", False),
    ],
)
def test_connectives_and_case_independent_variables(heirs, expr, answer):
    assert ask(make_world(heirs), expr, "necessary").answer is answer


def test_empty_types_are_permitted_and_universal_does_not_create_objects():
    world = make_world([{"kind": "type", "name": "人物"}])
    assert ask(world, "forall x: 人物 . (false)", "possible", cap=1).answer is True
    assert ask(world, "exists x: 人物 . (true)", "possible", cap=0).answer is False
    assert ask(world, "exists_one x: 人物 . (true)", "possible", cap=0).answer is False
    assert ask(world, "exists_one x: 人物 . (true)", "possible", cap=1).answer is True
    assert ask(world, "exists_one x: 人物 . (true)", "necessary", cap=1).answer is False


def test_multi_sort_quantifiers_and_relations():
    world = make_world(
        [
            {"kind": "type", "name": "人"},
            {"kind": "type", "name": "城"},
            {
                "kind": "relation",
                "name": "居住",
                "temporal": "static",
                "parameters": [{"name": "居民", "type": "人"}, {"name": "地点", "type": "城"}],
            },
            fact("forall p: 人 . (exists c: 城 . (居住(p, c)))"),
        ]
    )
    bounds = {"objects": {"人": 1, "城": 0}, "max_interpretations": 100, "max_operations": 10000}
    assert ask(world, bounds=bounds).answer is True  # empty people, empty cities
    assert ask(world, "exists p: 人 . (true)", "possible", bounds=bounds).answer is False


def test_zero_arity_relation_has_two_interpretations():
    world = make_world(
        [{"kind": "relation", "name": "开门", "temporal": "static", "parameters": []}]
    )
    bounds = {"objects": {}, "max_interpretations": 10, "max_operations": 100}
    assert ask(world, "开门()", "possible", bounds=bounds).answer is True
    assert ask(world, "开门()", "necessary", bounds=bounds).answer is False
    assert ask(world, "not 开门()", "possible", bounds=bounds).answer is True


def test_given_is_separate_and_original_world_unchanged(heirs):
    world = make_world(heirs + [bella()])
    assert ask(world, BELLA, "necessary", given=[BELLA]).answer is True
    assert ask(world, BELLA, "necessary").answer is False
    assert len(world.snapshot.entries) == 5


def test_evidence_verifier_rejects_tampering(heirs):
    world = make_world(heirs)
    result = ask(world)
    evidence = result.witness.model_dump()
    evidence["relations"]["继承人"] = []
    assert not verify(
        world, Interpretation.model_validate(evidence), result.question, result.limits
    )
    evidence = result.witness.model_dump()
    evidence["domains"]["人物"].append(evidence["domains"]["人物"][0])
    assert not verify(
        world, Interpretation.model_validate(evidence), result.question, result.limits
    )
    assert not verify(world, None, result.question, result.limits)


def test_anonymous_display_labels_have_no_logical_meaning(heirs):
    world = make_world(heirs)
    result = ask(world)
    model = result.witness.model_dump()
    old = next(v for v in model["domains"]["人物"] if v.startswith("@anonymous"))
    model["domains"]["人物"] = [
        "arbitrary-local-label" if v == old else v for v in model["domains"]["人物"]
    ]
    model["relations"]["继承人"] = [
        ["arbitrary-local-label" if v == old else v for v in row]
        for row in model["relations"]["继承人"]
    ]
    assert verify(world, Interpretation.model_validate(model), result.question, result.limits)
