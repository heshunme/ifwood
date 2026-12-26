"""Independent reading of raw module ownership and visibility for source verification."""

import copy
from dataclasses import replace

from .semantics import parse
from .syntax import render


def project(inp):
    if not inp["world"]["modules"]:
        return inp
    if inp["world"]["entries"] or inp["world"]["scene"]:
        raise ValueError("Source module reference supports static modules only")
    modules = inp["world"]["modules"]
    names = [m["name"] for m in modules]
    if len(names) != len(set(names)):
        raise ValueError("Duplicate module identity")
    definitions = {}
    for m in modules:
        for e in m["entries"]:
            if e["kind"] in {"type", "object", "relation"}:
                key = m["name"] + "::" + e["name"]
                if key in definitions:
                    raise ValueError("Duplicate qualified declaration")
                definitions[key] = e
    public = {m["name"] + "::" + n for m in modules for n in m["exports"]}
    if not public <= definitions.keys():
        raise ValueError("Export of missing declaration")
    allowed = {None: public}
    for m in modules:
        visible = {n for n in definitions if n.split("::")[0] == m["name"]}
        for imp in m["imports"]:
            target = [
                other
                for other in modules
                if other["name"] == imp["module"] and other["version"] == imp["version"]
            ]
            if len(target) != 1:
                raise ValueError("Source dependency version is unavailable")
            visible.update(imp["module"] + "::" + n for n in target[0]["exports"])
        allowed[m["name"]] = visible

    pending = {m["name"]: {imp["module"] for imp in m["imports"]} for m in modules}
    while pending:
        ready = {name for name, deps in pending.items() if not deps & pending.keys()}
        if not ready:
            raise ValueError("Source module dependency cycle")
        pending = {name: deps for name, deps in pending.items() if name not in ready}

    def resolve(name, owner):
        qualified = name if "::" in name else f"{owner}::{name}"
        if qualified not in allowed[owner]:
            raise ValueError("Source name is not visible: " + qualified)
        return qualified

    def expr(text, owner):
        def visit(node, variables=()):
            if node.op in {"forall", "exists", "exists_one"}:
                return replace(
                    node,
                    type_name=resolve(node.type_name, owner),
                    args=(visit(node.args[0], (*variables, node.name)),),
                )
            args = tuple(visit(a, variables) for a in node.args)
            if node.op == "call" or (node.op == "name" and node.name not in variables):
                return replace(node, args=args, name=resolve(node.name, owner))
            return replace(node, args=args)

        return render(visit(parse(text)))

    out = copy.deepcopy(inp)
    out["world"]["modules"] = []
    for m in modules:
        for e in m["entries"]:
            item = copy.deepcopy(e)
            item["name"] = m["name"] + "::" + e["name"]
            for field in ("type", "symbol"):
                if field in item:
                    item[field] = resolve(item[field], m["name"])
            for p in item.get("parameters", []):
                p["type"] = resolve(p["type"], m["name"])
            if "rows" in item:
                item["rows"] = [[resolve(x, m["name"]) for x in row] for row in item["rows"]]
            if "expr" in item:
                item["expr"] = expr(item["expr"], m["name"])
            out["world"]["entries"].append(item)
    for q in out["questions"]:
        if q["expr"] is not None:
            q["expr"] = expr(q["expr"], None)
        for given in q["given"]:
            given["expr"] = expr(given["expr"], None)
    return out


def metadata(inp):
    offset = 0
    result = []
    for i, m in enumerate(inp["world"]["modules"]):
        result.append(
            dict(
                name=m["name"],
                version=m["version"],
                imports=m["imports"],
                exports=m["exports"],
                entries=[
                    dict(
                        source=f"world.modules[{i}].entries[{j}]",
                        flattened=f"world.entries[{offset + j}]",
                        identity=m["name"] + "::" + e["name"],
                    )
                    for j, e in enumerate(m["entries"])
                ],
            )
        )
        offset += len(m["entries"])
    return result
