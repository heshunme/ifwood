"""Definition dependency checks and two deliberately different lowering strategies."""

from __future__ import annotations

import itertools

from .contract import Definition, Rejected


def bodies(world, name):
    index = next(i for i, entry in enumerate(world.entries) if entry.name == name)
    entry = world.relations[name]
    root = f"world.entries[{index}]"
    paths = (
        [root + ".expr"]
        if entry.semantics == "equivalence"
        else [f"{root}.rules[{j}]" for j in range(len(entry.rules))]
    )
    return [(path, world.expressions[path]) for path in paths]


def calls(node):
    return ({node.name} if node.op == "call" else set()).union(*(calls(a) for a in node.args))


def check_definitions(world):
    definitions = {n: r for n, r in world.relations.items() if isinstance(r, Definition)}
    dependencies = {
        n: set().union(*(calls(body) for _, body in bodies(world, n))) & definitions.keys()
        for n in definitions
    }
    reachable = {n: {n} | deps for n, deps in dependencies.items()}
    for pivot in definitions:
        for name in definitions:
            if pivot in reachable[name]:
                reachable[name] |= reachable[pivot]
    pending = set(definitions)
    groups = []
    while pending:
        for name in definitions:
            if name not in pending:
                continue
            component = [n for n in definitions if n in reachable[name] and name in reachable[n]]
            if all((dependencies[n] & pending) <= set(component) for n in component):
                groups.append(component)
                pending -= set(component)
                break
        else:
            raise ValueError("Cannot order definition components")

    def monotone(node, component, positive=True):
        if not calls(node) & component:
            return True
        if node.op == "call":
            return positive
        if node.op == "not":
            return monotone(node.args[0], component, not positive)
        if node.op == "implies":
            return monotone(node.args[0], component, not positive) and monotone(
                node.args[1], component, positive
            )
        if node.op in {"iff", "exists_one"}:
            return False
        return all(monotone(a, component, positive) for a in node.args)

    for group in groups:
        recursive = len(group) > 1 or group[0] in dependencies[group[0]]
        for name in group:
            if recursive and definitions[name].semantics == "equivalence":
                raise Rejected(
                    "recursive_equivalence",
                    f"definition.{name}",
                    "Equivalence definitions must be acyclic; select positive induction explicitly",
                    "unsupported",
                )
            for path, body in bodies(world, name):
                if recursive and not monotone(body, set(group)):
                    raise Rejected(
                        "non_positive_recursion",
                        path,
                        "Recursive occurrences must be monotone in their definition component",
                        "unsupported",
                    )
    world.definition_groups = groups


def smt_definitions(backend):
    """Finite Kleene iteration; the bound is ground atoms, never the object count."""
    layout, op = backend.layout, backend.operation
    for group_index, group in enumerate(layout.world.definition_groups):
        entries = [layout.world.relations[n] for n in group]
        temporal = entries[0].temporal
        for step in [None] if temporal == "static" else range(layout.steps + 1):
            locations = [
                (entry, args)
                for entry in entries
                for args in itertools.product(*(layout.domains[p.type] for p in entry.parameters))
            ]
            inductive = entries[0].semantics == "least-positive-fixed-point"
            rounds = len(locations) if inductive else 1
            previous = {
                layout.slot(entry.name, args, step): op("false") for entry, args in locations
            }
            for iteration in range(rounds):
                current = {}
                backend.definition_values = previous if inductive else {}
                for entry, args in locations:
                    env = dict(zip([p.name for p in entry.parameters], args, strict=True))
                    value = op(
                        "or",
                        *(
                            backend.expression(body, env, step)
                            for _, body in bodies(layout.world, entry.name)
                        ),
                    )
                    slot = layout.slot(entry.name, args, step)
                    auxiliary = backend.z.Bool(f"d{group_index}_{step}_{iteration}_{len(current)}")
                    backend.add(
                        op("iff", auxiliary, value),
                        dict(
                            rule="definition-iteration",
                            definition=entry.name,
                            args=list(args),
                            step=step,
                            iteration=iteration + 1,
                            sufficient_rounds=rounds,
                            sources=[p for p, _ in bodies(layout.world, entry.name)],
                        ),
                    )
                    current[slot] = auxiliary
                previous = current
            backend.definition_values = {}
            for entry, args in locations:
                backend.add(
                    op(
                        "iff",
                        backend.atom(entry.name, args, step),
                        previous[layout.slot(entry.name, args, step)],
                    ),
                    dict(
                        rule="definition-result",
                        definition=entry.name,
                        args=list(args),
                        step=step,
                        sufficient_rounds=rounds,
                        semantics=entry.semantics,
                    ),
                )


def idp_definitions(backend):
    """Use native well-founded definition blocks, not the SMT iteration lowering."""
    layout = backend.layout
    for group in layout.world.definition_groups:
        rules = []
        for name in group:
            entry = layout.world.relations[name]
            if any(not layout.domains[p.type] for p in entry.parameters):
                continue
            env = {}
            binders = []
            for parameter in entry.parameters:
                var = f"q{backend.binder}"
                backend.binder += 1
                env[parameter.name] = var
                binders.append(f"{var} in {layout.types[parameter.type]}")
            prefix = ("! " + ", ".join(binders) + ": ") if binders else ""
            for step in [None] if entry.temporal == "static" else range(layout.steps + 1):
                head = backend.atom(name, list(env.values()), step, translated=True)
                body = backend.operation(
                    "or",
                    *(
                        backend.expression(node, env, step)
                        for _, node in bodies(layout.world, name)
                    ),
                )
                source = dict(
                    definition=name,
                    step=step,
                    semantics=entry.semantics,
                    sources=[p for p, _ in bodies(layout.world, name)],
                )
                if entry.semantics == "equivalence":
                    backend.add(
                        prefix + f"({head} <=> {body})",
                        dict(**source, rule="definition-equivalence"),
                    )
                else:
                    rule = prefix + f"{head} <- {body}."
                    rules.append(rule)
                    backend.assertions.append(
                        dict(source=dict(**source, rule="native-definition"), formula=rule)
                    )
        if rules:
            backend.formulas.append("{ (well-founded)\n" + "\n".join(rules) + "\n}")
