"""Bounded finite interpretations; missing author facts are never closed by default."""

from __future__ import annotations

import itertools
from dataclasses import dataclass

from pcw.logic.syntax import Node
from pcw.logic.world import World
from pcw.models import Interpretation, Limits, Question, Result, TableItem


class Exhausted(Exception):
    pass


@dataclass
class Budget:
    limits: Limits
    operations: int = 0
    interpretations: int = 0

    def tick(self):
        if self.operations >= self.limits.max_operations:
            raise Exhausted("达到 max_operations 操作预算。")
        self.operations += 1

    def model(self):
        if self.interpretations >= self.limits.max_interpretations:
            raise Exhausted("达到 max_interpretations 解释预算。")
        self.interpretations += 1


def evaluate(node: Node, domains, relations, env, budget: Budget):
    budget.tick()
    op = node.op
    if op == "object":
        return node.name
    if op == "var":
        return env[node.name]
    if op in {"true", "false"}:
        return op == "true"
    if op == "call":
        return (
            tuple(evaluate(a, domains, relations, env, budget) for a in node.args)
            in relations[node.name]
        )
    if op in {"eq", "neq"}:
        equal = evaluate(node.args[0], domains, relations, env, budget) == evaluate(
            node.args[1], domains, relations, env, budget
        )
        return equal if op == "eq" else not equal
    if op == "not":
        return not evaluate(node.args[0], domains, relations, env, budget)
    if op == "and":
        return all(evaluate(a, domains, relations, env, budget) for a in node.args)
    if op == "or":
        return any(evaluate(a, domains, relations, env, budget) for a in node.args)
    if op == "implies":
        return not evaluate(node.args[0], domains, relations, env, budget) or evaluate(
            node.args[1], domains, relations, env, budget
        )
    if op == "iff":
        return evaluate(node.args[0], domains, relations, env, budget) == evaluate(
            node.args[1], domains, relations, env, budget
        )

    def values():
        for value in domains[node.type_name]:
            budget.tick()
            yield evaluate(node.args[0], domains, relations, {**env, node.name: value}, budget)

    if op == "exists":
        return any(values())
    if op == "forall":
        return all(values())
    if op == "exists_one":
        found = 0
        for value in values():
            found += bool(value)
            if found > 1:
                return False
        return found == 1
    raise AssertionError(op)


def domains_for(world: World, limits: Limits, budget: Budget):
    types = sorted(world.types)
    named = {
        typ: sorted(e.id for e in world.objects.values() if e.item.type == typ) for typ in types
    }
    complete: dict[str, list[set[str]]] = {typ: [] for typ in types}
    for entry in world.tables:
        item = entry.item
        if item.symbol in world.types and item.complete:
            complete[item.symbol].append({world.objects[row[0]].id for row in item.rows})

    def walk(index, domains):
        budget.tick()
        if index == len(types):
            yield domains
            return
        typ = types[index]
        known = named[typ]
        if complete[typ]:
            # Every authored object exists. Complete extent cannot silently delete one.
            if any(extent != set(known) for extent in complete[typ]):
                return
            sizes = [len(known)]
        else:
            sizes = range(len(known), limits.objects[typ] + 1)
        for size in sizes:
            budget.tick()
            domain = list(known)
            for n in range(size - len(known)):
                budget.tick()
                domain.append(f"@anonymous:{typ}:{n + 1}")
            yield from walk(index + 1, {**domains, typ: domain})

    yield from walk(0, {})


def interpretations(world: World, limits: Limits, budget: Budget):
    for domains in domains_for(world, limits, budget):
        cells = []
        fixed: dict[tuple[str, tuple[str, ...]], bool] = {}
        conflict = False
        for entry in world.tables:
            item = entry.item
            assert isinstance(item, TableItem)
            if item.symbol not in world.relations:
                continue
            rows = {tuple(world.objects[name].id for name in row) for row in item.rows}
            params = world.relations[item.symbol].item.parameters
            for args in itertools.product(*(domains[p.type] for p in params)):
                budget.tick()
                if item.complete or args in rows:
                    key = (item.symbol, args)
                    value = args in rows
                    if key in fixed and fixed[key] != value:
                        conflict = True
                    fixed[key] = value
        if conflict:
            continue
        for name in sorted(world.relations):
            params = world.relations[name].item.parameters
            for args in itertools.product(*(domains[p.type] for p in params)):
                budget.tick()
                if (name, args) not in fixed:
                    cells.append((name, args))
        for assignment in range(1 << len(cells)):
            budget.model()
            relations = {name: set() for name in world.relations}
            for (name, args), value in fixed.items():
                budget.tick()
                if value:
                    relations[name].add(args)
            for bit, (name, args) in enumerate(cells):
                budget.tick()
                if assignment & (1 << bit):
                    relations[name].add(args)
            if all(evaluate(f.node, domains, relations, {}, budget) for f in world.formulas):
                yield domains, relations


def evidence(world: World, domains, relations) -> Interpretation:
    return Interpretation(
        domains=domains,
        named_objects={name: entry.id for name, entry in world.objects.items()},
        relations={name: [list(row) for row in sorted(rows)] for name, rows in relations.items()},
    )


def check(world: World, question: Question, limits: Limits) -> Result:
    world.check_limits(limits)
    given, goal = world.question(question)
    budget = Budget(limits)
    basis = [
        f"{entry.id}: {entry.item.name}"
        for entry in world.snapshot.entries
        if entry.item.kind != "requirement"
    ]
    common = {"question": question, "limits": limits, "basis": basis, "engine": "finite-v1"}
    for typ in world.types:
        known = sum(e.item.type == typ for e in world.objects.values())
        if limits.objects[typ] < known:
            return Result(
                **common,
                state="invalid_range",
                answer=None,
                satisfiable=None,
                reason=f"{typ} 已声明 {known} 个独立对象，超过本次上限 {limits.objects[typ]}；未判定世界矛盾。",
            )
    positive = negative = base = None

    def result(state, answer, exhausted, reason):
        return Result(
            **common,
            state=state,
            answer=answer,
            satisfiable=True if base else (False if exhausted else None),
            base_witness=base,
            witness=positive,
            counterexample=negative,
            exhausted=exhausted,
            interpretations=budget.interpretations,
            operations=budget.operations,
            reason=reason,
        )

    scope = f"对象上限 {limits.objects}；静态开放解释。"
    try:
        for domains, relations in interpretations(world, limits, budget):
            if not all(evaluate(node, domains, relations, {}, budget) for node in given):
                continue
            current = evidence(world, domains, relations)
            base = base or current
            holds = True if goal is None else evaluate(goal, domains, relations, {}, budget)
            if holds:
                positive = positive or current
            else:
                negative = negative or current
            if question.mode == "consistent" or (
                holds and question.mode in {"possible", "witness"}
            ):
                return result(
                    "answered",
                    True,
                    False,
                    scope + "找到满足全部条件的完整解释；该见证不是正式设定。",
                )
            if not holds and question.mode == "necessary":
                return result(
                    "answered",
                    False,
                    False,
                    scope + "找到命题不成立的合法反例；这不表示命题必然为假。",
                )
    except Exhausted as exc:
        return result(
            "incomplete", None, False, scope + str(exc) + "未完成所需检查，不能将未找到解释作无解。"
        )
    if base is None:
        answer = None if question.mode == "necessary" else False
        return result(
            "no_models",
            answer,
            True,
            scope
            + "已完整排除范围内全部解释；世界条件与临时假设在此范围无合法情形。未声称任意规模都无解。",
        )
    answer = question.mode == "necessary"
    reason = (
        "已完整排除范围内的反例，且原条件有合法解释。"
        if answer
        else "原条件有合法解释，但已完整排除范围内满足目标的解释。"
    )
    return result("answered", answer, True, scope + reason)


def verify(world: World, model: Interpretation, question: Question, limits: Limits) -> bool:
    """Validate evidence as an interpretation, including extents and implicit false tuples."""
    world.check_limits(limits)
    if model is None:
        return False
    if set(model.domains) != set(world.types) or set(model.relations) != set(world.relations):
        return False
    named = {name: entry.id for name, entry in world.objects.items()}
    if model.named_objects != named:
        return False
    used = set()
    for typ, values in model.domains.items():
        if (
            len(values) != len(set(values))
            or len(values) > limits.objects[typ]
            or used.intersection(values)
        ):
            return False
        used.update(values)
        if not {e.id for e in world.objects.values() if e.item.type == typ}.issubset(values):
            return False
    relations = {name: {tuple(row) for row in rows} for name, rows in model.relations.items()}
    for name, rows in relations.items():
        params = world.relations[name].item.parameters
        if any(
            len(row) != len(params)
            or any(value not in model.domains[p.type] for value, p in zip(row, params, strict=True))
            for row in rows
        ):
            return False
    for entry in world.tables:
        item = entry.item
        rows = {tuple(named[value] for value in row) for row in item.rows}
        actual = (
            {(value,) for value in model.domains[item.symbol]}
            if item.symbol in world.types
            else relations[item.symbol]
        )
        if (item.complete and rows != actual) or not rows.issubset(actual):
            return False
    given, goal = world.question(question)
    budget = Budget(limits)
    try:
        return (
            all(evaluate(f.node, model.domains, relations, {}, budget) for f in world.formulas)
            and all(evaluate(f, model.domains, relations, {}, budget) for f in given)
            and (goal is None or evaluate(goal, model.domains, relations, {}, budget))
        )
    except Exhausted:
        return False
