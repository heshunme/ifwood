"""Explicitly selected road/title examples; derived tables never become adopted facts."""

import json
from copy import deepcopy
from importlib.resources import files

from pcw.dynamic_presets import limits
from pcw.models import PCWError

STARTERS = {
    "roads-start": ("道路连通", "路网"),
    "roads-dynamic": ("道路变化", "路网"),
    "roads-backup": ("备用路线要求", "路网"),
    "titles-start": ("身份与独立称号", "试炼"),
}
STEPS = (*STARTERS, "roads-partial", "roads-cut", "roads-remove-backup", "roads-restore-backup")
QUESTION_SETS = {"roads", "roads-dynamic", "titles"}


def fixture(name):
    if name not in QUESTION_SETS:
        raise PCWError("unknown_preset", "派生问题预设可选 roads、roads-dynamic 或 titles。")
    return json.loads(files("pcw").joinpath(f"data/{name}.json").read_text())


def questions(name):
    data = fixture(name)
    return dict(
        profile="defined-static-v1" if name == "roads" else "history-v1",
        limits=limits(data["objects"]),
        questions=data["questions"],
    )


def draft(view, step):
    if step not in STEPS:
        raise PCWError("unknown_preset", f"未知派生预设 {step}。")
    name = (
        "titles"
        if step == "titles-start"
        else "roads"
        if step in {"roads-start", "roads-partial", "roads-cut"}
        else "roads-dynamic"
    )
    data = fixture(name)
    checks = questions(name)
    if step in STARTERS:
        if view["view"]:
            raise PCWError("invalid_preset_base", "起步预设需要空世界；动态版明确另建完整初态。")
        items = data["items"]
        if step == "roads-backup":
            next(e for e in items if e["name"] == "道路名单")["rows"].append(["甲", "丙"])
            items.append(
                dict(
                    kind="requirement",
                    name="关闭后仍须连通",
                    question=checks["questions"][1],
                    profile="history-v1",
                    limits=checks["limits"],
                    expect=True,
                    required=True,
                )
            )
        changes = [dict(op="add", item=e) for e in items]
        source = {
            "roads-start": "全部地点为甲乙丙丁，全部有向道路为甲到乙、乙到丙。连通定义为沿道路走一次或多次；丁孤立。",
            "roads-dynamic": "另建完整初态：甲到乙、乙到丙。关闭和恢复乙到丙的道路后，连通关系重新推导；通行要求甲连通丙。",
            "roads-backup": "另建完整初态，含甲到丙的备用直达道路。要求执行关闭乙到丙后，仍存在甲连通丙的合法记录。",
            "titles-start": "完成试炼决定入门者身份。荣誉导师是独立基础记录，按明确场景保持，不由入门身份决定。",
        }[step]
    else:
        saved = {e["item"]["name"]: e for e in view["snapshot"]["entries"]}
        if "道路名单" not in saved or view["profile"] != checks["profile"]:
            raise PCWError("missing_preset_base", "请先接纳对应的静态或动态道路起步预设。")
        item = deepcopy(saved["道路名单"]["item"])
        if step == "roads-partial":
            item["complete"] = False
            source = "将完整道路表改为已知部分，保留未列出的道路是否存在为未知。原问题与范围不变。"
        elif step == "roads-cut":
            item.update(rows=[["甲", "乙"]], complete=True)
            source = "明确全部道路只剩甲到乙。检查原连通结论是否撤销，问题与范围保持不变。"
        else:
            item.update(rows=[["甲", "乙"], ["乙", "丙"]], complete=True)
            if step == "roads-restore-backup":
                item["rows"].append(["甲", "丙"])
            source = (
                "删除初态备用直达道路，保留关闭后仍须连通的要求；候选可能相容但不能接纳。"
                if step == "roads-remove-backup"
                else "重新提交含备用道路的完整初态。先前失败候选未接纳，正式版本原本就保留备用道路。"
            )
        changes = [dict(op="replace", target=saved["道路名单"]["id"], item=item)]
    return dict(
        schema_version="pcw-defined-1",
        base=view["revision"],
        scope=view["scope"],
        source=source,
        changes=changes,
        checks=checks,
    )
