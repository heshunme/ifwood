"""Independent source interpreter and tiny finite reference; no solver or manual model imports."""

from __future__ import annotations

import copy
import itertools
from functools import lru_cache

from ..common import answer, digest, domain_options, lengths, predicates, tuples
from .syntax import HistoryParser


@lru_cache(maxsize=512)
def parse(expr, *, allow_integers=True):
    p = HistoryParser(expr, "calibration.expr", allow_integers=allow_integers)
    node = p.formula()
    if p.token.text:
        p.fail("Unexpected trailing expression")
    return node


def quotation_registry(inp):
    """Read literal bindings independently of the compiler; these assert no truth.

    This experiment supports static ground relation literals. Quotation identity
    is declared object identity, never equality of the referenced formulas.
    """
    entries = inp["world"]["entries"]
    objects = {e["name"]: e["type"] for e in entries if e["kind"] == "object"}
    relations = {e["name"]: e for e in entries if e["kind"] == "relation"}
    quotes = [(i, e) for i, e in enumerate(entries) if e["kind"] == "quotation"]
    types = {objects[e["name"]] for _, e in quotes if e["name"] in objects}
    result, seen = [], set()
    for i, entry in quotes:
        name = entry["name"]
        if name not in objects or name in seen:
            raise ValueError("Quotation needs a unique binding to a declared object")
        seen.add(name)
        node = parse(entry["expr"])
        atom = node.args[0] if node.op == "not" else node
        relation = relations.get(atom.name) if atom.op == "call" else None
        if relation is None or relation["temporal"] != "static":
            raise ValueError("Quotation must reference a static base relation literal")
        params = relation["parameters"]
        if len(atom.args) != len(params) or any(
            a.op != "name" or objects.get(a.name) != p["type"] or p["type"] in types
            for a, p in zip(atom.args, params, strict=False)
        ):
            raise ValueError("Quotation arguments must be typed ground non-statement objects")
        result.append(
            dict(
                object=name,
                type=objects[name],
                symbol=atom.name,
                args=[a.name for a in atom.args],
                positive=node.op != "not",
                source=f"world.entries[{i}].expr",
            )
        )
    return result


def evaluate(node, domains, values, state=None, after=None, env=None):
    env = env or {}

    def ev(child, **kwargs):
        return evaluate(child, domains, values, state, after, env, **kwargs)

    op = node.op
    if op in {"true", "false"}:
        return op == "true"
    if op == "integer":
        return int(node.name)
    if op == "name":
        return env.get(node.name, node.name)
    if op == "call":
        time = None if (node.name, None) in values else state
        table = values[node.name, time]
        args = tuple(ev(arg) for arg in node.args)
        return table[args] if isinstance(table, dict) else args in table
    if op == "after":
        if after is None:
            raise ValueError("after without a transition")
        return evaluate(node.args[0], domains, values, after, None, env)
    if op in {"forall", "exists", "exists_one"}:
        results = [
            evaluate(node.args[0], domains, values, state, after, {**env, node.name: x})
            for x in domains[node.type_name]
        ]
        return {"forall": all, "exists": any, "exists_one": lambda xs: sum(xs) == 1}[op](results)
    args = [ev(a) for a in node.args]
    return {
        "not": lambda: not args[0],
        "and": lambda: all(args),
        "or": lambda: any(args),
        "implies": lambda: not args[0] or args[1],
        "iff": lambda: args[0] == args[1],
        "eq": lambda: args[0] == args[1],
        "neq": lambda: args[0] != args[1],
        "lt": lambda: args[0] < args[1],
        "le": lambda: args[0] <= args[1],
        "gt": lambda: args[0] > args[1],
        "ge": lambda: args[0] >= args[1],
        "sub": lambda: args[0] - args[1],
    }[op]()


def recompute(inp, domains, values, steps=0):
    """Rebuild source definitions independently of the compiler's dependency/round plan."""
    definitions = {e["name"]: e for e in inp["world"]["entries"] if e["kind"] == "definition"}

    def trees(entry):
        if entry["semantics"] == "equivalence":
            return [parse(entry["expr"])]
        if entry["semantics"] == "least-positive-fixed-point":
            return [parse(s) for s in entry["rules"]]
        raise ValueError("Unsupported source definition semantics")

    def references(node):
        found = {node.name} if node.op == "call" and node.name in definitions else set()
        for child in node.args:
            found.update(references(child))
        return found

    dependencies = {
        n: set().union(*(references(t) for t in trees(e))) for n, e in definitions.items()
    }

    def reaches(start, target):
        frontier, seen = [start], set()
        while frontier:
            current = frontier.pop()
            if current == target:
                return True
            if current not in seen:
                seen.add(current)
                frontier.extend(dependencies[current] - seen)
        return False

    pending = set(definitions)
    while pending:
        ready = None
        for name in definitions:
            if name in pending:
                group = {n for n in pending if reaches(name, n) and reaches(n, name)}
                if all(not (dependencies[n] & pending) - group for n in group):
                    ready = group
                    break
        if ready is None:
            raise ValueError("Unresolved source definition dependency")
        names = [n for n in definitions if n in ready]
        recursive = len(names) > 1 or names[0] in dependencies[names[0]]
        if recursive and any(definitions[n]["semantics"] == "equivalence" for n in names):
            raise ValueError("Cyclic source equivalence")
        temporal = {definitions[n]["temporal"] for n in names}
        if len(temporal) != 1 or not temporal <= {"static", "derived-state"}:
            raise ValueError("Mixed or unsupported definition temporal scope")
        for time in [None] if temporal == {"static"} else range(steps + 1):
            for name in names:
                values[name, time] = set()
            while True:
                new = {}
                for name in names:
                    definition = definitions[name]
                    new[name, time] = {
                        args
                        for args in tuples(definition, domains)
                        if any(
                            evaluate(
                                tree,
                                domains,
                                values,
                                state=time,
                                env=dict(
                                    zip(
                                        [p["name"] for p in definition["parameters"]],
                                        args,
                                        strict=True,
                                    )
                                ),
                            )
                            for tree in trees(definition)
                        )
                    }
                if all(values[k] == v for k, v in new.items()):
                    break
                if recursive and any(not values[k] <= v for k, v in new.items()):
                    raise ValueError("Non-monotone source definition iteration")
                values.update(new)
                if not recursive:
                    break
        pending -= ready


def legal(inp, q, domains, values, actions):
    entries = inp["world"]["entries"]
    dynamic = inp["world"]["scene"] is not None
    final = len(actions) if dynamic else None

    def holds(expr, time=None, after=None, env=None):
        return evaluate(parse(expr), domains, values, time, after, env)

    for entry in entries:
        if entry["kind"] in {"fact", "constraint"}:
            # Omitted author scope is static; serialized optional fields can be null.
            time = entry.get("at") or "static"
            if time == "static" and not holds(entry["expr"]):
                return False
            if time == "initial" and not holds(entry["expr"], 0):
                return False
            if time == "all_states" and not all(holds(entry["expr"], i) for i in range(final + 1)):
                return False
            if time == "each_transition" and not all(
                holds(entry["expr"], i, i + 1) for i in range(final)
            ):
                return False
        if entry["kind"] == "table":
            rows = {tuple(row) for row in entry["rows"]}
            if entry["symbol"] in domains:
                actual = {(x,) for x in domains[entry["symbol"]]}
            else:
                actual = values[entry["symbol"], 0 if entry["at"] == "initial" else None]
            if not rows <= actual or (entry["complete"] and rows != actual):
                return False
    if dynamic:
        scene = inp["world"]["scene"]
        if scene != {
            "step": "one-ground-action",
            "frame": "unmodified-base-locations-persist",
            "domain": "fixed-within-history",
            "actions": scene["actions"],
            "actions_complete": True,
        }:
            raise ValueError("Unsupported scene in reference slice")
        definitions = {e["name"]: e for e in entries if e["kind"] == "action"}
        if q["trace"] is not None and actions != q["trace"]:
            return False
        for i, call in enumerate(actions):
            if call["action"] not in scene["actions"]:
                return False
            action = definitions[call["action"]]
            if len(call["args"]) != len(action["parameters"]):
                return False
            env = {}
            for param, value in zip(action["parameters"], call["args"], strict=True):
                if value not in domains[param["type"]]:
                    return False
                env[param["name"]] = value
            if not holds(action["requires"], i, env=env):
                return False
            if not any(holds(effect, i, i + 1, env) for effect in action["outcomes"]):
                return False
            allowed = set()
            for expr in action["modifies"]:
                node = parse(expr)
                if node.op != "call":
                    raise ValueError("Non-ground location in manual calibration")
                allowed.add((node.name, tuple(env.get(a.name, a.name) for a in node.args)))
            for pred in predicates(inp):
                if pred["kind"] in {"relation", "function"} and pred["temporal"] == "base":
                    for args in tuples(pred, domains):
                        if (pred["name"], args) not in allowed:
                            before_table, after_table = (
                                values[pred["name"], i],
                                values[pred["name"], i + 1],
                            )
                            before = (
                                before_table[args]
                                if pred["kind"] == "function"
                                else args in before_table
                            )
                            after = (
                                after_table[args]
                                if pred["kind"] == "function"
                                else args in after_table
                            )
                            if before != after:
                                return False
    for observation in q["given"]:
        time = {"static": None, "initial": 0, "final": final}[observation["at"]]
        if not holds(observation["expr"], time):
            return False
    return True


def witness(inp, q, domains, values, actions):
    def valuation(time):
        return {
            "relations": {
                name: [list(row) for row in sorted(rows)]
                for (name, t), rows in values.items()
                if t == time and not isinstance(rows, dict)
            },
            "integers": {
                name: [dict(args=list(args), value=value) for args, value in sorted(rows.items())]
                for (name, t), rows in values.items()
                if t == time and isinstance(rows, dict)
            },
        }

    return dict(
        format="pcw-backend-witness-v1",
        input_sha256=digest(inp),
        question=q["id"],
        domains=domains,
        static=valuation(None),
        states=[valuation(i) for i in range(len(actions) + 1)] if inp["world"]["scene"] else [],
        actions=actions,
    )


def verify(inp, q, data, role):
    if data["input_sha256"] != digest(inp) or data["question"] != q["id"]:
        raise ValueError("Witness input binding differs")
    domains = data["domains"]
    if domains.keys() != inp["bounds"]["objects"].keys():
        raise ValueError("Witness type domains differ")
    for typ, objects in domains.items():
        if len(objects) != len(set(objects)) or len(objects) > inp["bounds"]["objects"][typ]:
            raise ValueError("Invalid domain size or duplicate identity")
        named = {
            e["name"] for e in inp["world"]["entries"] if e["kind"] == "object" and e["type"] == typ
        }
        if not named <= set(objects):
            raise ValueError("Missing declared objects")
    flat = [x for objects in domains.values() for x in objects]
    if len(flat) != len(set(flat)):
        raise ValueError("Types must be disjoint")
    actions = data["actions"]
    dynamic = inp["world"]["scene"] is not None
    if len(actions) not in lengths(q):
        raise ValueError("Wrong history length")
    if len(data["states"]) != (len(actions) + 1 if dynamic else 0):
        raise ValueError("Missing or extra states")
    values = {}
    for time, valuation in [(None, data["static"]), *enumerate(data["states"])]:
        required = [p for p in predicates(inp) if (p["temporal"] == "static") == (time is None)]
        if set(valuation["relations"]) != {
            p["name"] for p in required if p["kind"] != "function"
        } or set(valuation["integers"]) != {p["name"] for p in required if p["kind"] == "function"}:
            raise ValueError("Missing, extra or unsupported valuation symbols")
        for pred in required:
            if pred["kind"] == "function":
                rows = valuation["integers"][pred["name"]]
                table = {tuple(row["args"]): row["value"] for row in rows}
                if (
                    len(table) != len(rows)
                    or set(table) != set(tuples(pred, domains))
                    or any(type(x) is not int for x in table.values())
                ):
                    raise ValueError("Integer valuation must be total, typed and exact")
                values[pred["name"], time] = table
                continue
            rows = valuation["relations"][pred["name"]]
            typed = set(tuples(pred, domains))
            given = {tuple(row) for row in rows}
            if len(rows) != len(given) or not given <= typed:
                raise ValueError("Ill-typed or duplicate tuple")
            values[pred["name"], time] = given
    checked = copy.deepcopy(values)
    recompute(inp, domains, checked, len(actions))
    if checked != values:
        raise ValueError(
            "Derived table disagrees with source definition (least fixed point or equivalence)"
        )
    if not legal(inp, q, domains, values, actions):
        raise ValueError("Witness violates original world/history/assumptions")
    if q["expr"] and role != "base_witness":
        value = evaluate(parse(q["expr"]), domains, values, len(actions) if dynamic else None)
        if value != (role != "counterexample"):
            raise ValueError("Witness does not establish its target or counterexample")
    return True


def reference(inp, q):
    """Enumerate the declared small Boolean slice, with no backend encoding dependency."""
    if any(e["kind"] == "function" for e in inp["world"]["entries"]):
        from .integers import reference as integer_reference

        return integer_reference(inp, q)
    dynamic = inp["world"]["scene"] is not None
    entries = inp["world"]["entries"]
    counts = {"contexts": 0, "target_true": 0, "target_false": 0, "assignments_examined": 0}
    for domains in domain_options(inp):
        action_calls = []
        if dynamic:
            for entry in entries:
                if entry["kind"] == "action" and entry["name"] in inp["world"]["scene"]["actions"]:
                    for args in itertools.product(
                        *(domains[p["type"]] for p in entry["parameters"])
                    ):
                        action_calls.append(dict(action=entry["name"], args=list(args)))
        for n in lengths(q):
            base = {}
            free = []
            for pred in predicates(inp):
                if pred["kind"] != "relation":
                    continue
                for time in [None] if pred["temporal"] == "static" else range(n + 1):
                    base[pred["name"], time] = set()
                    table = next(
                        (
                            e
                            for e in entries
                            if e["kind"] == "table"
                            and e["symbol"] == pred["name"]
                            and e["complete"]
                            and (e["at"] == "static" or time == 0)
                        ),
                        None,
                    )
                    if table:
                        base[pred["name"], time] = {tuple(row) for row in table["rows"]}
                    else:
                        free.extend((pred["name"], time, args) for args in tuples(pred, domains))
            if len(free) > 20:
                raise ValueError("Finite reference budget: more than 20 free Boolean locations")
            traces = (
                [q["trace"]]
                if q["trace"] is not None
                else list(itertools.product(action_calls, repeat=n))
            )
            for bits in itertools.product((False, True), repeat=len(free)):
                counts["assignments_examined"] += 1
                values = {key: set(value) for key, value in base.items()}
                for (name, time, args), bit in zip(free, bits, strict=True):
                    if bit:
                        values[name, time].add(args)
                recompute(inp, domains, values, n)
                for trace in traces:
                    trace = list(trace)
                    if not legal(inp, q, domains, values, trace):
                        continue
                    counts["contexts"] += 1
                    target = (
                        True
                        if q["expr"] is None
                        else evaluate(parse(q["expr"]), domains, values, n if dynamic else None)
                    )
                    counts["target_true" if target else "target_false"] += 1
    matching = counts["target_false" if q["mode"] == "necessary" else "target_true"] > 0
    return dict(
        outcome=answer(q["mode"], counts["contexts"] > 0, matching, dynamic),
        counts=counts,
        completed=True,
        method="source-level finite enumeration, not a proof certificate",
    )


def existing_static_reference(inp, q):
    """Reuse the unmodified application checker only for its supported static slice."""
    from pcw.logic.checker import check
    from pcw.logic.world import World
    from pcw.models import Limits, Question, Snapshot

    if inp["world"]["scene"] or any(
        e["kind"] not in {"type", "object", "relation", "fact", "constraint", "table"}
        for e in inp["world"]["entries"]
    ):
        return None
    entries = [
        dict(
            id=f"entry{i}",
            item={k: v for k, v in e.items() if k != "at"},
            source_text="calibration static projection",
            source_path=f"entries[{i}]",
            submitted_by="assistant",
        )
        for i, e in enumerate(inp["world"]["entries"])
    ]
    world = World(
        Snapshot.model_validate(dict(world=inp["case"], scope="calibration", entries=entries))
    )
    question = Question(
        name=q["id"], mode=q["mode"], expr=q["expr"], given=[x["expr"] for x in q["given"]]
    )
    result = check(
        world,
        question,
        Limits(
            objects=inp["bounds"]["objects"], max_interpretations=100000, max_operations=10000000
        ),
    )
    return dict(
        status=result.state,
        answer=result.answer,
        satisfiable=result.satisfiable,
        diagnostic="empty_context" if result.state == "no_models" else None,
    )
