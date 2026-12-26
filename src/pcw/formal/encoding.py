"""Deterministically lower a checked Boolean world, without catalog or answer access."""

from __future__ import annotations

import itertools
from dataclasses import asdict

from .common import slots, write
from .contract import Action, Checked, Formula, Function, Table
from .definitions import idp_definitions, smt_definitions


class Layout:
    def __init__(self, world: Checked, domains: dict, steps: int):
        self.world, self.domains, self.steps = world, domains, steps
        self.slots = slots(world.input, domains, steps)
        self.aliases = {slot: f"v{i}" for i, slot in enumerate(self.slots)}
        self.integer_aliases = {
            a
            for (name, _, _), a in self.aliases.items()
            if isinstance(world.relations[name], Function)
        }
        self.types = {name: f"D{i}" for i, name in enumerate(domains)}
        self.objects = {
            name: f"o{i}" for i, name in enumerate(itertools.chain.from_iterable(domains.values()))
        }
        self.relations = {name: f"r{i}" for i, name in enumerate(world.relations)}
        self.calls = []
        if world.scene:
            for name in world.scene.actions:
                action = world.actions[name]
                for args in itertools.product(*(domains[p.type] for p in action.parameters)):
                    self.calls.append(dict(action=name, args=list(args)))
        self.choices = {(t, i): f"a{t}_{i}" for t in range(steps) for i in range(len(self.calls))}

    def slot(self, name, args, step):
        return name, tuple(args), None if self.world.relations[name].temporal == "static" else step

    def source_map(self):
        return dict(
            domains=self.domains,
            locations=[
                dict(alias=alias, symbol=n, args=list(args), step=t)
                for (n, args, t), alias in self.aliases.items()
            ],
            actions=[
                dict(alias=alias, step=t, call=self.calls[i])
                for (t, i), alias in self.choices.items()
            ],
            expressions={path: asdict(node) for path, node in self.world.expressions.items()},
            definition_groups=self.world.definition_groups,
            quotations=self.world.quotations,
            modules=self.world.module_sources,
            integer_units={
                r.name: r.unit for r in self.world.relations.values() if isinstance(r, Function)
            },
        )


class SMT:
    def __init__(self, layout: Layout):
        import z3

        self.z, self.layout = z3, layout
        self.variables = {
            s: z3.Int(s) if s in layout.integer_aliases else z3.Bool(s)
            for s in [*layout.aliases.values(), *layout.choices.values()]
        }
        self.solver = z3.Solver()
        self.assertions = []
        self.definition_values = {}

    def operation(self, op, *args):
        z = self.z
        return {
            "true": lambda: z.BoolVal(True),
            "false": lambda: z.BoolVal(False),
            "and": z.And,
            "or": z.Or,
            "not": z.Not,
            "implies": z.Implies,
            "iff": lambda a, b: a == b,
            "eq": lambda a, b: a == b,
            "neq": lambda a, b: a != b,
            "lt": lambda a, b: a < b,
            "le": lambda a, b: a <= b,
            "gt": lambda a, b: a > b,
            "ge": lambda a, b: a >= b,
            "sub": lambda a, b: a - b,
            "exists_one": lambda *xs: (
                z.Sum([z.If(x, 1, 0) for x in xs]) == 1 if xs else z.BoolVal(False)
            ),
        }[op](*args)

    def atom(self, name, args, step):
        slot = self.layout.slot(name, args, step)
        if slot in self.definition_values:
            return self.definition_values[slot]
        return self.variables[self.layout.aliases[slot]]

    def definitions(self):
        smt_definitions(self)

    def choice(self, step, index):
        return self.variables[self.layout.choices[step, index]]

    def expression(self, node, env=None, step=None, after=None):
        env = {} if env is None else env
        if node.op in {"object", "var"}:
            return node.name if node.op == "object" else env[node.name]
        if node.op == "integer":
            return self.z.IntVal(int(node.name))
        if node.op in {"eq", "neq"} and node.args[0].type_name != "#integer":
            same = self.expression(node.args[0], env) == self.expression(node.args[1], env)
            return self.operation("true" if same == (node.op == "eq") else "false")
        if node.op == "call":
            return self.atom(node.name, [self.expression(a, env) for a in node.args], step)
        if node.op == "after":
            return self.expression(node.args[0], env, after)
        if node.op in {"forall", "exists", "exists_one"}:
            args = [
                self.expression(node.args[0], {**env, node.name: obj}, step, after)
                for obj in self.layout.domains[node.type_name]
            ]
            return self.operation({"forall": "and", "exists": "or"}.get(node.op, node.op), *args)
        return self.operation(node.op, *(self.expression(a, env, step, after) for a in node.args))

    def add(self, expr, source):
        self.solver.add(expr)
        self.assertions.append(dict(source=source, formula=expr.sexpr()))

    def solve(self, output):
        write(output / "assertions.json", self.assertions)
        (output / "problem.smt2").write_text(self.solver.to_smt2())
        status = str(self.solver.check())
        if status != "sat":
            return status, None, self.solver.reason_unknown() if status == "unknown" else ""
        model = self.solver.model()
        (output / "raw-model.txt").write_text(str(model))
        return (
            status,
            {
                name: model.eval(var, model_completion=True).as_long()
                if name in self.layout.integer_aliases
                else self.z.is_true(model.eval(var, model_completion=True))
                for name, var in self.variables.items()
            },
            "",
        )


class IDP:
    def __init__(self, layout: Layout):
        self.layout = layout
        self.assertions = []
        self.declarations = []
        self.formulas = []
        self.binder = 0
        for typ, domain in layout.domains.items():
            # FO quantifiers over empty source types are eliminated below. Omitting
            # their vocabulary prevents the backend from inventing a nonempty domain.
            if domain:
                self.declarations.append(
                    f"type {layout.types[typ]} := {{{', '.join(layout.objects[x] for x in domain)}}}"
                )
        if layout.world.scene:
            self.declarations.append(
                f"type Time := {{{', '.join(f't{i}' for i in range(layout.steps + 1))}}}"
            )
        for name, rel in layout.world.relations.items():
            if any(not layout.domains[p.type] for p in rel.parameters):
                continue
            types = [layout.types[p.type] for p in rel.parameters]
            if rel.temporal != "static":
                types.append("Time")
            self.declarations.append(
                f"{layout.relations[name]}: {'total ' if isinstance(rel, Function) else ''}{' * '.join(types) or '()'} -> {'Int' if isinstance(rel, Function) else 'Bool'}"
            )
        for slot, alias in layout.aliases.items():
            integer = alias in layout.integer_aliases
            self.declarations.append(
                f"{alias}: {'total ' if integer else ''}() -> {'Int' if integer else 'Bool'}"
            )
            n, args, step = slot
            self.formulas.append(
                f"{alias}() {'=' if integer else '<=>'} {self.atom(n, args, step)}."
            )
        for alias in layout.choices.values():
            self.declarations.append(f"{alias}: () -> Bool")

    def operation(self, op, *args):
        if op in {"true", "false"}:
            return op
        if op in {"and", "or"}:
            return (
                "(" + (" & " if op == "and" else " | ").join(args) + ")"
                if args
                else ("true" if op == "and" else "false")
            )
        if op == "not":
            return f"~({args[0]})"
        if op == "exists_one":
            return (
                "(" + " + ".join(f"(if {a} then 1 else 0)" for a in args) + " = 1)"
                if args
                else "false"
            )
        operators = {
            "iff": "<=>",
            "implies": "=>",
            "eq": "=",
            "neq": "~=",
            "lt": "<",
            "le": "=<",
            "gt": ">",
            "ge": ">=",
            "sub": "-",
        }
        return f"({args[0]} {operators[op]} {args[1]})"

    def atom(self, name, args, step, translated=False):
        mapped = list(args) if translated else [self.layout.objects[a] for a in args]
        if self.layout.world.relations[name].temporal != "static":
            mapped.append(f"t{step}")
        return f"{self.layout.relations[name]}({', '.join(mapped)})"

    def choice(self, step, index):
        return self.layout.choices[step, index] + "()"

    def definitions(self):
        idp_definitions(self)

    def expression(self, node, env=None, step=None, after=None):
        env = {} if env is None else env
        if node.op in {"object", "var"}:
            return self.layout.objects[node.name] if node.op == "object" else env[node.name]
        if node.op == "integer":
            return node.name
        if node.op in {"eq", "neq"}:
            left, right = [self.expression(a, env, step, after) for a in node.args]
            return f"({left} {'=' if node.op == 'eq' else '~='} {right})"
        if node.op == "call":
            return self.atom(
                node.name, [self.expression(a, env) for a in node.args], step, translated=True
            )
        if node.op == "after":
            return self.expression(node.args[0], env, after)
        if node.op in {"forall", "exists", "exists_one"}:
            if not self.layout.domains[node.type_name]:
                return "true" if node.op == "forall" else "false"
            var = f"q{self.binder}"
            self.binder += 1
            body = self.expression(node.args[0], {**env, node.name: var}, step, after)
            typ = self.layout.types[node.type_name]
            if node.op == "exists_one":
                return f"(#{{{var} in {typ}: {body}}} = 1)"
            return f"({'!' if node.op == 'forall' else '?'} {var} in {typ}: {body})"
        return self.operation(node.op, *(self.expression(a, env, step, after) for a in node.args))

    def add(self, expr, source):
        self.formulas.append(expr + ".")
        self.assertions.append(dict(source=source, formula=expr))

    def solve(self, output):
        from idp_engine import IDP as Engine
        from idp_engine import Theory

        write(output / "assertions.json", self.assertions)
        source = (
            "vocabulary V {\n"
            + "\n".join(self.declarations)
            + "\n}\ntheory T:V {\n"
            + "\n".join(self.formulas)
            + "\n}\n"
        )
        (output / "problem.idp").write_text(source)
        theory = Theory(*Engine.from_str(source).get_blocks("T"))
        (output / "lowered.smt2").write_text(theory.to_smt_lib())
        status = str(theory.solver.check())
        if status != "sat":
            return status, None, theory.solver.reason_unknown() if status == "unknown" else ""
        generator = theory.expand(max=1, timeout_seconds=0, complete=True)
        try:
            model = next(generator)
            if isinstance(model, str):
                raise ValueError(f"sat without complete IDP model: {model}")
            (output / "raw-model.txt").write_text(str(model))
            values = {}
            for name in [*self.layout.aliases.values(), *self.layout.choices.values()]:
                value = str(model[name + "()"].value)
                if name in self.layout.integer_aliases:
                    values[name] = int(value)
                    continue
                if value not in {"true", "false"}:
                    raise ValueError(f"Incomplete assignment {name}={value}")
                values[name] = value == "true"
            return status, values, ""
        finally:
            generator.close()


def compile_world(backend: IDP | SMT) -> None:
    layout = backend.layout
    world, domains, n = layout.world, layout.domains, layout.steps
    op, add = backend.operation, backend.add
    if world.definition_groups:
        backend.definitions()
    # Quotation bindings live in the source map. Their objects already have
    # ordinary identity; their quoted formulas deliberately add no assertions.
    for index, entry in enumerate(world.entries):
        path = f"world.entries[{index}]"
        source = dict(path=path, name=entry.name)
        if isinstance(entry, Formula):
            times = {
                None: [None],
                "static": [None],
                "initial": [0],
                "all_states": range(n + 1),
                "each_transition": range(n),
            }[entry.at]
            for t in times:
                add(
                    backend.expression(
                        world.expressions[path + ".expr"],
                        step=t,
                        after=t + 1 if entry.at == "each_transition" else None,
                    ),
                    dict(**source, at=entry.at, step=t),
                )
        elif isinstance(entry, Table):
            rows = {tuple(row) for row in entry.rows}
            if entry.symbol in world.types:
                extent = {(x,) for x in domains[entry.symbol]}
                value = rows <= extent and (not entry.complete or rows == extent)
                add(op("true" if value else "false"), source)
            else:
                relation = world.relations[entry.symbol]
                for args in itertools.product(*(domains[p.type] for p in relation.parameters)):
                    if entry.complete or args in rows:
                        atom = backend.atom(
                            entry.symbol, args, 0 if entry.at == "initial" else None
                        )
                        add(
                            atom if args in rows else op("not", atom),
                            dict(**source, args=list(args), at=entry.at),
                        )
    for t in range(n):
        add(
            op("exists_one", *(backend.choice(t, i) for i in range(len(layout.calls)))),
            dict(path="world.scene", rule="one-ground-action", step=t),
        )
        modifiers = {}
        for i, call in enumerate(layout.calls):
            action = world.actions[call["action"]]
            index = next(
                j
                for j, e in enumerate(world.entries)
                if isinstance(e, Action) and e.name == action.name
            )
            path = f"world.entries[{index}]"
            values = dict(zip([p.name for p in action.parameters], call["args"], strict=True))
            # IDP terms use private backend constants; source identities never double as binders.
            env = (
                {k: layout.objects[v] for k, v in values.items()}
                if isinstance(backend, IDP)
                else values
            )
            guard = backend.choice(t, i)
            source = dict(path=path, action=call, step=t)
            add(
                op(
                    "implies",
                    guard,
                    backend.expression(world.expressions[path + ".requires"], env, t),
                ),
                dict(**source, rule="precondition"),
            )
            effects = [
                backend.expression(world.expressions[f"{path}.outcomes[{j}]"], env, t, t + 1)
                for j in range(len(action.outcomes))
            ]
            add(
                op("implies", guard, op("or", *effects)), dict(**source, rule="outcome-disjunction")
            )
            allowed = set()
            for j in range(len(action.modifies)):
                node = world.expressions[f"{path}.modifies[{j}]"]
                allowed.add(
                    (
                        node.name,
                        tuple(a.name if a.op == "object" else values[a.name] for a in node.args),
                    )
                )
            for location in allowed:
                modifiers.setdefault(location, []).append((i, source))
        # Exactly one ground action is selected above. A base location must
        # persist unless that selected action explicitly permits changing it.
        # Factor by location instead of repeating a frame for every other
        # action. Permission still does not require an actual change.
        for name, args, time in layout.slots:
            if world.relations[name].temporal != "base" or time != t:
                continue
            permitted = modifiers.get((name, args), [])
            add(
                op(
                    "implies",
                    op("not", op("or", *(backend.choice(t, i) for i, _ in permitted))),
                    op(
                        "eq" if isinstance(world.relations[name], Function) else "iff",
                        backend.atom(name, args, t),
                        backend.atom(name, args, t + 1),
                    ),
                ),
                dict(
                    path="world.scene",
                    rule="unmodified-location-persists",
                    step=t,
                    symbol=name,
                    args=list(args),
                    modifying_actions=[dict(index=i, **source) for i, source in permitted],
                ),
            )


def compile_question(backend: IDP | SMT, index: int, phase: str) -> None:
    layout = backend.layout
    world, n = layout.world, layout.steps
    q = world.input["questions"][index]
    root = f"questions[{index}]"
    for i, obs in enumerate(q["given"]):
        path = f"{root}.given[{i}].expr"
        step = {"static": None, "initial": 0, "final": n}[obs["at"]]
        backend.add(
            backend.expression(world.expressions[path], step=step), dict(path=path, step=step)
        )
    for t, call in enumerate(q["trace"] or []):
        backend.add(
            backend.choice(t, layout.calls.index(call)), dict(path=f"{root}.trace[{t}]", step=t)
        )
    if phase != "context":
        expr = backend.expression(
            world.expressions[root + ".expr"], step=n if world.scene else None
        )
        if q["mode"] == "necessary":
            expr = backend.operation("not", expr)
        backend.add(expr, dict(path=root + ".expr", role=phase, step=n if world.scene else None))
