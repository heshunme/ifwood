"""Application authoring uses qualitative formulas in every profile."""

import pytest

from pcw import derived_presets, dynamic_presets, quotation_presets
from pcw.models import PCWError
from pcw.presets import add_items

NUMERIC = "3 - 1 = 2"


@pytest.mark.parametrize(
    "presets,step,kind,update,field",
    [
        (dynamic_presets, "keys-start", "fact", {"expr": NUMERIC}, "expr"),
        (quotation_presets, "beliefs-start", "constraint", {"expr": NUMERIC}, "expr"),
        (quotation_presets, "beliefs-start", "quotation", {"expr": NUMERIC}, "expr"),
        (derived_presets, "roads-start", "definition", {"rules": ["true", NUMERIC]}, "rules[1]"),
        (derived_presets, "titles-start", "definition", {"expr": "0 != -1"}, "expr"),
        (dynamic_presets, "keys-start", "action", {"requires": "true and (1 >= 0)"}, "requires"),
        (dynamic_presets, "keys-start", "action", {"modifies": ["门开(2)"]}, "modifies[0]"),
        (dynamic_presets, "keys-start", "action", {"outcomes": [NUMERIC]}, "outcomes[0]"),
    ],
)
def test_submit_reports_numeric_entry_field(svc, presets, step, kind, update, field):
    doc = presets.draft(svc.read("test"), step)
    index, item = next(
        (i, change["item"])
        for i, change in enumerate(doc["changes"])
        if change["item"]["kind"] == kind
    )
    item.update(update)
    with pytest.raises(PCWError, match="数值") as error:
        svc.submit("test", doc)
    assert error.value.diagnostic.code == "numeric_formula"
    assert error.value.diagnostic.path == f"changes[{index}].item.{field}"


@pytest.mark.parametrize("requirement", [True, False])
@pytest.mark.parametrize("goal", [True, False])
@pytest.mark.parametrize("dynamic", [True, False])
def test_submit_reports_numeric_question_field(svc, dynamic, goal, requirement):
    presets, step = (dynamic_presets, "keys-start") if dynamic else (derived_presets, "roads-start")
    doc = presets.draft(svc.read("test"), step)
    checks = doc["checks"]
    q = dict(name="新问题", mode="possible", expr=NUMERIC if goal else "true")
    if dynamic:
        q["at_step"] = 1
    if not goal:
        q["given"] = [dict(at="initial", expr=NUMERIC) if dynamic else NUMERIC]
    if requirement:
        path = f"changes[{len(doc['changes'])}].item.question"
        doc["changes"] += add_items(
            [
                dict(
                    kind="requirement",
                    name="要求",
                    question=q,
                    required=True,
                    expect=True,
                    profile=checks["profile"],
                    limits=checks["limits"],
                )
            ]
        )
    else:
        path = "checks.questions[0]"
        checks["questions"] = [q]
    with pytest.raises(PCWError, match="数值") as error:
        svc.submit("test", doc)
    field = "expr" if goal else "given[0].expr" if dynamic else "given[0]"
    assert error.value.diagnostic.path == f"{path}.{field}"


def test_static_object_equality_digits_in_names_and_numeric_bounds(svc):
    checks = dict(
        profile="static-v1",
        limits=dict(
            objects={"T1": 1},
            max_interpretations=16,
            max_operations=128,
        ),
        questions=[],
    )
    fact = dict(kind="fact", name="等式", expr=NUMERIC)
    doc = dict(
        base=svc.read("test")["revision"],
        scope="王国",
        source="对象等式",
        checks=checks,
        changes=add_items(
            [dict(kind="type", name="T1"), dict(kind="object", name="甲2", type="T1"), fact]
        ),
    )
    with pytest.raises(PCWError, match="数值") as error:
        svc.submit("test", doc)
    assert error.value.diagnostic.path == "changes[2].item.expr"
    doc["changes"][2]["item"]["expr"] = "forall x1:T1 . (x1 = 甲2)"
    candidate = svc.submit("test", doc)
    svc.accept("test", candidate["id"])
    checks["questions"] = [dict(name="对象", mode="necessary", expr="甲2 = 甲2")]
    assert svc.query("test", checks)["results"][0]["answer"] is True
    checks["questions"][0]["given"] = [NUMERIC]
    with pytest.raises(PCWError, match="数值") as error:
        svc.query("test", checks)
    assert error.value.diagnostic.path == "questions[0].given[0]"
