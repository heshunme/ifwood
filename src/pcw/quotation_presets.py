"""Reviewable belief examples with explicit reality, content and belief distinctions."""

import json
from copy import deepcopy
from importlib.resources import files

from pcw.dynamic_presets import limits
from pcw.models import PCWError

STARTERS = {
    "beliefs-start": ("现实与信念", "桥世界"),
    "beliefs-dynamic": ("显式改变信念", "桥世界"),
}
STEPS = (*STARTERS, "beliefs-reality", "beliefs-require", "beliefs-deny", "beliefs-restore")
QUESTION_SETS = {"beliefs", "beliefs-dynamic"}


def fixture(name):
    if name not in QUESTION_SETS:
        raise PCWError("unknown_preset", "引用问题预设可选 beliefs 或 beliefs-dynamic。")
    return json.loads(files("pcw").joinpath(f"data/{name}.json").read_text())


def questions(name):
    data = fixture(name)
    return dict(
        profile="history-v1" if name == "beliefs-dynamic" else "quoted-static-v1",
        limits=limits(data["objects"]),
        questions=data["questions"],
    )


def draft(view, step):
    if step not in STEPS:
        raise PCWError("unknown_preset", f"未知引用预设 {step}。")
    name = "beliefs-dynamic" if step == "beliefs-dynamic" else "beliefs"
    checks = questions(name)
    if step in STARTERS:
        if view["view"]:
            raise PCWError("invalid_preset_base", "起步预设需要空世界。")
        changes = [dict(op="add", item=e) for e in fixture(name)["items"]]
        source = (
            "石桥实际不能通行。诺拉信桥可通，伊沃信桥不可通，地图声称桥可通。未列出的信念保留未知。"
            if name == "beliefs"
            else "另建初态：桥不能通行，诺拉信桥可通且不信桥不可通。等待保持信念；只有明确的改信行动撤回原信念并加入新信念。"
        )
    else:
        saved = {e["item"]["name"]: e for e in view["snapshot"]["entries"]}
        if (
            view["profile"] != "quoted-static-v1"
            or not {"诺拉信桥通", "桥的实际情况", "引用：桥可通"} <= saved.keys()
        ):
            raise PCWError("missing_preset_base", "请先接纳 beliefs-start。")
        if step == "beliefs-require":
            item = dict(
                kind="requirement",
                name="保留诺拉相信桥可通",
                question=checks["questions"][2],
                profile=checks["profile"],
                limits=checks["limits"],
                expect=True,
                required=True,
            )
            changes = [dict(op="add", item=item)]
            source = "明确要求：在本次范围内，诺拉必须相信桥可通；这不是要求桥真的可通。"
        else:
            target = saved["桥的实际情况" if step == "beliefs-reality" else "诺拉信桥通"]
            item = deepcopy(target["item"])
            item["expr"] = (
                "通行(石桥)"
                if step == "beliefs-reality"
                else "not 相信(诺拉, 桥可通)"
                if step == "beliefs-deny"
                else "相信(诺拉, 桥可通)"
            )
            changes = [dict(op="replace", target=target["id"], item=item)]
            source = {
                "beliefs-reality": "只将石桥现实改为可通，固定八问、范围与信念不变。",
                "beliefs-deny": "撤回诺拉的原信念，改为不相信桥可通；已接纳的必需要求仍保留。",
                "beliefs-restore": "重新明确诺拉相信桥可通；失败候选未改变正式世界。",
            }[step]
    return dict(
        schema_version="pcw-quotation-1",
        base=view["revision"],
        scope=view["scope"],
        source=source,
        changes=changes,
        checks=checks,
    )
