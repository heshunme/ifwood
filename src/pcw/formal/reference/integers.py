"""Exact source reference for integer difference constraints, without solver imports.

Boolean/object interpretations and traces are enumerated. Integer conjunctions are
checked by negative-cycle detection, so object bounds never bound numeric values.
This reference deliberately rejects arithmetic beyond difference constraints.
"""

from __future__ import annotations

import itertools

from pcw.logic.syntax import Node

from ..common import answer, domain_options, lengths, predicates, tuples
from .semantics import evaluate, parse

ZERO = ("zero-origin",)
MAX_BRANCHES = 20000


def combine(left, right):
    if len(left) * len(right) > MAX_BRANCHES:
        raise TimeoutError("Source arithmetic branch budget exhausted")
    return [a + b for a in left for b in right]


def feasible(edges):
    """An edge (u,v,c) means v-u <= c, over mathematical integers."""
    nodes = {ZERO} | {x for u, v, _ in edges for x in (u, v)}
    distance = dict.fromkeys(nodes, 0)
    for _ in range(len(nodes)):
        changed = False
        for u, v, c in edges:
            if distance[v] > distance[u] + c:
                distance[v] = distance[u] + c
                changed = True
        if not changed:
            return {k: v - distance[ZERO] for k, v in distance.items()}
    return None


class Source:
    def __init__(self, inp, domains, values):
        self.inp, self.domains, self.values = inp, domains, values
        self.functions = {e["name"] for e in inp["world"]["entries"] if e["kind"] == "function"}

    def linear(self, node, state, after, env):
        if node.op == "integer":
            return {}, int(node.name)
        if node.op == "after":
            if after is None:
                raise ValueError("Integer after without a transition")
            return self.linear(node.args[0], after, None, env)
        if node.op == "call" and node.name in self.functions:
            args = tuple(env.get(a.name, a.name) for a in node.args)
            return {(node.name, args, state): 1}, 0
        if node.op == "sub":
            left, a = self.linear(node.args[0], state, after, env)
            right, b = self.linear(node.args[1], state, after, env)
            out = dict(left)
            for k, v in right.items():
                out[k] = out.get(k, 0) - v
            return {k: v for k, v in out.items() if v}, a - b
        raise ValueError("Non-integer source term")

    def comparison(self, node, state, after, env):
        left, a = self.linear(node.args[0], state, after, env)
        right, b = self.linear(node.args[1], state, after, env)
        coefficients = dict(left)
        for k, v in right.items():
            coefficients[k] = coefficients.get(k, 0) - v
        coefficients = {k: v for k, v in coefficients.items() if v}

        def le(sign, strict=False):
            positive = [k for k, v in coefficients.items() if v * sign == 1]
            negative = [k for k, v in coefficients.items() if v * sign == -1]
            if (
                len(positive) > 1
                or len(negative) > 1
                or any(abs(v) != 1 for v in coefficients.values())
            ):
                raise ValueError("Source reference only covers integer difference constraints")
            return [
                (
                    negative[0] if negative else ZERO,
                    positive[0] if positive else ZERO,
                    -sign * (a - b) - int(strict),
                )
            ]

        return {
            "le": lambda: [le(1)],
            "lt": lambda: [le(1, True)],
            "ge": lambda: [le(-1)],
            "gt": lambda: [le(-1, True)],
            "eq": lambda: [le(1) + le(-1)],
            "neq": lambda: [le(1, True), le(-1, True)],
        }[node.op]()

    def dnf(self, node, state=None, after=None, env=None, negative=False):
        env = env or {}
        op = node.op
        if op == "not":
            return self.dnf(node.args[0], state, after, env, not negative)
        if op in {"forall", "exists", "exists_one"}:
            choices = [
                (node.args[0], {**env, node.name: obj}) for obj in self.domains[node.type_name]
            ]
            if op == "exists_one":
                if negative:
                    # Zero true or at least two true; no assumptions on the others.
                    result = [[]]
                    for child, scope in choices:
                        result = combine(result, self.dnf(child, state, after, scope, True))
                    for (a, ea), (b, eb) in itertools.combinations(choices, 2):
                        result += combine(
                            self.dnf(a, state, after, ea), self.dnf(b, state, after, eb)
                        )
                    return result
                result = []
                for chosen in range(len(choices)):
                    conjunction = [[]]
                    for i, (child, scope) in enumerate(choices):
                        conjunction = combine(
                            conjunction, self.dnf(child, state, after, scope, i != chosen)
                        )
                    result += conjunction
                return result
            conjunction = (op == "forall") != negative
            result = [[]] if conjunction else []
            for child, scope in choices:
                part = self.dnf(child, state, after, scope, negative)
                result = combine(result, part) if conjunction else result + part
            return result
        if op == "implies":
            equivalent = Node("or", (Node("not", (node.args[0],)), node.args[1]))
            return self.dnf(equivalent, state, after, env, negative)
        if op == "iff":
            a, b = node.args
            equivalent = Node(
                "or", (Node("and", (a, b)), Node("and", (Node("not", (a,)), Node("not", (b,)))))
            )
            return self.dnf(equivalent, state, after, env, negative)
        if op in {"and", "or"}:
            conjunction = (op == "and") != negative
            result = [[]] if conjunction else []
            for child in node.args:
                part = self.dnf(child, state, after, env, negative)
                result = combine(result, part) if conjunction else result + part
                if len(result) > MAX_BRANCHES:
                    raise TimeoutError("Source arithmetic branch budget exhausted")
            return result

        def numeric(n):
            return (
                n.op in {"integer", "sub"}
                or (n.op == "call" and n.name in self.functions)
                or any(numeric(a) for a in n.args)
            )

        if op in {"eq", "neq", "lt", "le", "gt", "ge"} and numeric(node):
            if negative:
                op = {"eq": "neq", "neq": "eq", "lt": "ge", "le": "gt", "gt": "le", "ge": "lt"}[op]
            return self.comparison(Node(op, node.args), state, after, env)
        value = evaluate(node, self.domains, self.values, state, after, env)
        return [[]] if bool(value) != negative else []

    def context(self, q, actions):
        n = len(actions)
        entries = self.inp["world"]["entries"]
        result = [[]]

        def add(tree, state=None, after=None, env=None):
            nonlocal result
            result = combine(result, self.dnf(tree, state, after, env))

        for e in entries:
            if e["kind"] == "definition":
                raise ValueError("Integer/definition combinations are outside the source reference")
            if e["kind"] in {"fact", "constraint"}:
                times = {
                    None: [None],
                    "static": [None],
                    "initial": [0],
                    "all_states": range(n + 1),
                    "each_transition": range(n),
                }[e.get("at")]
                for t in times:
                    add(parse(e["expr"]), t, t + 1 if e.get("at") == "each_transition" else None)
            if e["kind"] == "table":
                rows = {tuple(r) for r in e["rows"]}
                actual = (
                    {(x,) for x in self.domains[e["symbol"]]}
                    if e["symbol"] in self.domains
                    else self.values[e["symbol"], None if e["at"] == "static" else 0]
                )
                if not rows <= actual or (e["complete"] and rows != actual):
                    return []
        definitions = {e["name"]: e for e in entries if e["kind"] == "action"}
        for t, call in enumerate(actions):
            action = definitions[call["action"]]
            env = dict(zip([p["name"] for p in action["parameters"]], call["args"], strict=True))
            add(parse(action["requires"]), t, env=env)
            add(Node("or", tuple(parse(e) for e in action["outcomes"])), t, t + 1, env)
            allowed = set()
            for expr in action["modifies"]:
                node = parse(expr)
                allowed.add((node.name, tuple(env.get(a.name, a.name) for a in node.args)))
            for pred in predicates(self.inp):
                if pred["temporal"] != "base":
                    continue
                for args in tuples(pred, self.domains):
                    if (pred["name"], args) in allowed:
                        continue
                    node = Node(
                        "call", tuple(Node("name", name=a) for a in args), name=pred["name"]
                    )
                    add(
                        Node(
                            "eq" if pred["kind"] == "function" else "iff",
                            (node, Node("after", (node,))),
                        ),
                        t,
                        t + 1,
                    )
        for obs in q["given"]:
            add(parse(obs["expr"]), {"static": None, "initial": 0, "final": n}[obs["at"]])
        return result


def reference(inp, q):
    counts = dict(
        contexts=0,
        target_true=0,
        target_false=0,
        assignments_examined=0,
        integer_conjunctions_checked=0,
    )
    for domains in domain_options(inp):
        calls = []
        for e in inp["world"]["entries"]:
            if e["kind"] == "action" and e["name"] in inp["world"]["scene"]["actions"]:
                calls.extend(
                    dict(action=e["name"], args=list(args))
                    for args in itertools.product(*(domains[p["type"]] for p in e["parameters"]))
                )
        for n in lengths(q):
            positions = [
                (e["name"], t, args)
                for e in predicates(inp)
                if e["kind"] == "relation"
                for t in ([None] if e["temporal"] == "static" else range(n + 1))
                for args in tuples(e, domains)
            ]
            if len(positions) > 20:
                raise TimeoutError("Source Boolean enumeration budget exhausted")
            for bits in itertools.product((False, True), repeat=len(positions)):
                values = {
                    (e["name"], t): set()
                    for e in predicates(inp)
                    if e["kind"] == "relation"
                    for t in ([None] if e["temporal"] == "static" else range(n + 1))
                }
                for (name, t, args), bit in zip(positions, bits, strict=True):
                    if bit:
                        values[name, t].add(args)
                source = Source(inp, domains, values)
                traces = (
                    [q["trace"]] if q["trace"] is not None else itertools.product(calls, repeat=n)
                )
                for trace in traces:
                    counts["assignments_examined"] += 1
                    context = source.context(q, list(trace))

                    def satisfiable(conjunctions):
                        for edges in conjunctions:
                            counts["integer_conjunctions_checked"] += 1
                            if feasible(edges) is not None:
                                return True
                        return False

                    if not satisfiable(context):
                        continue
                    counts["contexts"] += 1
                    for negative, key in [(False, "target_true"), (True, "target_false")]:
                        target = (
                            source.dnf(parse(q["expr"]), n, negative=negative)
                            if q["expr"]
                            else ([[]] if not negative else [])
                        )
                        counts[key] += int(satisfiable(combine(context, target)))
    matching = counts["target_false" if q["mode"] == "necessary" else "target_true"] > 0
    return dict(
        outcome=answer(q["mode"], counts["contexts"] > 0, matching, True),
        counts=counts,
        completed=True,
        method="source Boolean/trace enumeration plus exact integer difference-constraint negative-cycle checks; counts are feasible symbolic branches, not integer models",
    )
