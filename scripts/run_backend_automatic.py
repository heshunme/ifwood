"""Run deterministic core compilation on frozen originals, alpha copies and optional new cases."""

from __future__ import annotations

import argparse
import copy
import json
import platform
import re
import shutil
import statistics
import subprocess
import sys
from collections import Counter
from pathlib import Path

from backend_calibration.common import (
    ROOT,
    SUITE,
    digest,
    file_hash,
    read,
    renamed,
    symbol_map,
    write,
)
from backend_calibration.limits import bounded, preflight
from check_backend_contract import check_results, load_suite
from run_backend_calibration import collect as collect_envelope
from run_backend_calibration import comparisons, interrupted


def command(route, path, index, folder):
    env = "smt" if route == "verify" else route
    return [
        "uv",
        "run",
        "--no-project",
        "--python",
        str(ROOT / f".pcw/backend-env/{env}/bin/python"),
        str(ROOT / "scripts/backend_automatic/worker.py"),
        "--input",
        str(path),
        "--question",
        str(index),
        "--route",
        route,
        "--output",
        str(folder),
    ]


def alpha_input(inp):
    names = (
        symbol_map(dict(inp, bounds=dict(objects={}), world=dict(inp["world"], entries=[])))
        if inp["world"]["modules"]
        else symbol_map(inp)
    )
    for module in inp["world"]["modules"]:
        names[module["name"]] = "符号" + digest(module["name"])[:16]
        names.update(symbol_map(dict(inp, world=dict(inp["world"], entries=module["entries"]))))
    for module in inp["world"]["modules"]:
        for e in module["entries"]:
            if e["kind"] in {"type", "object", "relation"}:
                names[module["name"] + "::" + e["name"]] = (
                    names[module["name"]] + "::" + names[e["name"]]
                )
    for name in re.findall(
        r"(?:exists_one|exists|forall)\s+(\w+)\s*:", json.dumps(inp, ensure_ascii=False)
    ):
        names[name] = "符号" + digest(name)[:16]
    out = renamed(inp, names)
    for original, module in zip(inp["world"]["modules"], out["world"]["modules"], strict=True):
        carrier = dict(
            inp,
            world=dict(entries=original["entries"], scene=None, modules=[]),
            questions=[],
            bounds=dict(objects={}),
        )
        module["entries"] = renamed(carrier, names)["world"]["entries"]
        module["name"] = names[original["name"]]
        module["exports"] = [names[n] for n in original["exports"]]
        for dependency in module["imports"]:
            dependency["module"] = names[dependency["module"]]
    for entry in out["world"]["entries"]:
        if entry["kind"] == "quotation":
            entry["name"] = names[entry["name"]]
    return out, names


def alpha_suite(output, selection):
    target = output / "alpha-suite"
    suite = copy.deepcopy(read(SUITE / "suite.json"))
    suite["cases"] = [c for c in suite["cases"] if c["id"] in selection]
    suite["comparisons"] = [
        p for p in suite["comparisons"] if p["before"] in selection and p["after"] in selection
    ]
    maps = {}
    for case in suite["cases"]:
        inp, maps[case["id"]] = alpha_input(read(SUITE / case["input"]))
        write(target / case["input"], inp)
        case["input_sha256"] = digest(inp)
    expected = read(SUITE / suite["expectations"])
    expected["items"] = [e for e in expected["items"] if e["case"] in selection]
    write(target / suite["expectations"], expected)
    suite["expectations_sha256"] = digest(expected)
    shutil.copy2(SUITE / suite["semantics"], target / suite["semantics"])
    write(target / "suite.json", suite)
    write(target / "rename-maps.json", maps)
    load_suite(target)
    return target


def collect(inp, q, folder, output, log):
    if log["returncode"] or not (folder / "translated-input.json").exists():
        # The shared envelope collector may replace interrupted raw result fields.
        # Bind only the completed translation artifacts, never those replacement fields.
        write(
            folder / "translated-input.json",
            dict(
                translation="deterministic",
                partial=True,
                input_sha256=digest(inp),
                question=q,
                files={
                    str(p.relative_to(folder)): file_hash(p)
                    for p in folder.rglob("*")
                    if p.is_file()
                    and p.name
                    not in {
                        "translated-input.json",
                        "raw-result.json",
                        "diagnostic.json",
                        "run-log.json",
                    }
                },
            ),
        )
    return collect_envelope(inp, q, folder, output, log)


def run_route(route, suite_root, output, selection, revisions, versions):
    suite, inputs, expected = load_suite(suite_root)
    cases = {c.id: c for c in suite.cases}
    goals = {(e.case, e.question): e.outcome.model_dump() for e in expected.items}
    run = dict(
        format="pcw-backend-results-v1",
        suite_sha256=digest(read(suite_root / "suite.json")),
        backend="FO(.) / IDP-Z3" if route == "idp" else "direct SMT / Z3",
        backend_version=versions[route],
        adapter_revision=revisions["adapter"],
        encoding_revision=revisions["encoding"],
        translation="deterministic",
        command=["uv", "run", "scripts/run_backend_automatic.py", *sys.argv[1:]],
        environment=platform.platform() + "; environment.json in run root",
        wall_seconds_per_question=30,
        memory_mib=2048,
        selection=selection,
        results=[],
    )
    verifications = {}
    for case in selection:
        path = suite_root / cases[case].input
        inp = inputs[case].model_dump()
        for index, q in enumerate(inp["questions"]):
            folder = output / case / f"q{index}"
            log = bounded(command(route, path, index, folder), folder / "run-log.json")
            raw = read(folder / "raw-result.json") if (folder / "raw-result.json").exists() else {}
            if not log["returncode"] and raw.get("outcome", {}).get("status") in {
                "answered",
                "no_models",
                "unsupported",
                "invalid_input",
            }:
                verify_log = bounded(
                    command("verify", path, index, folder), folder / "verification-log.json"
                )
                if verify_log["returncode"] or not (folder / "verification.json").exists():
                    write(
                        folder / "verification.json",
                        dict(
                            semantic_verification_passed=False, interruption=interrupted(verify_log)
                        ),
                    )
            verifications[case, q["id"]] = (
                read(folder / "verification.json")
                if (folder / "verification.json").exists()
                else {}
            )
            run["results"].append(collect(inp, q, folder, output, log))
            write(output / "results.json", run)
        print(
            f"{output.parent.name}/{route}: {case} ({len(inp['questions'])} questions)", flush=True
        )
    write(output / "envelope-check.json", check_results(suite_root, output / "results.json"))
    groups = {}
    for group in ("core", "boundary", "extension"):
        records = [r for r in run["results"] if cases[r["case"]].group == group]
        if not records:
            continue
        checks = [verifications[r["case"], r["question"]] for r in records]
        groups[group] = dict(
            questions=len(records),
            statuses=dict(Counter(r["outcome"]["status"] for r in records)),
            expected_matches=sum(r["outcome"] == goals[r["case"], r["question"]] for r in records),
            verified=sum(v.get("semantic_verification_passed") is True for v in checks),
            source_reference_matches=sum(
                v.get("solver_answer_matches_reference") is True for v in checks
            ),
            diagnostics_checked=sum(v.get("diagnostic_condition_checked") is True for v in checks),
            witnesses_checked=sum(len(v.get("witness_roles_checked", [])) for v in checks),
            existing_static_checks=sum(
                v.get("existing_static_reference") is not None for v in checks
            ),
        )
    summary = dict(
        groups=groups,
        questions=len(run["results"]),
        translation="deterministic",
        passed=all(
            g["questions"] == g["expected_matches"] == g["verified"] for g in groups.values()
        ),
        elapsed_ms=dict(
            min=min(r["elapsed_ms"] for r in run["results"]),
            median=statistics.median(r["elapsed_ms"] for r in run["results"]),
            max=max(r["elapsed_ms"] for r in run["results"]),
        ),
        peak_memory_kib=max(r["peak_memory_kib"] or 0 for r in run["results"]),
        proof_certificates_checked=0,
    )
    write(output / "summary.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--challenge-suite", type=Path)
    parser.add_argument(
        "--include-beliefs-order",
        action="store_true",
        help="Also run the three frozen quotation/qualitative snapshots (14 questions)",
    )
    parser.add_argument(
        "--include-definitions",
        action="store_true",
        help="Also run the three frozen positive-recursion/derived-state snapshots (9 questions)",
    )
    parser.add_argument(
        "--all-extensions",
        action="store_true",
        help="Run all 122 frozen questions, including integers and modules",
    )
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    plan = read(ROOT / "benchmarks/backend-pilot-v1.json")
    if digest(read(SUITE / "suite.json")) != plan["suite_sha256"]:
        raise ValueError("Frozen suite changed")
    selection = list(plan["phases"][1]["selection"])
    if args.all_extensions:
        selection.extend(plan["phases"][2]["selection"])
    if args.include_definitions and not args.all_extensions:
        selection.extend(
            case
            for case in plan["phases"][2]["selection"]
            if any(
                e["kind"] == "definition"
                for e in read(SUITE / "inputs" / f"{case}.json")["world"]["entries"]
            )
        )
    if args.include_beliefs_order and not args.all_extensions:
        selection.extend(
            case
            for case in plan["phases"][2]["selection"]
            if set(read(SUITE / "inputs" / f"{case}.json")["features"])
            <= {"finite-static", "ground-quotations"}
        )
    write(
        output / "selection.json",
        dict(
            selection=selection,
            include_definitions=args.include_definitions,
            include_beliefs_order=args.include_beliefs_order,
            all_extensions=args.all_extensions,
        ),
    )
    load_suite(SUITE)
    sources = [
        Path(__file__),
        *sorted((ROOT / "src/pcw/formal").rglob("*.py")),
        ROOT / "scripts/run_backend_calibration.py",
        ROOT / "scripts/check_backend_contract.py",
        *sorted((ROOT / "scripts/backend_automatic").glob("*.py")),
        *sorted((ROOT / "scripts/backend_calibration").glob("*.py")),
        *sorted((ROOT / "benchmarks/backend-calibration").glob("*")),
    ]
    hashes = {str(p.relative_to(ROOT)): file_hash(p) for p in sources if p.is_file()}
    revisions = dict(
        adapter=digest(hashes),
        encoding=digest({p: h for p, h in hashes.items() if "backend_automatic/" in p}),
    )
    for name in hashes:
        target = output / "reproduction" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, target)
    shutil.copytree(
        ROOT / "src",
        output / "reproduction/src",
        ignore=shutil.ignore_patterns("__pycache__"),
        dirs_exist_ok=True,
    )
    shutil.copytree(SUITE, output / "reproduction/benchmarks/backend-contract-v1")
    shutil.copy2(
        ROOT / "benchmarks/backend-pilot-v1.json",
        output / "reproduction/benchmarks/backend-pilot-v1.json",
    )
    write(output / "source-hashes.json", hashes)
    environment = dict(
        platform=platform.platform(),
        uv=subprocess.check_output(["uv", "--version"], text=True).strip(),
        dependencies={},
    )
    versions = {}
    for route in ("idp", "smt"):
        cmd = [
            "uv",
            "run",
            "--no-project",
            "--python",
            str(ROOT / f".pcw/backend-env/{route}/bin/python"),
            "python",
            "-c",
            "import sys,json,z3,importlib.metadata as m; print(json.dumps({'python':sys.version,'z3':z3.get_version_string(),'packages':{d.metadata['Name'].lower():d.version for d in m.distributions()}}))",
        ]
        info = json.loads(subprocess.check_output(cmd, text=True))
        if info["packages"]["z3-solver"] != "4.11.2.0" or (
            route == "idp" and info["packages"]["idp-engine"] != "0.12.1"
        ):
            raise ValueError("Installed backend versions differ from the fixed experiment locks")
        environment["dependencies"][route] = info
        versions[route] = (
            ("IDP " + info["packages"]["idp-engine"] + " / " if route == "idp" else "")
            + "Z3 "
            + info["z3"]
        )
    write(output / "environment.json", environment)
    preflight(output / "preflight")
    alpha = alpha_suite(output, selection)
    variants = [
        ("original", output / "reproduction/benchmarks/backend-contract-v1", selection),
        ("alpha", alpha, selection),
    ]
    if args.challenge_suite:
        target = output / "challenge-suite"
        shutil.copytree(args.challenge_suite, target)
        suite, _, _ = load_suite(target)
        variants.append(("challenge", target, [c.id for c in suite.cases]))
    summary = {}
    for name, suite_root, selected in variants:
        summary[name] = {
            route: run_route(
                route, suite_root, output / name / route, selected, revisions, versions
            )
            for route in ("idp", "smt")
        }
    pairs = comparisons(output, selection)
    passed = all(s["passed"] for variant in summary.values() for s in variant.values())
    passed &= all(p["alpha_changed"] == 0 for p in pairs.values())
    summary["passed"] = passed
    write(output / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    raise SystemExit(0 if passed else 1)


if __name__ == "__main__":
    main()
