"""Two hand-specialized world encodings. Source-world evaluation lives elsewhere."""

from __future__ import annotations

import itertools

from .common import slots
from .semantics import parse


class Layout:
    def __init__(self, inp, config, domains, n):
        self.inp, self.c, self.domains, self.n = inp, config, domains, n
        self.slots = slots(inp, domains, n)
        self.alias = {slot: f"v{i}" for i, slot in enumerate(self.slots)}
        self.choices = [f"action{i}" for i in range(n)] if config["family"] == "key" else []
        self.objects = {
            x: f"o{i}" for i, x in enumerate(itertools.chain.from_iterable(domains.values()))
        }
        self.types = {typ: f"D{i}" for i, typ in enumerate(domains)}
        self.predicates = {
            e["name"]: e for e in inp["world"]["entries"] if e["kind"] in {"relation", "definition"}
        }
        self.symbols = {name: f"r{i}" for i, name in enumerate(self.predicates)}

    def slot(self, name, args, step):
        return name, tuple(args), None if self.predicates[name]["temporal"] == "static" else step

    def source_map(self):
        return [
            {"alias": alias, "symbol": name, "args": list(args), "step": time}
            for (name, args, time), alias in self.alias.items()
        ]


def question_expr(text, layout, atom, operations, step):
    """Finite question lowering, separate from manually encoded world conditions."""

    def visit(node, env):
        if node.op in {"true", "false"}:
            return operations[node.op]()
        if node.op == "name":
            return env.get(node.name, node.name)
        if node.op == "call":
            return atom(node.name, [visit(x, env) for x in node.args], step)
        if node.op in {"forall", "exists", "exists_one"}:
            values = [
                visit(node.args[0], {**env, node.name: x}) for x in layout.domains[node.type_name]
            ]
            return operations[node.op](*values)
        if node.op in {"eq", "neq"}:
            same = visit(node.args[0], env) == visit(node.args[1], env)
            return operations["true" if same == (node.op == "eq") else "false"]()
        return operations[node.op](*(visit(x, env) for x in node.args))

    return visit(parse(text), {})


class SMT:
    def __init__(self, layout):
        import z3

        self.z = z3
        self.layout = layout
        self.variables = {name: z3.Bool(name) for name in [*layout.alias.values(), *layout.choices]}
        self.solver = z3.Solver()
        self.ops = {
            "true": lambda: z3.BoolVal(True),
            "false": lambda: z3.BoolVal(False),
            "and": z3.And,
            "or": z3.Or,
            "not": z3.Not,
            "implies": z3.Implies,
            "iff": lambda a, b: a == b,
            "forall": z3.And,
            "exists": z3.Or,
            "exists_one": lambda *xs: z3.Sum([z3.If(x, 1, 0) for x in xs]) == 1,
        }
        self.encode_world()

    def atom(self, name, args, step=None):
        return self.variables[self.layout.alias[self.layout.slot(name, args, step)]]

    def encode_world(self):
        z, layout, c = self.z, self.layout, self.layout.c
        add = self.solver.add
        if c["family"] == "heir":
            add(
                z.Or(
                    [
                        self.atom(c["relation"], [x, c["owner"]])
                        for x in layout.domains[c["type"]]
                        if x != c["owner"]
                    ]
                )
            )
        elif c["family"] == "key":

            def key(t):
                return self.atom(c["key"], [c["person"], c["door"]], t)

            def door(t):
                return self.atom(c["open"], [c["door"]], t)

            add(key(0), z.Not(door(0)))
            for t, choice in enumerate(layout.choices):
                opening = self.variables[choice]
                effect = key(t + 1) if c["preserve"] else z.Not(key(t + 1))
                add(z.Implies(opening, z.And(key(t), z.Not(door(t)), door(t + 1), effect)))
                if c["wait_action"]:
                    add(
                        z.Implies(
                            z.Not(opening), z.And(key(t + 1) == key(t), door(t + 1) == door(t))
                        )
                    )
                else:
                    add(opening)
        elif c["family"] == "branch":

            def at(room, t):
                return self.atom(c["where"], [c["person"], c[room]], t)

            def has(token, t):
                return self.atom(c["holds"], [c["person"], c[token]], t)

            add(at("outside", 0), z.Not(has("gold", 0)), z.Not(has("silver", 0)))
            for t in range(layout.n + 1):
                add(z.PbEq([(at(room, t), 1) for room in ("outside", "red", "blue")], 1))
                if c["single_token"]:
                    add(z.Implies(z.Not(at("outside", t)), z.Xor(has("gold", t), has("silver", t))))
                add(z.Implies(z.Not(at("outside", t)), has("gold", t)))
            for t in range(layout.n):
                add(
                    at("outside", t),
                    z.Or(
                        z.And(at("red", t + 1), has("gold", t + 1)),
                        z.And(at("blue", t + 1), has("silver", t + 1)),
                    ),
                )
        elif c["family"] == "ancestor":
            objects = layout.domains[c["type"]]
            pairs = list(itertools.product(objects, repeat=2))
            edges = {tuple(row) for row in c["edges"]}
            parent = {(x, y): self.atom(c["parent"], [x, y]) for x, y in pairs}
            for pair in pairs:
                add(parent[pair] == (pair in edges))
            previous = parent
            # Paths of lengths 1..N suffice for reachability on N finite objects,
            # including a shortest nonempty cycle for a self-ancestor query.
            for k in range(2, len(objects) + 1):
                current = {}
                for i, (x, y) in enumerate(pairs):
                    current[x, y] = z.Bool(f"closure{k}_{i}")
                    add(
                        current[x, y]
                        == z.Or(
                            parent[x, y],
                            z.Or([z.And(parent[x, mid], previous[mid, y]) for mid in objects]),
                        )
                    )
                previous = current
            for x, y in pairs:
                add(self.atom(c["ancestor"], [x, y]) == previous[x, y])
        else:
            raise ValueError("Uncalibrated family")

    def expression(self, text, step):
        return question_expr(text, self.layout, self.atom, self.ops, step)

    def add_constraint(self, expr):
        self.solver.add(expr)

    def force_action(self, t, call):
        c = self.layout.c
        if c["family"] == "key":
            if call == {"action": c["open_action"], "args": [c["person"], c["door"]]}:
                self.add_constraint(self.variables[self.layout.choices[t]])
            elif c["wait_action"] and call == {"action": c["wait_action"], "args": []}:
                self.add_constraint(self.z.Not(self.variables[self.layout.choices[t]]))
            else:
                self.add_constraint(self.z.BoolVal(False))
        elif c["family"] == "branch" and call == {"action": c["action"], "args": []}:
            pass
        else:
            self.add_constraint(self.z.BoolVal(False))

    def solve(self, folder):
        text = self.solver.to_smt2()
        (folder / "problem.smt2").write_text(text)
        status = str(self.solver.check())
        if status != "sat":
            return status, None, self.solver.reason_unknown() if status == "unknown" else ""
        model = self.solver.model()
        (folder / "raw-model.txt").write_text(str(model))
        return (
            status,
            {
                name: self.z.is_true(model.eval(var, model_completion=True))
                for name, var in self.variables.items()
            },
            "",
        )


class IDP:
    def __init__(self, layout):
        self.layout = layout
        self.constraints = []
        self.declarations = []
        self.ops = {
            "true": lambda: "true",
            "false": lambda: "false",
            "and": lambda *xs: "(" + " & ".join(xs) + ")" if xs else "true",
            "or": lambda *xs: "(" + " | ".join(xs) + ")" if xs else "false",
            "not": lambda x: f"~({x})",
            "implies": lambda a, b: f"({a} => {b})",
            "iff": lambda a, b: f"({a} <=> {b})",
        }
        self.ops["forall"] = self.ops["and"]
        self.ops["exists"] = self.ops["or"]
        self.ops["exists_one"] = lambda *xs: self.ops["or"](
            *[
                self.ops["and"](x, *(self.ops["not"](y) for j, y in enumerate(xs) if j != i))
                for i, x in enumerate(xs)
            ]
        )
        self.encode_world()

    def native(self, name, args, time=None):
        pred = self.layout.predicates[name]
        values = [self.layout.objects.get(x, x) for x in args]
        if pred["temporal"] != "static":
            values.append(f"t{time}" if isinstance(time, int) else time)
        return f"{self.layout.symbols[name]}({', '.join(values)})"

    def atom(self, name, args, step=None):
        return self.layout.alias[self.layout.slot(name, args, step)] + "()"

    def encode_world(self):
        layout, c = self.layout, self.layout.c
        add = self.constraints.append
        for typ, objects in layout.domains.items():
            self.declarations.append(
                f"type {layout.types[typ]} := {{{', '.join(layout.objects[x] for x in objects)}}}"
            )
        if layout.inp["world"]["scene"]:
            self.declarations.append(
                f"type Time := {{{', '.join(f't{i}' for i in range(layout.n + 1))}}}"
            )
        for name, pred in layout.predicates.items():
            types = [layout.types[p["type"]] for p in pred["parameters"]]
            if pred["temporal"] != "static":
                types.append("Time")
            self.declarations.append(f"{layout.symbols[name]}: {' * '.join(types)} -> Bool")
        for slot, alias in layout.alias.items():
            self.declarations.append(f"{alias}: () -> Bool")
            name, args, time = slot
            add(f"{alias}() <=> {self.native(name, args, time)}.")
        for choice in layout.choices:
            self.declarations.append(f"{choice}: () -> Bool")
        if c["family"] == "heir":
            add(
                f"? x in {layout.types[c['type']]}: ({self.native(c['relation'], ['x', c['owner']])} & x ~= {layout.objects[c['owner']]})."
            )
        elif c["family"] == "key":

            def key(t):
                return self.native(c["key"], [c["person"], c["door"]], t)

            def door(t):
                return self.native(c["open"], [c["door"]], t)

            add(f"{key(0)}. ~{door(0)}.")
            for t, choice in enumerate(layout.choices):
                effect = key(t + 1) if c["preserve"] else f"~{key(t + 1)}"
                add(f"{choice}() => ({key(t)} & ~{door(t)} & {door(t + 1)} & {effect}).")
                if c["wait_action"]:
                    add(
                        f"~{choice}() => (({key(t + 1)} <=> {key(t)}) & ({door(t + 1)} <=> {door(t)}))."
                    )
                else:
                    add(f"{choice}().")
        elif c["family"] == "branch":

            def at(room, t):
                return self.native(c["where"], [c["person"], c.get(room, room)], t)

            def has(token, t):
                return self.native(c["holds"], [c["person"], c.get(token, token)], t)

            add(f"{at('outside', 0)}. ~{has('gold', 0)}. ~{has('silver', 0)}.")
            add(f"! t in Time: #{{r in {layout.types[c['room_type']]}: {at('r', 't')}}} = 1.")
            if c["single_token"]:
                add(
                    f"! t in Time: ~{at('outside', 't')} => (#{{s in {layout.types[c['token_type']]}: {has('s', 't')}}} = 1)."
                )
            add(f"! t in Time: ~{at('outside', 't')} => {has('gold', 't')}.")
            for t in range(layout.n):
                add(f"{at('outside', t)}.")
                add(
                    f"({at('red', t + 1)} & {has('gold', t + 1)}) | ({at('blue', t + 1)} & {has('silver', t + 1)})."
                )
        elif c["family"] == "ancestor":
            pairs = ", ".join(f"({layout.objects[x]}, {layout.objects[y]})" for x, y in c["edges"])
            add(f"{layout.symbols[c['parent']]} := {{{pairs}}}.")
            parent, ancestor, typ = (
                layout.symbols[c["parent"]],
                layout.symbols[c["ancestor"]],
                layout.types[c["type"]],
            )
            add(
                f"{{ ! x, y in {typ}: {ancestor}(x, y) <- {parent}(x, y).\n"
                f"! x, y in {typ}: {ancestor}(x, y) <- (? z in {typ}: {parent}(x, z) & {ancestor}(z, y)). }}"
            )
        else:
            raise ValueError("Uncalibrated family")

    def expression(self, text, step):
        return question_expr(text, self.layout, self.atom, self.ops, step)

    def add_constraint(self, expr):
        self.constraints.append(expr + ".")

    def force_action(self, t, call):
        c = self.layout.c
        if c["family"] == "key":
            if call == {"action": c["open_action"], "args": [c["person"], c["door"]]}:
                self.add_constraint(self.layout.choices[t] + "()")
            elif c["wait_action"] and call == {"action": c["wait_action"], "args": []}:
                self.add_constraint("~" + self.layout.choices[t] + "()")
            else:
                self.add_constraint("false")
        elif c["family"] == "branch" and call == {"action": c["action"], "args": []}:
            pass
        else:
            self.add_constraint("false")

    def solve(self, folder):
        from idp_engine import IDP as Engine
        from idp_engine import Theory

        source = (
            "vocabulary V {\n"
            + "\n".join(self.declarations)
            + "\n}\ntheory T:V {\n"
            + "\n".join(self.constraints)
            + "\n}\n"
        )
        (folder / "problem.idp").write_text(source)
        theory = Theory(*Engine.from_str(source).get_blocks("T"))
        (folder / "lowered.smt2").write_text(theory.to_smt_lib())
        status = str(theory.solver.check())
        if status != "sat":
            return status, None, theory.solver.reason_unknown() if status == "unknown" else ""
        generator = theory.expand(max=1, timeout_seconds=0, complete=True)
        try:
            model = next(generator)
            if isinstance(model, str):
                raise ValueError(f"sat but IDP did not produce a model: {model}")
            (folder / "raw-model.txt").write_text(str(model))
            result = {}
            for name in [*self.layout.alias.values(), *self.layout.choices]:
                value = str(model[name + "()"].value)
                if value not in {"true", "false"}:
                    raise ValueError(f"IDP incomplete Boolean assignment: {name}={value}")
                result[name] = value == "true"
            return status, result, ""
        finally:
            generator.close()
