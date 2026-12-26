"""Show author-facing results and the references needed to reopen them."""

import json
from collections.abc import Callable

import typer

from pcw.logic.world import requirement_meaning
from pcw.models import RequirementItem

KINDS = {
    "type": "类型",
    "object": "对象",
    "relation": "关系",
    "fact": "事实",
    "constraint": "约束",
    "table": "表",
    "requirement": "创作要求",
    "action": "行动",
    "scene": "场景",
    "definition": "定义",
    "quotation": "陈述内容绑定",
}


def restore_requirement_details(data: dict, read_base_view: Callable[[], list[dict]]) -> dict:
    """Expand legacy summaries for default output using the saved snapshots."""
    old_prefixes = ("必需要求：", "观察问题：")
    old_view = {
        row["name"]
        for row in data["view"]
        if row["kind"] == "requirement" and row["meaning"].startswith(old_prefixes)
    }
    before_needed = any(
        (row["before"] or "").startswith(old_prefixes) for row in data["changes_view"]
    )
    if not old_view and not before_needed:
        return data
    updated = {
        item["name"]: requirement_meaning(RequirementItem.model_validate(item))
        for entry in data["snapshot"]["entries"]
        if (item := entry["item"])["name"] in old_view
    }
    base = (
        {row["ref"]: row["meaning"] for row in read_base_view() if row["kind"] == "requirement"}
        if before_needed else {}
    )
    changes = []
    for change, row in zip(data["submission"]["changes"], data["changes_view"], strict=True):
        before = base.get(change.get("target"), row["before"])
        after = updated.get(row["name"], row["after"]) if row["after"] is not None else None
        changes.append({**row, "before": before, "after": after})
    return {
        **data,
        "view": [{**row, "meaning": updated.get(row["name"], row["meaning"])} for row in data["view"]],
        "changes_view": changes,
    }


def evidence(model, title):
    if model is None:
        return
    labels = {value: key for key, value in model["named_objects"].items()}
    for typ, values in model["domains"].items():
        anonymous = 0
        for value in values:
            if value not in labels:
                anonymous += 1
                # Brackets cannot occur in author identifiers. The separators keep
                # a type ending in digits distinct from the object's number.
                labels[value] = f"【匿名·{typ}·{anonymous}】"
    typer.echo(f"  {title}（仅在这份解释内，未写入正式世界）：")
    for typ, values in sorted(model["domains"].items()):
        typer.echo(f"    {typ}：" + ("、".join(labels[v] for v in values) or "空"))
    for name, rows in sorted(model["relations"].items()):
        rendered = ["(" + ", ".join(labels[v] for v in row) + ")" for row in rows]
        prefix = "派生（只读） " if name in model.get("derived_relations", []) else ""
        typer.echo(f"    {prefix}{name} 为真：" + ("；".join(rendered) or "无"))
    for step, state in enumerate(model.get("states", [])):
        if step:
            call = model["actions"][step - 1]
            typer.echo(
                f"    行动 {step}：{call['action']}({', '.join(labels[a] for a in call['args'])})"
            )
        typer.echo(f"    第 {step} 步状态：")
        for name, rows in sorted(state.items()):
            rendered = ["(" + ", ".join(labels[v] for v in row) + ")" for row in rows]
            prefix = "派生（只读） " if name in model.get("derived_relations", []) else ""
            typer.echo(f"      {prefix}{name} 为真：" + ("；".join(rendered) or "无"))
    typer.echo("    这份完整解释中其余关系元组为假；这不是所有解释的共同结论。")


def question_text(question: dict) -> str:
    parts = [f"模式 {question['mode']}"]
    if question.get("expr") is not None:
        parts.append(f"正文 {question['expr']}")
    if question.get("at_step") is not None:
        parts.append(f"第 {question['at_step']} 步")
    if question.get("within_steps") is not None:
        parts.append(f"{question['within_steps']} 步以内")
    if question.get("trace") is not None:
        calls = " → ".join(
            f"{call['action']}({', '.join(call['args'])})" for call in question["trace"]
        )
        parts.append(f"指定行动串 [{calls}]")
    return "｜".join(parts)


def result(value: dict, *, show_question: bool = False) -> None:
    answer = {True: "是", False: "否", None: "尚不能回答"}[value["answer"]]
    state = {
        "answered": "已回答",
        "no_models": "此范围内没有合法情形",
        "incomplete": "计算未完成",
        "invalid_range": "范围不足",
    }[value["state"]]
    typer.echo(f"{value['question']['name']}：{answer}（{state}）")
    if show_question:
        typer.echo("  原问题：" + question_text(value["question"]))
    typer.echo("  " + value["reason"])
    for binding in value.get("quotation_bindings", []):
        body = ("" if binding["positive"] else "not ") + binding["symbol"]
        body += "(" + ", ".join(binding["args"]) + ")"
        typer.echo(f"  内容绑定：{binding['object']} → {body}（不赋真值，不自动更新信念）。")
    if value["question"]["given"]:
        typer.echo(
            "  临时假设："
            + "；".join(
                g if isinstance(g, str) else f"{g['at']}: {g['expr']}"
                for g in value["question"]["given"]
            )
        )
    limits = value["limits"]
    if "timeout_ms" in limits:
        typer.echo(
            f"  预算：{limits['timeout_ms']} 毫秒 / {limits['memory_mib']} MiB；"
            f"最多 {limits['max_subchecks']} 次子检查、{limits['max_positions']} 个展开位置。"
        )
    else:
        typer.echo(
            f"  预算：{limits['max_interpretations']} 份解释 / {limits['max_operations']} 次操作；"
            f"已用 {value['interpretations']} / {value['operations']}。"
        )
    evidence(value["witness"], "满足问题的见证")
    evidence(value["counterexample"], "命题不成立的反例")
    if value["witness"] is None and value["counterexample"] is None:
        evidence(value["base_witness"], "原条件相容的见证")


def show_query(data: dict, world: str | None) -> None:
    # query returns the document directly. record wraps that same document with its IDs.
    document = data.get("record", data)
    target = document["target"]
    kind = "候选" if target.startswith("candidate_") else "修订"
    if "record" in data:
        typer.echo("重读已保存的查询，未重新计算。")
    else:
        typer.echo("查询已经留存，不改变正式世界。")
    typer.echo(f"查询引用：{data['id']}")
    typer.echo(f"世界：{data.get('world', world)}｜查询目标：{kind} {target}")
    objects = dict(sorted(document["checks"]["limits"]["objects"].items()))
    typer.echo(f"profile {document['profile']}｜对象上限 {objects}")
    for row in document["results"]:
        result(row, show_question=True)
    typer.echo(f"在同一数据库用 record {data['id']} 重读，加全局选项 --json 查看完整原始记录。")


def show(data, as_json=False, *, world: str | None = None):
    if as_json:
        typer.echo(json.dumps(data, ensure_ascii=False, indent=2))
        return
    if isinstance(data, list):
        for row in data:
            typer.echo(json.dumps(row, ensure_ascii=False))
        return
    if "report" in data:
        accepted_revision = data.get("accepted_revision")
        if data["submission"]["source"]:
            typer.echo("本次原文：" + data["submission"]["source"])
        if accepted_revision:
            typer.echo(f"本次修改（已接纳，写入修订 {accepted_revision}）：")
        else:
            typer.echo("本次修改（尚未写入正式世界）：")
        for change in data["changes_view"]:
            operation = {"add": "新增", "replace": "替换", "remove": "删除"}[change["op"]]
            typer.echo(f"  {operation} {change['name']}")
            if change["before"] is not None:
                typer.echo("    原内容：" + change["before"])
            if change["after"] is not None:
                typer.echo("    新内容：" + change["after"])
        typer.echo("本次检查所用的完整世界：")
        for entry in data["view"]:
            typer.echo(f"  [{KINDS[entry['kind']]}] {entry['name']}：{entry['meaning']}")
        report = data["report"]
        result(report["consistency"])
        for row in report["questions"]:
            result(row)
        for requirement in report["requirements"]:
            typer.echo(
                f"创作要求：{requirement['name']}；期望 {requirement['expect']}；满足={requirement['met']}"
            )
            checked = requirement["result"]
            result(checked)
            if (
                requirement["expect"] is False
                and checked["question"]["mode"] == "trace_valid"
                and checked["state"] == "answered"
                and checked["satisfiable"] is False
            ):
                typer.echo(
                    "  指定行动串和假设没有合法补全，持久要求的原条件必须有解。"
                    "把 trace_valid 的期望设为假无法持续禁止这串行动。请在每次修订时单独复问。"
                )
        if accepted_revision:
            typer.echo("提交时的接纳资格检查：" + ("通过。" if report["eligible"] else "未通过。"))
        else:
            typer.echo("接纳资格：" + ("可以接纳。" if report["eligible"] else "暂不可接纳。"))
        for blocker in report["blockers"]:
            typer.echo("  " + blocker)
        hint = "" if accepted_revision else "（可用 accept --latest 选择最近候选）"
        typer.echo(f"候选引用：{data['id']}{hint}")
    elif "results" in data or "record" in data:
        show_query(data, world)
    elif "snapshot" in data and "revision" in data:
        typer.echo(
            f"世界：{data['name']}；模块：{data['scope']}；正式条目 {len(data['view'])} 项。"
        )
        for entry in data["view"]:
            typer.echo(f"  [{KINDS[entry['kind']]}] {entry['name']}：{entry['meaning']}")
        typer.echo(f"版本引用：{data['revision']}（机器引用；生成预设时自动填写）")
    else:
        typer.echo(json.dumps(data, ensure_ascii=False, indent=2))
