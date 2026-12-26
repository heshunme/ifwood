"""Deterministic author-input examples, not generated world facts or user decisions."""

from copy import deepcopy

from pcw import derived_presets, dynamic_presets, quotation_presets
from pcw.models import PCWError

EXISTENCE = "exists x: 人物 . (继承人(x, 阿岚) and x != 阿岚)"
UNIQUE = "exists_one x: 人物 . (继承人(x, 阿岚) and x != 阿岚)"
BELLA = "继承人(贝拉, 阿岚)"


def limits(cap=3, *, interpretations=10000, operations=1000000):
    return {
        "objects": {"人物": cap},
        "max_interpretations": interpretations,
        "max_operations": operations,
    }


def checks(cap=3, questions=None):
    return {"profile": "static-v1", "limits": limits(cap), "questions": questions or []}


def question(name, expr, mode="possible", given=None):
    return {"name": name, "mode": mode, "expr": expr, "given": given or []}


def initial_items():
    return [
        {"kind": "type", "name": "人物"},
        {"kind": "object", "name": "阿岚", "type": "人物"},
        {
            "kind": "relation",
            "name": "继承人",
            "temporal": "static",
            "parameters": [
                {"name": "继承者", "type": "人物"},
                {"name": "被继承者", "type": "人物"},
            ],
        },
        {"kind": "constraint", "name": "阿岚至少有一位不同的继承人", "expr": EXISTENCE},
    ]


def add_items(items):
    return [{"op": "add", "item": deepcopy(item)} for item in items]


def bella_questions():
    return [
        question("贝拉可能继承吗", BELLA),
        question("贝拉必然继承吗", BELLA, "necessary"),
        question("贝拉可能不继承吗", "not " + BELLA),
    ]


STEPS = (
    "existence",
    "add-bella",
    "choose-bella",
    "conflict",
    "replace-bella",
    "closed-one",
    "require-open",
) + dynamic_presets.STEPS + derived_presets.STEPS + quotation_presets.STEPS

STARTERS = {**dynamic_presets.STARTERS, **derived_presets.STARTERS, **quotation_presets.STARTERS}


def draft(view: dict, step: str) -> dict:
    """Prepare a reviewable, fully base-bound submission without accepting it."""
    if step in dynamic_presets.STEPS:
        return dynamic_presets.draft(view, step)
    if step in derived_presets.STEPS:
        return derived_presets.draft(view, step)
    if step in quotation_presets.STEPS:
        return quotation_presets.draft(view, step)
    if step == "existence":
        items = initial_items()
        source = "已登记阿岚。至少有一个不同于阿岚的人继承他，身份未定。"
        questions = [question("不同的继承人是否恰好一位", UNIQUE, "necessary")]
    elif step == "add-bella":
        items = [{"kind": "object", "name": "贝拉", "type": "人物"}]
        source = "新增人物贝拉，暂不决定她是否继承。"
        questions = bella_questions()
    elif step in {"choose-bella", "conflict", "replace-bella"}:
        negative = step != "choose-bella"
        items = [
            {
                "kind": "fact",
                "name": "贝拉不继承" if step == "conflict" else "贝拉继承",
                "expr": ("not " if negative else "") + BELLA,
            }
        ]
        source = "明确决定贝拉不继承。" if negative else "明确决定贝拉继承。"
        questions = bella_questions()
    elif step == "closed-one":
        items = [
            {
                "kind": "table",
                "name": "全部人物只有阿岚",
                "symbol": "人物",
                "rows": [["阿岚"]],
                "complete": True,
            }
        ]
        source = "全部人物只有阿岚。"
        questions = []
    elif step == "require-open":
        items = [
            {
                "kind": "requirement",
                "name": "保留贝拉不继承的可能",
                "question": question("贝拉可能不继承吗", "not " + BELLA),
                "profile": "static-v1",
                "limits": limits(),
                "expect": True,
                "required": True,
            }
        ]
        source = "在最多三人的检查范围中，必须保留贝拉不继承的可能。"
        questions = []
    else:
        raise PCWError("unknown_preset", f"未知预设步骤 {step}；可用：{', '.join(STEPS)}。")
    changes = add_items(items)
    if step == "replace-bella":
        matching = [entry for entry in view["view"] if entry["name"] == "贝拉继承"]
        if not matching:
            raise PCWError("missing_preset_base", "请先提交并接纳“贝拉继承”，再生成替换预设。")
        changes = [{"op": "replace", "target": matching[0]["ref"], "item": items[0]}]
    return {
        "schema_version": "pcw-static-1",
        "base": view["revision"],
        "scope": view["scope"],
        "source": source,
        "changes": changes,
        "checks": checks(questions=questions),
    }
