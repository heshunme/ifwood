"""Resolve complete, version-pinned static modules; imports activate all constraints."""

from __future__ import annotations

import copy
from dataclasses import replace

from pydantic import ValidationError

from pcw.models import identifier

from .contract import Rejected
from .input import Record
from .reference.semantics import parse
from .reference.syntax import render


class Import(Record):
    module: str
    version: str


class Module(Record):
    name: str
    version: str
    imports: list[Import]
    exports: list[str]
    entries: list[dict]


def flatten(inp):
    try:
        modules = [Module.model_validate(m) for m in inp["world"]["modules"]]
        for m in modules:
            identifier(m.name)
            if not m.version.strip():
                raise ValueError("Module version is empty")
    except (ValidationError, ValueError) as exc:
        raise Rejected("invalid_module", "world.modules", str(exc)) from exc
    if inp["world"]["entries"] or inp["world"]["scene"]:
        raise Rejected(
            "module_profile",
            "world",
            "This module trial uses static module entries only",
            "unsupported",
        )
    indexed = {m.name: m for m in modules}
    if len(indexed) != len(modules):
        raise Rejected("duplicate_module", "world.modules", "One snapshot per module identity")
    symbols, imports = {}, {}
    for i, m in enumerate(modules):
        symbols[m.name] = {}
        for entry in m.entries:
            if entry.get("kind") not in {
                "type",
                "object",
                "relation",
                "table",
                "fact",
                "constraint",
            }:
                raise Rejected(
                    "module_profile",
                    f"world.modules[{i}]",
                    "Unsupported module entry kind",
                    "unsupported",
                )
            if entry.get("kind") in {"type", "object", "relation"}:
                try:
                    identifier(entry["name"])
                except (KeyError, ValueError) as exc:
                    raise Rejected("invalid_name", f"world.modules[{i}]", str(exc)) from exc
                symbols[m.name][entry["name"]] = entry["kind"]
        if len(m.exports) != len(set(m.exports)) or not set(m.exports) <= symbols[m.name].keys():
            raise Rejected(
                "invalid_export", f"world.modules[{i}].exports", "Export declared symbols once"
            )
        imports[m.name] = set()
        for imp in m.imports:
            target = indexed.get(imp.module)
            if target is None or target.version != imp.version:
                raise Rejected(
                    "invalid_dependency",
                    f"world.modules[{i}].imports",
                    "Missing dependency or version mismatch",
                )
            if imp.module in imports[m.name]:
                raise Rejected(
                    "duplicate_import", f"world.modules[{i}].imports", "Duplicate dependency"
                )
            imports[m.name].add(imp.module)
    visiting, done = set(), set()

    def visit(name):
        if name in visiting:
            raise Rejected(
                "cyclic_import",
                "world.modules",
                "Cyclic imports are outside this profile",
                "unsupported",
            )
        if name not in done:
            visiting.add(name)
            for dep in imports[name]:
                visit(dep)
            visiting.remove(name)
            done.add(name)

    for m in modules:
        visit(m.name)

    def resolve(name, scope, path):
        if "::" in name:
            parts = name.split("::")
            if len(parts) != 2:
                raise Rejected("invalid_reference", path, "Use one module qualifier")
            target, symbol = parts
        else:
            target, symbol = scope, name
        if target not in symbols or symbol not in symbols[target]:
            raise Rejected("invalid_reference", path, f"Unresolved symbol {name}")
        if target != scope:
            if (scope is not None and target not in imports[scope]) or symbol not in indexed[
                target
            ].exports:
                raise Rejected(
                    "inaccessible_symbol", path, f"Explicit import/export required for {name}"
                )
        return f"{target}::{symbol}"

    def expression(text, scope, path):
        def walk(node, bound):
            if node.op in {"forall", "exists", "exists_one"}:
                if "::" in node.name:
                    raise Rejected("invalid_parameter", path, "Qualified binder")
                return replace(
                    node,
                    type_name=resolve(node.type_name, scope, path),
                    args=(walk(node.args[0], bound | {node.name}),),
                )
            if node.op == "name":
                return (
                    node
                    if node.name in bound
                    else replace(node, name=resolve(node.name, scope, path))
                )
            if node.op == "call":
                return replace(
                    node,
                    name=resolve(node.name, scope, path),
                    args=tuple(walk(a, bound) for a in node.args),
                )
            return replace(node, args=tuple(walk(a, bound) for a in node.args))

        return render(walk(parse(text), set()))

    out = copy.deepcopy(inp)
    out["world"]["modules"] = []
    sources = []
    for i, m in enumerate(modules):
        metadata = dict(
            name=m.name,
            version=m.version,
            imports=[x.model_dump() for x in m.imports],
            exports=m.exports,
            entries=[],
        )
        for j, original in enumerate(m.entries):
            entry = copy.deepcopy(original)
            path = f"world.modules[{i}].entries[{j}]"
            entry["name"] = f"{m.name}::{entry['name']}"
            for field in ("type", "symbol"):
                if field in entry:
                    entry[field] = resolve(entry[field], m.name, path)
            for parameter in entry.get("parameters", []):
                parameter["type"] = resolve(parameter["type"], m.name, path)
            if "rows" in entry:
                entry["rows"] = [[resolve(x, m.name, path) for x in row] for row in entry["rows"]]
            if "expr" in entry:
                entry["expr"] = expression(entry["expr"], m.name, path)
            if entry.get("temporal", "static") != "static" or entry.get("at", "static") not in {
                None,
                "static",
            }:
                raise Rejected("module_profile", path, "This module trial is static", "unsupported")
            metadata["entries"].append(
                dict(
                    source=path,
                    flattened=f"world.entries[{len(out['world']['entries'])}]",
                    identity=entry["name"],
                )
            )
            out["world"]["entries"].append(entry)
        sources.append(metadata)
    for i, q in enumerate(out["questions"]):
        if q["expr"] is not None:
            q["expr"] = expression(q["expr"], None, f"questions[{i}].expr")
        for obs in q["given"]:
            obs["expr"] = expression(obs["expr"], None, f"questions[{i}].given")
    return out, sources
