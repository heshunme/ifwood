"""Isolated application solver worker; all inputs are data, never Python/IDP source."""

from __future__ import annotations

import importlib.metadata
import math
import sys
from pathlib import Path

from pcw.formal.common import answer, domain_options, lengths, read, write
from pcw.formal.contract import load
from pcw.formal.encoding import IDP, SMT, Layout, compile_question, compile_world
from pcw.formal.reference.semantics import quotation_registry, verify, witness


def quotas(memory_mib):
    relative = Path("/proc/self/cgroup").read_text().strip().split("::", 1)[1]
    root = Path("/sys/fs/cgroup") / relative.lstrip("/")
    measured = {
        n: (root / n).read_text().strip()
        for n in ["memory.max", "memory.swap.max", "cpu.max", "pids.max"]
    }
    cpu = measured["cpu.max"].split()
    if (
        measured["memory.max"] != str(memory_mib * 1024 * 1024)
        or measured["memory.swap.max"] != "0"
        or cpu[0] != cpu[1]
        or measured["pids.max"] != "32"
    ):
        raise RuntimeError("实际进程配额与请求不同。")
    return measured


def decode(inp, q, layout, assignment):
    values = {
        (r.name, t): set()
        for r in layout.world.relations.values()
        for t in ([None] if r.temporal == "static" else range(layout.steps + 1))
    }
    for (name, args, step), alias in layout.aliases.items():
        if assignment[alias]:
            values[name, step].add(args)
    actions = []
    for step in range(layout.steps):
        selected = [
            layout.calls[i] for i in range(len(layout.calls)) if assignment[layout.choices[step, i]]
        ]
        if len(selected) != 1:
            raise ValueError("一步没有恰好一个行动。")
        actions.append(selected[0])
    data = witness(inp, q, layout.domains, values, actions)
    data["named_objects"] = {name: name for name in layout.world.objects}
    return data


def solve(inp, limits, output, *, backend_class=IDP):
    world = load(inp)
    registry = quotation_registry(inp)
    if world.quotations != registry:
        raise ValueError("引用编译登记与原输入不一致。")
    write(output / "quotations.json", registry)
    q = world.question(0)
    maximum_steps = (
        len(q["trace"]) if q["trace"] is not None else q["at_step"] or q["within_steps"] or 0
    )
    if maximum_steps + 1 > limits["max_positions"]:
        raise TimeoutError("时间位置展开超过 max_positions。")
    if any(
        e.kind
        not in {
            "type", "object", "relation", "table", "fact", "constraint", "action", "definition",
            "quotation",
        }
        for e in world.entries
    ):
        raise ValueError("应用求解入口仅支持布尔基础关系、定义、引用与行动。")
    records, evidence = [], {}
    # Avoid allocating enormous domain-option tables before checking the position budget.
    for typ, bound in inp["bounds"]["objects"].items():
        complete = [
            e for e in world.entries if e.kind == "table" and e.symbol == typ and e.complete
        ]
        size = len(complete[0].rows) if complete else bound
        if size > limits["max_positions"]:
            raise TimeoutError("对象展开超过 max_positions。")

    def search(phase):
        for domains in domain_options(inp):
            for steps in lengths(q):
                if len(records) >= limits["max_subchecks"]:
                    raise TimeoutError("达到 max_subchecks 子检查预算。")
                calls = sum(
                    math.prod(len(domains[p.type]) for p in a.parameters)
                    for a in world.actions.values()
                    if world.scene and a.name in world.scene.actions
                )
                positions = sum(len(d) for d in domains.values()) + steps * calls + steps + 1
                positions += sum(
                    math.prod(len(domains[p.type]) for p in r.parameters)
                    * (1 if r.temporal == "static" else steps + 1)
                    for r in world.relations.values()
                )
                if positions > limits["max_positions"]:
                    raise TimeoutError("状态／行动展开超过 max_positions。")
                folder = output / f"{phase}-{len(records)}"
                folder.mkdir()
                layout = Layout(world, domains, steps)
                mapping = layout.source_map()
                if mapping.get("quotations") != registry:
                    raise ValueError("引用来源映射与原输入不一致。")
                write(folder / "source-map.json", mapping)
                backend = backend_class(layout)
                compile_world(backend)
                compile_question(backend, 0, phase)
                status, assignment, reason = backend.solve(folder)
                records.append(
                    dict(
                        phase=phase,
                        domains=domains,
                        steps=steps,
                        status=status,
                        directory=folder.name,
                    )
                )
                write(output / "subchecks.json", records)
                if status == "unknown":
                    raise TimeoutError("求解器返回 unknown：" + reason)
                if status == "sat":
                    return decode(inp, q, layout, assignment)
                if status != "unsat":
                    raise ValueError("无法识别的求解状态。")
        return None

    base = search("context")
    proposition = q["mode"] not in {"consistent", "trace_valid"}
    phase = "counterexample" if q["mode"] == "necessary" else "target"
    match = search(phase) if base is not None and proposition else None
    if base is not None:
        if not proposition:
            evidence["witness"] = base
        elif match is not None:
            evidence["counterexample" if q["mode"] == "necessary" else "witness"] = match
        else:
            evidence["base_witness"] = base
    for role, data in evidence.items():
        verify(inp, q, data, role)
        write(output / (role + ".json"), data)
    exclusion = base is None or proposition and match is None
    if exclusion:
        write(
            output / "exclusion.json",
            dict(
                phase="context" if base is None else phase,
                subchecks=[
                    r for r in records if r["phase"] == ("context" if base is None else phase)
                ],
                assurance="replayable",
                proof_certificate=False,
            ),
        )
    return dict(
        status="complete",
        outcome=answer(q["mode"], base is not None, match is not None, world.scene is not None),
        **evidence,
        exclusion=bool(exclusion),
        witnesses_verified=list(evidence),
        subchecks=records,
        quotation_bindings_checked=registry,
    )


def main():
    request, output = Path(sys.argv[1]), Path(sys.argv[2])
    payload = read(request)
    try:
        measured = quotas(payload["limits"]["memory_mib"])
        versions = {p: importlib.metadata.version(p) for p in ["idp-engine", "z3-solver"]}
        if versions != {"idp-engine": "0.12.1", "z3-solver": "4.11.2.0"}:
            raise RuntimeError("后端版本与固定的适配版本不同。")
        if "verify_witness" in payload:
            inp = payload["input"]
            load(inp).question(0)
            verify(inp, inp["questions"][0], payload["verify_witness"], "witness")
            result = dict(status="complete", verified=True)
        else:
            route = payload["route"]
            if route not in {"idp", "smt"}:
                raise ValueError("Unknown comparison route")
            result = solve(
                payload["input"],
                payload["limits"],
                output,
                backend_class=IDP if route == "idp" else SMT,
            )
        result.update(quotas=measured, versions=versions)
    except (TimeoutError, MemoryError) as exc:
        result = dict(status="incomplete", reason=str(exc) or "内存预算耗尽。")
    except Exception as exc:
        result = dict(status="error", reason=f"{type(exc).__name__}: {exc}")
    write(output / "result.json", result)


if __name__ == "__main__":
    main()
