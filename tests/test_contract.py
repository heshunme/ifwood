from copy import deepcopy

import pytest
from conftest import make_world, payload
from test_semantics import ask, fact, table

from pcw.logic.syntax import parse, render
from pcw.models import Checks, PCWError, read_json
from pcw.presets import checks
from pcw.service import validated


@pytest.mark.parametrize("text", ['{"a":1,"a":2}', '{"x":NaN}', '{"x":Infinity}', "{"])
def test_strict_json(text):
    with pytest.raises(PCWError, match="."):
        read_json(text)


@pytest.mark.parametrize(
    "expr",
    [
        "x = x",
        "继承人(阿岚)",
        "未声明(阿岚)",
        "exists 阿岚: 人物 . (true)",
        "exists x: 人物 . (exists x: 人物 . (true))",
        "exists x: 未知 . (true)",
        "阿岚",
        "继承人(1, 阿岚)",
        "true => false => true",
        "true iff false iff true",
        "exists x: 人物 . true",
        "not " * 70 + "true",
    ],
)
def test_reject_unbound_ambiguous_or_unsupported_expression(heirs, expr):
    with pytest.raises(PCWError) as error:
        make_world(heirs + [fact(expr)])
    assert error.value.diagnostic.path.endswith(".expr")
    assert error.value.diagnostic.start is not None


def test_type_mismatch_and_source_location(heirs):
    items = heirs + [
        {"kind": "type", "name": "城市"},
        {"kind": "object", "name": "都城", "type": "城市"},
        fact("继承人(都城, 阿岚)"),
    ]
    with pytest.raises(PCWError) as error:
        make_world(items)
    assert error.value.diagnostic.code == "type_mismatch"
    assert error.value.diagnostic.start == 4
    items[-1]["expr"] = "都城 = 阿岚"
    with pytest.raises(PCWError, match="同类型"):
        make_world(items)


@pytest.mark.parametrize(
    "items",
    [
        [{"kind": "type", "name": "not"}],
        [{"kind": "type", "name": "e\u0301"}],
        [{"kind": "action", "name": "移动"}],
        [{"kind": "relation", "name": "关系", "parameters": [], "temporal": "fluent"}],
        [{"kind": "relation", "name": "关系", "parameters": []}],
        [{"kind": "type", "name": "人", "belief": True}],
    ],
)
def test_unsupported_items_and_non_normal_names_rejected(items):
    with pytest.raises(PCWError):
        make_world(items)


def test_declaration_order_is_not_semantics(heirs):
    assert ask(make_world(list(reversed(heirs)))).answer == ask(make_world(heirs)).answer


def test_distinct_scope_and_explicit_complete_field(svc, heirs):
    doc = payload(svc)
    doc["scope"] = "别的模块"
    with pytest.raises(PCWError, match="模块"):
        svc.submit("test", doc)
    del (row := table("人物", [["阿岚"]]))["complete"]
    with pytest.raises(PCWError):
        make_world(heirs + [row])


@pytest.mark.parametrize(
    "row",
    [
        table("人物", [["无人"]]),
        table("人物", [["阿岚", "阿岚"]]),
        table("人物", [["阿岚"], ["阿岚"]]),
        table("不存在", []),
    ],
)
def test_tables_never_create_objects_and_reject_bad_shape(heirs, row):
    with pytest.raises(PCWError):
        make_world(heirs + [row])


def test_explicit_finite_limits_and_strict_types():
    for changes in [
        {"max_operations": None},
        {"max_operations": True},
        {"max_operations": -1},
        {"objects": {"人物": True}},
    ]:
        doc = checks()
        doc["limits"].update(changes)
        with pytest.raises(PCWError):
            validated(Checks, doc)
    doc = checks()
    del doc["limits"]["max_operations"]
    with pytest.raises(PCWError):
        validated(Checks, doc)
    with pytest.raises(PCWError):
        validated(Checks, {**checks(), "profile": "implicit-default"})


def test_source_and_host_provenance_preserved(svc):
    doc = payload(svc)
    doc["changes"][-1]["item"]["source"] = {"start": 0, "end": 4}
    candidate = svc.submit("test", doc, "actual-test-agent")
    row = candidate["view"][-1]
    assert row["source_text"] == "测试原文"
    assert row["source_span"] == {"start": 0, "end": 4}
    assert row["submitted_by"] == "actual-test-agent"
    bad = deepcopy(doc)
    bad["changes"][0]["item"]["source"] = {"start": 0, "end": 100}
    with pytest.raises(PCWError, match="来源区间"):
        svc.submit("test", bad)
    with pytest.raises(PCWError):
        svc.submit("test", {**doc, "submitted_by": "owner"})


def test_render_roundtrip_keeps_semantics(heirs):
    world = make_world(heirs)
    names = {e.id: n for n, e in world.objects.items()}
    expression = "not (false or true) => (exists z: 人物 . (z = 阿岚))"
    printed = render(world.formula(expression), names)
    assert ask(world, printed, "necessary").answer == ask(world, expression, "necessary").answer
    assert parse(printed).op == "implies"
