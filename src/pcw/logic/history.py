"""Map definition/history snapshots to the shared contract and supervise checks."""

from __future__ import annotations

import re

from pydantic import ValidationError

from pcw.formal.contract import Rejected, load
from pcw.models import (
    HistoryInterpretation,
    Interpretation,
    Observation,
    PCWError,
    Question,
    QuotationItem,
    RequirementItem,
    Result,
    SceneItem,
    SolverLimits,
)


def input_for(world, question, limits=None):
    entries, sources, scenes = [], [], []
    for entry in world.snapshot.entries:
        if isinstance(entry.item, RequirementItem):
            continue
        data = entry.item.model_dump(exclude={"source"})
        if isinstance(entry.item, QuotationItem):
            data["name"] = data.pop("object")
        if isinstance(entry.item, SceneItem):
            scenes.append((entry, {k: v for k, v in data.items() if k not in {"kind", "name"}}))
        else:
            entries.append(data)
            sources.append(dict(ref=entry.id, name=entry.item.name, path=entry.source_path))
    if (world.dynamic and len(scenes) != 1) or (not world.dynamic and scenes):
        raise PCWError("invalid_scene", "动态世界须恰好声明一个场景；不能隐含保持或行动清单。")
    if world.dynamic and question.mode == "witness":
        raise PCWError("invalid_question", "动态见证请用 trace_valid、reachable 或 possible。")
    if world.dynamic and any(not isinstance(g, Observation) for g in question.given):
        raise PCWError("missing_time_context", "动态临时假设须显式写 at 与 expr。", "given")
    if not world.dynamic and (
        question.mode in {"trace_valid", "reachable"}
        or any(v is not None for v in (question.at_step, question.within_steps, question.trace))
        or any(not isinstance(g, str) for g in question.given)
    ):
        raise PCWError("missing_scene", "静态问题不接受时间、动作记录或带时刻的假设。")
    mode = question.mode
    if mode == "witness":
        mode = "possible" if question.expr is not None else "consistent"
    q = dict(
        id=question.name,
        mode=mode,
        expr=question.expr,
        given=[
            g.model_dump() if isinstance(g, Observation) else dict(at="static", expr=g)
            for g in question.given
        ],
        at_step=question.at_step,
        within_steps=question.within_steps,
        trace=None if question.trace is None else [c.model_dump() for c in question.trace],
    )
    inp = dict(
        format="pcw-backend-input-v1",
        case=world.snapshot.world,
        features=["finite-static"]
        + (["discrete-actions"] if world.dynamic else [])
        + (["positive-recursion", "derived-state"] if world.definitions else []),
        world=dict(entries=entries, scene=scenes[0][1] if scenes else None, modules=[]),
        bounds=dict(
            objects=limits.objects
            if limits
            else {
                typ: sum(e.item.type == typ for e in world.objects.values()) for typ in world.types
            }
        ),
        questions=[q],
    )
    if world.quotations:
        inp["features"].append("ground-quotations")
    return inp, dict(
        entries=sources,
        scene=dict(ref=scenes[0][0].id, path=scenes[0][0].source_path) if scenes else None,
    )


def checked_input(world, question, limits=None, path="question", *, allow_integers=False):
    inp, sources = input_for(world, question, limits)
    try:
        compiled = load(inp, allow_integers=allow_integers)
        compiled.question(0)
    except Rejected as exc:
        location = exc.path
        match = re.match(r"world.entries\[(\d+)\](.*)", location)
        if match:
            i, suffix = int(match[1]), match[2]
            if inp["world"]["entries"][i]["kind"] == "quotation":
                if suffix == ".name" or exc.code in {"unknown_quotation_object", "duplicate_quotation"}:
                    suffix = ".object"
            location = sources["entries"][i]["path"] + suffix
        elif location.startswith("questions[0]"):
            suffix = location[len("questions[0]") :]
            given = re.fullmatch(r"\.given\[(\d+)\]\.expr", suffix)
            if given and isinstance(question.given[int(given[1])], str):
                suffix = suffix.removesuffix(".expr")
            location = path + suffix
        elif location.startswith("world.scene") and sources["scene"]:
            location = sources["scene"]["path"] + location[len("world.scene") :]
        elif location.startswith("definition."):
            name = location[len("definition.") :]
            if name in world.definitions:
                location = world.definitions[name].source_path + ".semantics"
        raise PCWError(exc.code, str(exc), location) from exc
    return inp, sources


def validate_world(world, *, for_display=False):
    checked_input(world, Question(name="初态相容", mode="consistent"), allow_integers=for_display)
    for entry in world.requirements:
        item = entry.item
        if item.profile != world.profile:
            raise PCWError(
                "invalid_profile", f"本世界的要求须使用 {world.profile}。", entry.source_path
            )
        world.check_limits(item.limits, entry.source_path + ".limits")
        checked_input(
            world, item.question, path=entry.source_path + ".question", allow_integers=for_display
        )


def validate_question(world, question, path):
    checked_input(world, question, path=path)
    return [], None


def evidence(world, data):
    if data is None:
        return None
    common = dict(
        domains=data["domains"],
        named_objects=data["named_objects"],
        relations=data["static"]["relations"],
        derived_relations=list(world.definitions),
    )
    if not world.dynamic:
        return Interpretation(**common)
    return HistoryInterpretation(
        **common,
        states=[s["relations"] for s in data["states"]],
        actions=data["actions"],
    )


def check(world, question, limits: SolverLimits):
    from pcw.formal.supervisor import execute
    from pcw.logic.quotations import bindings

    world.check_limits(limits)
    inp, sources = checked_input(world, question, limits)
    common = dict(
        question=question,
        limits=limits,
        profile=world.profile,
        engine="idp-0.12.1-z3-4.11.2.0",
        basis=[
            f"{e.id}: {e.item.name}" for e in world.snapshot.entries
            if e.item.kind not in {"requirement", "quotation"}
        ],
        quotation_bindings=bindings(world),
    )
    for typ in world.types:
        count = sum(e.item.type == typ for e in world.objects.values())
        if limits.objects[typ] < count:
            return Result(
                **common,
                state="invalid_range",
                answer=None,
                satisfiable=None,
                reason=f"{typ} 已声明 {count} 个对象，超过本次上限；未判定世界矛盾。",
            )
    scope = f"对象上限 {limits.objects}；"
    if not world.dynamic:
        scope += "静态开放解释；"
        if world.definitions:
            scope += "派生关系按各基础补全重新推导；"
    elif question.mode == "reachable":
        scope += f"考察 0 至 {question.within_steps} 步的合法前缀；"
    elif question.mode == "trace_valid":
        scope += f"考察指定的 {len(question.trace)} 步记录；"
    elif question.mode in {"possible", "necessary"}:
        scope += f"只考察能实际走到第 {question.at_step} 步的合法历史；"
    else:
        scope += "只检查静态内容与初态，不要求还有后继；"
    response = execute(inp, limits.model_dump(), sources)
    if response["status"] != "complete":
        return Result(
            **common,
            state="incomplete",
            answer=None,
            satisfiable=None,
            reason=scope + response["reason"] + "未完成检查，不作为否定或无解。",
            solver_evidence=response,
        )
    outcome = response["outcome"]
    state, answer = outcome["status"], outcome["answer"]
    if question.mode == "consistent" and answer is False:
        state = "no_models"
    if not world.dynamic and state == "no_models" and question.mode != "necessary":
        answer = False
    if state == "no_models":
        reason = "这个范围内世界条件与临时假设没有合法情形，不能据此断言命题必然成立。"
    elif not world.dynamic:
        if question.mode == "necessary":
            reason = (
                "原条件有合法解释，且已排除范围内的反例。"
                if answer
                else "找到命题不成立的合法反例；这不表示命题必然为假。"
            )
        else:
            reason = (
                "找到满足条件的合法解释；见证不作为独立事实接纳。"
                if answer
                else "原条件有合法解释，但已排除范围内满足目标的解释。"
            )
    elif question.mode == "trace_valid":
        reason = (
            "这段记录存在合法补全；没有保证每种初态都能执行。"
            if answer
            else "已排除这段记录的所有合法补全。"
        )
    elif question.mode == "necessary":
        reason = (
            "原条件有合法历史，且已排除范围内反例；不保证所有初态都能走到该步。"
            if answer
            else "找到命题不成立的合法历史；这不表示命题必然为假。"
        )
    else:
        reason = (
            "找到满足条件的合法历史；见证未被采用为正式剧情。"
            if answer
            else "原条件有合法历史，但已排除范围内满足目标的历史。"
        )
    return Result(
        **common,
        state=state,
        answer=answer,
        satisfiable=outcome["satisfiable"],
        witness=evidence(world, response.get("witness")),
        base_witness=evidence(world, response.get("base_witness")),
        counterexample=evidence(world, response.get("counterexample")),
        exhausted=response["exclusion"],
        reason=scope + reason,
        solver_evidence=response,
    )


def verify(world, model, question, limits):
    from pcw.formal.common import digest
    from pcw.formal.supervisor import execute

    if not isinstance(model, HistoryInterpretation if world.dynamic else Interpretation):
        return False
    try:
        inp, sources = checked_input(world, question, limits)
        named = {e.item.name: e.item.name for e in world.objects.values()}
        if model.named_objects != named or model.derived_relations != list(world.definitions):
            return False
        data = dict(
            format="pcw-backend-witness-v1",
            input_sha256=digest(inp),
            question=question.name,
            domains=model.domains,
            static=dict(relations=model.relations, integers={}),
            states=[dict(relations=s, integers={}) for s in model.states] if world.dynamic else [],
            actions=[a.model_dump() for a in model.actions] if world.dynamic else [],
        )
        result = execute(inp, limits.model_dump(), sources, verify_witness=data)
        return result["status"] == "complete" and result.get("verified") is True
    except (PCWError, ValueError, KeyError, TypeError, ValidationError):
        return False
