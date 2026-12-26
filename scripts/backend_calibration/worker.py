"""One bounded question or independent verification in a fresh experiment process."""

from __future__ import annotations

import argparse
import importlib.metadata
import itertools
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
    manual_config,
    read,
    write,
)
from backend_calibration.semantics import (  # noqa: E402
    existing_static_reference,
    reference,
    verify,
    witness,
)


def resources():
    rel = Path("/proc/self/cgroup").read_text().strip().split("::", 1)[1]
    root = Path("/sys/fs/cgroup") / rel.lstrip("/")
    data = {"cgroup": rel}
    for name in ("memory.max", "memory.swap.max", "memory.peak", "cpu.max", "pids.max"):
        if (root / name).exists():
            data[name] = (root / name).read_text().strip()
    return data


def decoded(inp, q, layout, values):
    valuation = {}
    for name, args, step in layout.slots:
        valuation.setdefault((name, step), set())
        if values[layout.alias[name, args, step]]:
            valuation[name, step].add(args)
    actions = []
    c = layout.c
    if c["family"] == "key":
        for choice in layout.choices:
            actions.append(
                dict(action=c["open_action"], args=[c["person"], c["door"]])
                if values[choice]
                else dict(action=c["wait_action"], args=[])
            )
    elif c["family"] == "branch":
        actions = [dict(action=c["action"], args=[]) for _ in range(layout.n)]
    return witness(inp, q, layout.domains, valuation, actions)


def solve(inp, q, route, output):
    from backend_calibration.encodings import IDP, SMT, Layout

    config = manual_config(inp)
    backend = IDP if route == "idp" else SMT
    log = []
    ranges = [(domains, n) for domains, n in itertools.product(domain_options(inp), lengths(q))]

    def search(phase):
        for index, (domains, n) in enumerate(ranges):
            folder = output / f"{phase}-{index}"
            folder.mkdir()
            layout = Layout(inp, config, domains, n)
            write(folder / "source-map.json", layout.source_map())
            engine = backend(layout)
            for obs in q["given"]:
                step = {"initial": 0, "final": n, "static": None}[obs["at"]]
                engine.add_constraint(engine.expression(obs["expr"], step))
            for t, call in enumerate(q["trace"] or []):
                engine.force_action(t, call)
            if phase != "context":
                goal = engine.expression(q["expr"], n if inp["world"]["scene"] else None)
                engine.add_constraint(engine.ops["not"](goal) if q["mode"] == "necessary" else goal)
            status, values, reason = engine.solve(folder)
            record = dict(
                phase=phase,
                domains=domains,
                steps=n,
                status=status,
                reason=reason,
                directory=folder.name,
            )
            log.append(record)
            write(output / "subchecks.json", log)
            if status == "unknown":
                raise TimeoutError(f"backend unknown: {reason}")
            if status == "sat":
                return decoded(inp, q, layout, values)
            if status != "unsat":
                raise ValueError(f"Unexpected solver verdict {status}")
        return None

    base = search("context")
    match = None
    if base is not None and q["mode"] not in {"consistent", "trace_valid"}:
        match = search("counterexample" if q["mode"] == "necessary" else "target")
    verdict = answer(q["mode"], base is not None, match is not None, bool(inp["world"]["scene"]))
    roles = {}
    if q["mode"] in {"consistent", "trace_valid"} and base:
        roles["witness"] = base
    elif base is not None and verdict["status"] == "answered":
        if q["mode"] == "necessary" and not verdict["answer"]:
            roles["counterexample"] = match
        elif q["mode"] != "necessary" and verdict["answer"]:
            roles["witness"] = match
        else:
            roles["base_witness"] = base
    for role, model in roles.items():
        write(output / f"{role}.json", model)
    excluded = None
    if base is None or (q["mode"] not in {"consistent", "trace_valid"} and match is None):
        excluded = (
            "context"
            if base is None
            else "counterexample"
            if q["mode"] == "necessary"
            else "target"
        )
        relevant = [x for x in log if x["phase"] == excluded]
        if len(relevant) != len(ranges) or any(x["status"] != "unsat" for x in relevant):
            raise ValueError("Incomplete exclusion across domain/length subproblems")
        write(
            output / "exclusion.json",
            dict(
                input_sha256=digest(inp),
                question=q,
                excluded=excluded,
                covered_subproblems=relevant,
                assurance="replayable",
                note="SMT exclusion with independent finite reference checked separately; no proof certificate",
            ),
        )
    files = {str(p.relative_to(output)): file_hash(p) for p in output.rglob("*") if p.is_file()}
    write(
        output / "translated-input.json",
        dict(
            translation="manual",
            family=config["family"],
            input_sha256=digest(inp),
            files=files,
            question=q,
        ),
    )
    import z3

    return dict(
        outcome=verdict,
        witness_roles=list(roles),
        exclusion=excluded is not None,
        backend_version=(importlib.metadata.version("idp-engine") + " / " if route == "idp" else "")
        + "Z3 "
        + z3.get_version_string(),
        translation="manual",
    )


def check(inp, q, output):
    raw = read(output / "raw-result.json")
    enumerated = reference(inp, q)
    static = existing_static_reference(inp, q)
    if static is not None and static != raw["outcome"]:
        raise ValueError(f"Existing static reference disagrees: {static}")
    if enumerated["outcome"] != raw["outcome"]:
        raise ValueError(f"Source reference disagrees: {enumerated['outcome']} != {raw['outcome']}")
    checked = []
    for role in raw["witness_roles"]:
        verify(inp, q, read(output / f"{role}.json"), role)
        checked.append(role)
    return dict(
        input_sha256=digest(inp),
        question=q["id"],
        witness_roles_checked=checked,
        source_reference=enumerated,
        existing_static_reference=static,
        solver_answer_matches_reference=True,
        proof_certificate_checked=False,
        verifier="source-boolean-history-evaluator-v1; full finite enumeration for this calibrated input",
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--question", type=int, required=True)
    parser.add_argument("--route", choices=("idp", "smt", "verify"), required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    inp = read(args.input)
    q = inp["questions"][args.question]
    try:
        result = (
            check(inp, q, output) if args.route == "verify" else solve(inp, q, args.route, output)
        )
    except Exception as exc:
        write(
            output / ("verification-error.json" if args.route == "verify" else "diagnostic.json"),
            dict(error=type(exc).__name__, message=str(exc), traceback=traceback.format_exc()),
        )
        result = dict(
            outcome=dict(
                status="incomplete" if isinstance(exc, TimeoutError | MemoryError) else "error",
                answer=None,
                satisfiable=None,
                diagnostic=type(exc).__name__,
            ),
            witness_roles=[],
            exclusion=False,
        )
    result["elapsed_ms"] = round((time.monotonic() - STARTED) * 1000)
    result["resources"] = resources()
    write(output / ("verification.json" if args.route == "verify" else "raw-result.json"), result)


if __name__ == "__main__":
    main()
