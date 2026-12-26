"""One arbitrary input/question: validate, deterministically compile, solve, or verify."""

from __future__ import annotations

import argparse
import copy
import importlib.metadata
import sys
import time
import traceback
from pathlib import Path

STARTED = time.monotonic()
ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "src")]

from backend_calibration.common import (  # noqa: E402
    answer,
    digest,
    domain_options,
    file_hash,
    lengths,
    read,
    write,
)
from backend_calibration.semantics import (  # noqa: E402
    existing_static_reference,
    parse,
    quotation_registry,
    reference,
    verify,
    witness,
)
from backend_calibration.worker import resources  # noqa: E402

from backend_automatic.contract import Function, Rejected, load  # noqa: E402
from backend_automatic.encoding import (  # noqa: E402
    IDP,
    SMT,
    Layout,
    compile_question,
    compile_world,
)
from pcw.models import PCWError  # noqa: E402


def decode(inp, q, layout, assignment):
    values = {
        (r.name, t): {} if isinstance(r, Function) else set()
        for r in layout.world.relations.values()
        for t in ([None] if r.temporal == "static" else range(layout.steps + 1))
    }
    for (name, args, step), alias in layout.aliases.items():
        if isinstance(layout.world.relations[name], Function):
            values[name, step][args] = assignment[alias]
        elif assignment[alias]:
            values[name, step].add(args)
    actions = []
    for t in range(layout.steps):
        selected = [
            layout.calls[i] for i in range(len(layout.calls)) if assignment[layout.choices[t, i]]
        ]
        if len(selected) != 1:
            raise ValueError("Decoded model does not select exactly one action")
        actions.append(selected[0])
    return witness(inp, q, layout.domains, values, actions)


def solve(inp: dict, index: int, route: str, output: Path) -> dict:
    world = load(inp)
    q = world.question(index)
    if inp["world"]["modules"]:
        write(
            output / "module-resolution.json",
            dict(
                input_sha256=digest(inp), flattened_input=world.input, sources=world.module_sources
            ),
        )
    write(
        output / "checked-input.json",
        dict(
            input_sha256=digest(inp),
            profile="integer-module-history-v1",
            question_index=index,
            input=inp,
        ),
    )
    records = []
    backend = IDP if route == "idp" else SMT

    def search(phase):
        count = 0
        for domains in domain_options(world.input):
            for n in lengths(q):
                folder = output / f"{phase}-{count}"
                folder.mkdir()
                count += 1
                layout = Layout(world, domains, n)
                write(folder / "source-map.json", layout.source_map())
                engine = backend(layout)
                compile_world(engine)
                compile_question(engine, index, phase)
                write(folder / "backend-call.json", dict(route=route, phase=phase))
                status, assignment, reason = engine.solve(folder)
                records.append(
                    dict(
                        phase=phase,
                        domains=domains,
                        steps=n,
                        status=status,
                        reason=reason,
                        directory=folder.name,
                    )
                )
                write(output / "subchecks.json", records)
                if status == "unknown":
                    raise TimeoutError(f"backend unknown: {reason}")
                if status == "sat":
                    return decode(inp, q, layout, assignment)
                if status != "unsat":
                    raise ValueError(f"Unrecognized backend result: {status}")
        return None

    base = search("context")
    proposition = q["mode"] not in {"consistent", "trace_valid"}
    phase = "counterexample" if q["mode"] == "necessary" else "target"
    match = search(phase) if base is not None and proposition else None
    outcome = answer(q["mode"], base is not None, match is not None, bool(world.scene))
    evidence = {}
    if base is not None:
        if not proposition:
            evidence["witness"] = base
        elif match is not None:
            evidence["counterexample" if q["mode"] == "necessary" else "witness"] = match
        else:
            evidence["base_witness"] = base
    for role, model in evidence.items():
        write(output / f"{role}.json", model)
    exclusion = base is None or (proposition and match is None)
    if exclusion:
        excluded = "context" if base is None else phase
        subchecks = [r for r in records if r["phase"] == excluded]
        count = sum(1 for _ in domain_options(world.input)) * len(lengths(q))
        if len(subchecks) != count or any(r["status"] != "unsat" for r in subchecks):
            raise ValueError("Exclusion did not finish every domain/length subproblem")
        write(
            output / "exclusion.json",
            dict(
                input_sha256=digest(inp),
                question=q,
                excluded=excluded,
                subchecks=subchecks,
                expected_subproblem_count=count,
                empty_domain_range=(count == 0),
                assurance="replayable",
                proof_certificate=False,
            ),
        )
    import z3

    return dict(
        outcome=outcome,
        witness_roles=list(evidence),
        exclusion=exclusion,
        translation="deterministic",
        solver_called=bool(records),
        backend_version=(importlib.metadata.version("idp-engine") + " / " if route == "idp" else "")
        + "Z3 "
        + z3.get_version_string(),
    )


def diagnostic_basis(inp: dict, code: str) -> list[str]:
    """Independent recognition of the three contracted diagnostic conditions.

    This does not call the compiler validator or look at case IDs/expectations.
    Other diagnostics are retained but do not claim this independent verification.
    """
    entries = inp["world"]["entries"]
    relations = {e["name"]: e for e in entries if e["kind"] in {"relation", "definition"}}
    scene = inp["world"]["scene"]
    if code == "incomplete_action_catalogue":
        return (
            ["world.scene.actions_complete"] if scene and scene["actions_complete"] is False else []
        )
    if code == "missing_time_context":

        def base_calls(node):
            return (node.op == "call" and relations[node.name]["temporal"] != "static") or any(
                base_calls(a) for a in node.args
            )

        return [
            f"world.entries[{i}].expr"
            for i, e in enumerate(entries)
            if e["kind"] in {"fact", "constraint"}
            and e.get("at") in {None, "static"}
            and base_calls(parse(e["expr"]))
        ]
    if code == "nested_quotation":
        objects = {e["name"]: e["type"] for e in entries if e["kind"] == "object"}
        types = {objects[e["name"]] for e in entries if e["kind"] == "quotation"}
        result = []
        for i, e in enumerate(entries):
            if e["kind"] == "quotation":
                tree = parse(e["expr"])
                atom = tree.args[0] if tree.op == "not" else tree
                if atom.op == "call" and any(
                    p["type"] in types for p in relations[atom.name]["parameters"]
                ):
                    result.append(f"world.entries[{i}].expr")
        return result
    return []


def check(inp: dict, index: int, output: Path) -> dict:
    q = inp["questions"][index]
    raw = read(output / "raw-result.json")
    if raw["outcome"]["status"] in {"unsupported", "invalid_input"}:
        paths = diagnostic_basis(inp, raw["outcome"]["diagnostic"])
        required_status = (
            "invalid_input"
            if raw["outcome"]["diagnostic"] == "missing_time_context"
            else "unsupported"
        )
        if not paths or raw["outcome"]["status"] != required_status or raw["solver_called"]:
            raise ValueError("Diagnostic basis was not independently confirmed before solver entry")
        return dict(
            input_sha256=digest(inp),
            question=q["id"],
            diagnostic_condition_checked=True,
            paths=paths,
            solver_called=False,
            solver_answer_matches_reference=False,
            semantic_verification_passed=True,
            witness_roles_checked=[],
        )
    # A missing time context is meaningful only for static formulas. The original
    # interpreter predates that input shorthand and indexes 'at' directly. Supply
    # its explicit equivalent without changing the original evidence binding.
    from backend_calibration.modules import metadata, project

    reference_input = copy.deepcopy(project(inp))
    q = reference_input["questions"][index]
    if inp["world"]["modules"]:
        resolution = read(output / "module-resolution.json")
        if (
            resolution["input_sha256"] != digest(inp)
            or resolution["flattened_input"] != reference_input
            or resolution["sources"] != metadata(inp)
        ):
            raise ValueError("Module resolution differs from independent original-source reading")
    for entry in reference_input["world"]["entries"]:
        if entry["kind"] in {"fact", "constraint"} and entry.get("at") is None:
            if diagnostic_basis(inp, "missing_time_context"):
                raise ValueError("Cannot supply static scope for a base-state formula")
            entry["at"] = "static"
    enumerated = reference(reference_input, q)
    if enumerated["outcome"] != raw["outcome"]:
        raise ValueError(
            f"Original input enumeration disagrees: {enumerated['outcome']} != {raw['outcome']}"
        )
    quotes = quotation_registry(reference_input)
    units = {
        e["name"]: e["unit"] for e in reference_input["world"]["entries"] if e["kind"] == "function"
    }
    maps = list(output.glob("*/source-map.json"))
    if raw.get("solver_called", False) and not maps:
        raise ValueError("Missing source maps for compiled subproblems")
    for path in maps:
        mapping = read(path)
        if mapping.get("modules") != metadata(inp) or mapping.get("integer_units") != units:
            raise ValueError("Module identity or integer unit metadata differs from source")
        if mapping.get("quotations") != quotes:
            raise ValueError("Compiled quotation registry differs from original source")
    # The application's range-too-small policy differs from the frozen experiment
    # contract. Only cross-check this additional oracle when the ranges are valid.
    enough = all(
        sum(e["kind"] == "object" and e["type"] == typ for e in inp["world"]["entries"]) <= bound
        for typ, bound in inp["bounds"]["objects"].items()
    )
    static_skip = None if enough else "application rejects ranges below declared object count"
    try:
        static = (
            existing_static_reference(inp, q) if enough and not inp["world"]["modules"] else None
        )
    except PCWError as exc:
        if exc.diagnostic.code != "shadowed_name":
            raise
        static = None
        static_skip = "application disallows lexical shadowing; original-source enumeration used"
    # The application answers false for empty consistency/possibility contexts.
    # The experiment answers consistency=false but leaves proposition answers unset
    # whenever their context is empty. Preserve the original result for inspection.
    static_raw = copy.deepcopy(static)
    if (
        static is not None
        and q["mode"] in {"consistent", "possible"}
        and static
        == dict(status="no_models", answer=False, satisfiable=False, diagnostic="empty_context")
    ):
        static = (
            dict(status="answered", answer=False, satisfiable=False, diagnostic=None)
            if q["mode"] == "consistent"
            else dict(
                status="no_models", answer=None, satisfiable=False, diagnostic="empty_context"
            )
        )
    if static is not None and static != raw["outcome"]:
        raise ValueError(f"Existing static checker disagrees: {static}")
    for role in raw["witness_roles"]:
        data = read(output / f"{role}.json")
        if data["input_sha256"] != digest(inp):
            raise ValueError("Witness is bound to a different original input")
        data["input_sha256"] = digest(reference_input)
        verify(reference_input, q, data, role)
    return dict(
        input_sha256=digest(inp),
        question=q["id"],
        source_reference=enumerated,
        quotation_bindings_checked=quotes,
        module_sources_checked=metadata(inp),
        integer_units_checked=units,
        quotation_source_maps_checked=len(maps),
        existing_static_reference=static,
        existing_static_raw=static_raw,
        existing_static_skip=static_skip,
        solver_answer_matches_reference=True,
        semantic_verification_passed=True,
        witness_roles_checked=raw["witness_roles"],
        proof_certificate_checked=False,
        verifier="source-integer-module-evaluator-v4",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--question", type=int, required=True)
    parser.add_argument("--route", choices=["idp", "smt", "verify"], required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    inp = read(args.input)
    try:
        result = (
            check(inp, args.question, output)
            if args.route == "verify"
            else solve(inp, args.question, args.route, output)
        )
    except Exception as exc:
        outcome = (
            exc.outcome()
            if isinstance(exc, Rejected)
            else dict(
                status="incomplete" if isinstance(exc, TimeoutError | MemoryError) else "error",
                answer=None,
                satisfiable=None,
                diagnostic=type(exc).__name__,
            )
        )
        write(
            output / ("verification-error.json" if args.route == "verify" else "diagnostic.json"),
            dict(
                outcome=outcome,
                message=str(exc),
                path=exc.path if isinstance(exc, Rejected) else None,
                original_input=inp,
                traceback=traceback.format_exc(),
            ),
        )
        result = dict(
            outcome=outcome,
            witness_roles=[],
            exclusion=False,
            solver_called=any(output.glob("*/backend-call.json")),
            semantic_verification_passed=False,
            translation="deterministic",
        )
    result.update(elapsed_ms=round((time.monotonic() - STARTED) * 1000), resources=resources())
    write(output / ("verification.json" if args.route == "verify" else "raw-result.json"), result)
    if args.route != "verify":
        write(
            output / "translated-input.json",
            dict(
                translation="deterministic",
                input_sha256=digest(inp),
                question=inp["questions"][args.question],
                profile="integer-module-history-v1",
                files={
                    str(p.relative_to(output)): file_hash(p)
                    for p in output.rglob("*")
                    if p.is_file()
                },
            ),
        )


if __name__ == "__main__":
    main()
