"""Register a whole snapshot before checking references and formulas."""

from __future__ import annotations

from dataclasses import dataclass, replace

from pcw.logic.syntax import Node, parse, render
from pcw.models import (
    ActionItem,
    DefinitionItem,
    Entry,
    FormulaItem,
    Limits,
    ObjectItem,
    PCWError,
    Question,
    QuotationItem,
    RelationItem,
    RequirementItem,
    SceneItem,
    Snapshot,
    SolverLimits,
    TableItem,
    TypeItem,
)


@dataclass(frozen=True)
class Formula:
    entry: Entry
    node: Node


def requirement_meaning(item: RequirementItem) -> str:
    question = item.question
    kind = "必需要求" if item.required else "观察问题"
    parts = [f"{kind}「{question.name}」", f"期望 {item.expect}", f"模式 {question.mode}"]
    if question.expr is not None:
        parts.append(f"正文 {question.expr}")
    if question.given:
        given = "、".join(
            value if isinstance(value, str) else f"{value.at} {value.expr}"
            for value in question.given
        )
        parts.append(f"临时假设 {given}")
    if question.at_step is not None:
        parts.append(f"第 {question.at_step} 步")
    if question.within_steps is not None:
        parts.append(f"{question.within_steps} 步以内")
    if question.trace is not None:
        calls = " → ".join(
            f"{call.action}({', '.join(call.args)})" for call in question.trace
        )
        parts.append(f"轨迹 [{calls}]")
    budget = "，".join(f"{key}={value}" for key, value in item.limits.model_dump().items())
    parts.extend((f"profile {item.profile}", f"预算 {budget}"))
    return "｜".join(parts) + "。"


class World:
    def __init__(self, snapshot: Snapshot, *, for_display: bool = False):
        self.snapshot = snapshot
        self.entries: dict[str, Entry] = {}
        self.types: dict[str, Entry] = {}
        self.objects: dict[str, Entry] = {}
        self.relations: dict[str, Entry] = {}
        self.formulas: list[Formula] = []
        self.tables: list[Entry] = []
        self.requirements: list[Entry] = []
        self.dynamic = any(
            isinstance(e.item, ActionItem | SceneItem)
            or isinstance(e.item, RelationItem)
            and e.item.temporal == "base"
            for e in snapshot.entries
        )
        self.definitions = {
            e.item.name: e for e in snapshot.entries if isinstance(e.item, DefinitionItem)
        }
        self.quotations = [e for e in snapshot.entries if isinstance(e.item, QuotationItem)]
        self.uses_solver = self.dynamic or bool(self.definitions or self.quotations)
        self.profile = (
            "history-v1" if self.dynamic else "defined-static-v1" if self.definitions
            else "quoted-static-v1" if self.quotations else "static-v1"
        )
        if len(snapshot.entries) > 1000:
            raise PCWError("coverage_limit", "静态快照最多容纳 1000 个条目。")
        ids = set()
        for entry in snapshot.entries:
            if entry.id in ids or entry.item.name in self.entries:
                raise PCWError(
                    "duplicate_name", f"重复条目名称或引用：{entry.item.name}。", entry.source_path
                )
            ids.add(entry.id)
            self.entries[entry.item.name] = entry
            item = entry.item
            if isinstance(item, TypeItem):
                self.types[item.name] = entry
            elif isinstance(item, ObjectItem):
                self.objects[item.name] = entry
            elif isinstance(item, RelationItem | DefinitionItem):
                self.relations[item.name] = entry
        if len(self.types) > 32:
            raise PCWError("coverage_limit", "静态参考检查最多支持 32 个独立类型。")
        if self.uses_solver:
            from pcw.logic.history import validate_world

            self.requirements = [e for e in snapshot.entries if isinstance(e.item, RequirementItem)]
            validate_world(self, for_display=for_display)
            return
        for entry in snapshot.entries:
            item = entry.item
            path = entry.source_path
            if isinstance(item, ObjectItem):
                self.require_type(item.type, path + ".type")
            elif isinstance(item, RelationItem):
                if len(item.parameters) > 16:
                    raise PCWError(
                        "coverage_limit", "关系最多支持 16 个参数。", path + ".parameters"
                    )
                for i, param in enumerate(item.parameters):
                    self.require_type(param.type, f"{path}.parameters[{i}].type")
            elif isinstance(item, FormulaItem):
                if item.at not in {None, "static"}:
                    raise PCWError("missing_scene", "时间条件须有明确的动态场景。", path + ".at")
                self.formulas.append(Formula(entry, self.formula(item.expr, path + ".expr")))
            elif isinstance(item, TableItem):
                if item.at != "static":
                    raise PCWError("missing_scene", "初态表须有明确的动态场景。", path + ".at")
                self.check_table(entry)
                self.tables.append(entry)
            elif isinstance(item, RequirementItem):
                self.question(item.question, path + ".question")
                self.check_limits(item.limits, path + ".limits")
                self.requirements.append(entry)

    def require_type(self, name: str, path: str):
        if name not in self.types:
            raise PCWError("unknown_type", f"未声明类型 {name}。", path)

    def check_limits(self, limits: Limits | SolverLimits, path="limits"):
        if self.uses_solver != isinstance(limits, SolverLimits):
            raise PCWError("invalid_profile", "引用／定义／动态求解与静态枚举须使用对应的明确预算。", path)
        missing = set(self.types) - limits.objects.keys()
        extra = limits.objects.keys() - set(self.types)
        if missing or extra:
            raise PCWError(
                "invalid_limits",
                f"对象范围须对应全部类型；缺少 {sorted(missing)}，多出 {sorted(extra)}。",
                path,
            )

    def check_table(self, entry: Entry):
        item = entry.item
        assert isinstance(item, TableItem)
        path = entry.source_path
        if item.symbol in self.types:
            expected = [item.symbol]
        elif item.symbol in self.relations:
            expected = [p.type for p in self.relations[item.symbol].item.parameters]
        else:
            raise PCWError(
                "unknown_symbol", f"表格引用了未声明的类型或关系 {item.symbol}。", path + ".symbol"
            )
        seen = set()
        for i, row in enumerate(item.rows):
            row_path = f"{path}.rows[{i}]"
            if len(row) != len(expected):
                raise PCWError(
                    "arity", f"{item.symbol} 每行需要 {len(expected)} 个对象。", row_path
                )
            if tuple(row) in seen:
                raise PCWError("duplicate_row", "表格中存在重复行。", row_path)
            seen.add(tuple(row))
            for name, typ in zip(row, expected, strict=True):
                if name not in self.objects:
                    raise PCWError(
                        "unknown_object", f"未声明对象 {name}；表格不自动创建对象。", row_path
                    )
                if self.objects[name].item.type != typ:
                    raise PCWError("type_mismatch", f"{name} 不是 {typ}。", row_path)

    def formula(self, text: str, path="expr") -> Node:
        root = parse(text, path)

        def fail(code, message, node):
            raise PCWError(code, message, path, node.start, node.end)

        def term(node, env):
            if node.name in env:
                return replace(node, op="var", type_name=env[node.name])
            if node.name in self.objects:
                obj = self.objects[node.name]
                return replace(node, op="object", name=obj.id, type_name=obj.item.type)
            fail("unbound_name", f"{node.name} 既不是已声明对象，也不是当前绑定变量。", node)

        def check(node, env):
            if node.op in {"exists", "forall", "exists_one"}:
                if node.type_name not in self.types:
                    fail("unknown_type", f"未声明类型 {node.type_name}。", node)
                if node.name in env or node.name in self.objects:
                    fail("shadowed_name", f"变量 {node.name} 遮蔽已有对象或绑定，请换名。", node)
                return replace(
                    node, args=(check(node.args[0], {**env, node.name: node.type_name}),)
                )
            if node.op == "call":
                if node.name not in self.relations:
                    fail("unknown_relation", f"未声明关系 {node.name}。", node)
                params = self.relations[node.name].item.parameters
                if len(params) != len(node.args):
                    fail("arity", f"{node.name} 需要 {len(params)} 个参数。", node)
                args = tuple(term(arg, env) for arg in node.args)
                for arg, param in zip(args, params, strict=True):
                    if arg.type_name != param.type:
                        fail(
                            "type_mismatch",
                            f"{node.name} 参数需要 {param.type}，实际为 {arg.type_name}。",
                            arg,
                        )
                return replace(node, args=args)
            if node.op in {"eq", "neq"}:
                args = tuple(term(arg, env) for arg in node.args)
                if args[0].type_name != args[1].type_name:
                    fail("type_mismatch", "只支持同类型对象之间的等式。", node)
                return replace(node, args=args)
            return replace(node, args=tuple(check(arg, env) for arg in node.args))

        return check(root, {})

    def question(self, question: Question, path="question") -> tuple[list[Node], Node | None]:
        if self.uses_solver:
            from pcw.logic.history import validate_question

            return validate_question(self, question, path)
        if (
            question.mode in {"trace_valid", "reachable"}
            or any(v is not None for v in (question.at_step, question.within_steps, question.trace))
            or any(not isinstance(g, str) for g in question.given)
        ):
            raise PCWError("missing_scene", "静态问题不接受时间、动作记录或带时刻的假设。", path)
        given = [self.formula(text, f"{path}.given[{i}]") for i, text in enumerate(question.given)]
        goal = self.formula(question.expr, path + ".expr") if question.expr is not None else None
        return given, goal

    def view(self) -> list[dict]:
        formulas = {f.entry.id: f.node for f in self.formulas}
        names = {entry.id: name for name, entry in self.objects.items()}
        output = []
        for entry in self.snapshot.entries:
            item = entry.item
            if isinstance(item, TypeItem):
                detail = "独立类型；对象名单开放，除非另有完整表。"
            elif isinstance(item, ObjectItem):
                detail = f"{item.type} 类型的独立对象；不自动断言任何关系。"
            elif isinstance(item, QuotationItem):
                detail = (
                    f"陈述对象 {item.object} 的内容：{item.expr}；"
                    "此绑定不断言正文为真，也不自动产生或更新信念。"
                )
            elif isinstance(item, RelationItem):
                params = ", ".join(f"{p.name}: {p.type}" for p in item.parameters)
                kind = "基础状态" if item.temporal == "base" else "静态关系"
                detail = f"{kind} {item.name}({params})；未列全的关系保持开放。"
            elif isinstance(item, DefinitionItem):
                params = ", ".join(f"{p.name}: {p.type}" for p in item.parameters)
                meaning = "等价定义" if item.semantics == "equivalence" else "正归纳最小闭包"
                time = "静态" if item.temporal == "static" else "每个状态重新推导"
                body = item.expr if item.expr is not None else "；".join(item.rules)
                detail = f"只读派生 {item.name}({params})；{time}；{meaning}：{body}。"
            elif isinstance(item, TableItem):
                detail = (
                    f"{item.symbol} 的"
                    + ("完整表" if item.complete else "已知部分表")
                    + f"（{item.at}）：{item.rows}"
                )
            elif isinstance(item, FormulaItem):
                detail = (
                    f"{item.expr}（{item.at or 'static'}）"
                    if self.uses_solver
                    else render(formulas[entry.id], names)
                )
            elif isinstance(item, ActionItem):
                detail = (
                    f"前提：{item.requires}；允许改变：{item.modifies}；"
                    f"成组备选后果：{item.outcomes}。未列入可变位置的基础状态保持。"
                )
            elif isinstance(item, SceneItem):
                detail = (
                    f"一步一个行动，完整清单：{item.actions}；对象固定；未修改位置保持。"
                    "不自动补等待；检查步数不属于世界规律。"
                )
            else:
                detail = requirement_meaning(item)
            output.append(
                {
                    "ref": entry.id,
                    "name": item.name,
                    "kind": item.kind,
                    "meaning": detail,
                    "source_path": entry.source_path,
                    "source_text": entry.source_text,
                    "source_span": item.source.model_dump() if item.source else None,
                    "submitted_by": entry.submitted_by,
                }
            )
        return output
