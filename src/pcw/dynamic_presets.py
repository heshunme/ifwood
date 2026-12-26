"""Reviewable dynamic examples; preparing an input does not adopt a history."""

import json
from copy import deepcopy
from importlib.resources import files

from pcw.models import PCWError

STEPS = (
    "keys-start",
    "keys-preserve",
    "keys-release",
    "keys-unknown",
    "keys-terminal",
    "branches-start",
    "branches-gold",
)
STARTERS = {"keys-start": ("钥匙与铜门", "门厅"), "branches-start": ("彩签门", "门厅")}


def fixture(name):
    if name not in {"keys", "branches"}:
        raise PCWError("unknown_preset", "动态问题预设可选 keys 或 branches。")
    return json.loads(files("pcw").joinpath(f"data/{name}.json").read_text())


def limits(objects):
    return dict(
        objects=objects, timeout_ms=30000, memory_mib=2048, max_subchecks=100, max_positions=4096
    )


def questions(name):
    data = fixture(name)
    return dict(profile="history-v1", limits=limits(data["objects"]), questions=data["questions"])


def draft(view, step):
    name = "keys" if step.startswith("keys-") else "branches"
    data = fixture(name)
    items = deepcopy(data["items"])
    checks = questions(name)
    if step in STARTERS:
        if view["view"]:
            raise PCWError("invalid_preset_base", "起步预设需要一个空世界。")
        if name == "branches":
            blue = next(q for q in checks["questions"] if q["name"] == "蓝室可达")
            items.append(
                dict(
                    kind="requirement",
                    name="必须保留蓝室可达",
                    question=blue,
                    profile="history-v1",
                    limits=checks["limits"],
                    expect=True,
                    required=True,
                )
            )
        changes = [dict(op="add", item=item) for item in items]
        source = (
            "阿岚用钥匙开铜门时会消耗钥匙，也可以等待。检查历史只是寻找可行过程，不采用为剧情。"
            if name == "keys"
            else "进入后只能红室配金签或蓝室配银签。必须保留一步内进入蓝室的可能。"
        )
    elif step == "branches-gold":
        changes = [
            dict(
                op="add",
                item=dict(
                    kind="constraint",
                    name="进入后只能持金签",
                    at="all_states",
                    expr="not 位于(访客, 门外) => 持有(访客, 金签)",
                ),
            )
        ]
        source = "新增进入后只能持金签的规则，继续保留既有的蓝室可达要求，检查两者是否冲突。"
    else:
        saved = {e["item"]["name"]: e for e in view["snapshot"]["entries"]}
        target = (
            "变化场景"
            if step == "keys-terminal"
            else "初始持钥匙且门关闭"
            if step == "keys-unknown"
            else "开门"
        )
        if target not in saved:
            raise PCWError("missing_preset_base", "请先接纳 keys-start 预设。")
        item = deepcopy(saved[target]["item"])
        if step == "keys-preserve":
            item["outcomes"] = ["after(门开(目标门)) and after(持钥匙(人, 目标门))"]
            source = "只改开门的后果：打开后保留钥匙。仍须门关闭才能开门，连续开两次仍不合法。"
        elif step == "keys-release":
            item["outcomes"] = ["after(门开(目标门))"]
            source = "允许持钥匙位置变化，但不决定开门后是否仍持钥匙；两种后态均保留。"
        elif step == "keys-unknown":
            item["expr"] = "not 门开(铜门)"
            source = "只保留初始门关闭，不决定初始是否持钥匙；合法开门记录可反推出其初态持钥匙。"
        elif step == "keys-terminal":
            item["actions"] = ["开门"]
            source = "场景只启用开门，不启用等待；门打开后没有后继，但仍可在三步以内开门。"
            checks["questions"] = [
                dict(name="三步以内能开门", mode="reachable", expr="门开(铜门)", within_steps=3),
                dict(name="第三步门必然开吗", mode="necessary", expr="门开(铜门)", at_step=3),
            ]
        else:
            raise PCWError("unknown_preset", f"未知动态预设 {step}。")
        changes = [dict(op="replace", target=saved[target]["id"], item=item)]
    return dict(
        schema_version="pcw-history-1",
        base=view["revision"],
        scope=view["scope"],
        source=source,
        changes=changes,
        checks=checks,
    )
