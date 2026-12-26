"""Run the frozen manual calibration serially in isolated, bounded processes.

This script never changes application state, the corpus, or expected answers.
Use a new work directory per run; archive it only after reviewing the evidence.
"""

from __future__ import annotations

import argparse
import copy
import json
import platform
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

PLAN = ROOT / "benchmarks/backend-pilot-v1.json"


def worker_command(route: str, inp: Path, index: int, folder: Path) -> list[str]:
    env = "smt" if route == "verify" else route
    return [
        "uv",
        "run",
        "--no-project",
        "--python",
        str(ROOT / f".pcw/backend-env/{env}/bin/python"),
        str(ROOT / "scripts/backend_calibration/worker.py"),
        "--input",
        str(inp),
        "--question",
        str(index),
        "--route",
        route,
        "--output",
        str(folder),
    ]


def interrupted(log: dict) -> dict:
    reason = log["stderr"].lower()
    code = (
        "wall_timeout"
        if log["supervisor_timeout"] or "timeout" in reason
        else ("memory_limit" if "oom-kill" in reason else "worker_failure")
    )
    return dict(
        status="error" if code == "worker_failure" else "incomplete",
        answer=None,
        satisfiable=None,
        diagnostic=code,
    )


def collect(inp: dict, q: dict, folder: Path, run_root: Path, log: dict) -> dict:
    raw_path = folder / "raw-result.json"
    if log["returncode"] or not raw_path.exists():
        raw = dict(outcome=interrupted(log), witness_roles=[], exclusion=False, resources={})
        write(raw_path, raw)
        write(folder / "diagnostic.json", raw["outcome"])
    else:
        raw = read(raw_path)
    manifest = folder / "translated-input.json"
    if not manifest.exists():
        write(
            manifest,
            dict(
                input_sha256=digest(inp),
                question=q,
                translation="manual",
                partial=True,
                files={
                    str(p.relative_to(folder)): file_hash(p)
                    for p in folder.rglob("*")
                    if p.is_file()
                },
            ),
        )
    # Verify every emitted subproblem, not just the hash of its manifest.
    for name, expected in read(manifest)["files"].items():
        target = (folder / name).resolve()
        if not target.is_relative_to(folder) or file_hash(target) != expected:
            raise ValueError(f"Translation artifact changed: {name}")
    checked = (folder / "verification.json").exists() and read(folder / "verification.json").get(
        "solver_answer_matches_reference"
    ) is True
    artifacts = []

    def add(role, name, assurance="replayable"):
        path = folder / name
        artifacts.append(
            dict(
                role=role,
                path=str(path.relative_to(run_root)),
                sha256=file_hash(path),
                assurance=assurance,
                verifier="source-boolean-history-evaluator-v1"
                if assurance == "independently_checked"
                else None,
            )
        )

    add("run_log", "run-log.json")
    add("translated_input", "translated-input.json")
    for role in raw["witness_roles"]:
        add(role, f"{role}.json", "independently_checked" if checked else "unverified")
    if raw["exclusion"]:
        add("exclusion", "exclusion.json")
    if (folder / "diagnostic.json").exists():
        add("diagnostic", "diagnostic.json")
    if (folder / "verification.json").exists():
        add("verification_report", "verification.json")
    peak = raw["resources"].get("memory.peak")
    return dict(
        case=inp["case"],
        question=q["id"],
        input_sha256=digest(inp),
        outcome=raw["outcome"],
        elapsed_ms=log["elapsed_ms"],
        peak_memory_kib=(int(peak) + 1023) // 1024 if peak is not None else None,
        evidence=artifacts,
    )


def alpha_suite(output: Path, selection: list[str]) -> Path:
    target = output / "alpha-suite"
    suite = copy.deepcopy(read(SUITE / "suite.json"))
    suite["cases"] = [c for c in suite["cases"] if c["id"] in selection]
    suite["comparisons"] = [
        p for p in suite["comparisons"] if p["before"] in selection and p["after"] in selection
    ]
    maps = {}
    for case in suite["cases"]:
        original = read(SUITE / case["input"])
        maps[case["id"]] = symbol_map(original)
        inp = renamed(original, maps[case["id"]])
        write(target / case["input"], inp)
        case["input_sha256"] = digest(inp)
    expectations = read(SUITE / suite["expectations"])
    expectations["items"] = [e for e in expectations["items"] if e["case"] in selection]
    write(target / suite["expectations"], expectations)
    suite["expectations_sha256"] = digest(expectations)
    shutil.copy2(SUITE / suite["semantics"], target / suite["semantics"])
    write(target / "suite.json", suite)
    write(target / "rename-maps.json", maps)
    load_suite(target)
    return target


def run_route(
    route: str, suite: Path, output: Path, selection: list[str], revisions: dict, environment: str
) -> dict:
    inputs = {case: read(suite / "inputs" / f"{case}.json") for case in selection}
    run = dict(
        format="pcw-backend-results-v1",
        suite_sha256=digest(read(suite / "suite.json")),
        backend="FO(.) / IDP-Z3" if route == "idp" else "direct SMT / Z3",
        backend_version="IDP 0.12.1 / Z3 4.11.2" if route == "idp" else "Z3 4.11.2",
        adapter_revision=revisions["adapter"],
        encoding_revision=revisions["encoding"],
        translation="manual",
        command=["uv", "run", "scripts/run_backend_calibration.py", *sys.argv[1:]],
        environment=environment,
        wall_seconds_per_question=30,
        memory_mib=2048,
        selection=selection,
        results=[],
    )
    for case, inp in inputs.items():
        for index, q in enumerate(inp["questions"]):
            folder = output / case / f"q{index}"
            log = bounded(
                worker_command(route, suite / "inputs" / f"{case}.json", index, folder),
                folder / "run-log.json",
            )
            raw = read(folder / "raw-result.json") if (folder / "raw-result.json").exists() else {}
            if not log["returncode"] and raw.get("outcome", {}).get("status") in {
                "answered",
                "no_models",
            }:
                verify_log = bounded(
                    worker_command("verify", suite / "inputs" / f"{case}.json", index, folder),
                    folder / "verification-log.json",
                )
                if verify_log["returncode"] or not (folder / "verification.json").exists():
                    write(
                        folder / "verification.json",
                        dict(
                            solver_answer_matches_reference=False,
                            interruption=interrupted(verify_log),
                        ),
                    )
            result = collect(inp, q, folder, output, log)
            run["results"].append(result)
            write(output / "results.json", run)
        print(
            f"{output.parent.name}/{route}: {case} ({len(inp['questions'])} questions)", flush=True
        )
    envelope = check_results(suite, output / "results.json")
    write(output / "envelope-check.json", envelope)
    expected = {
        (e["case"], e["question"]): e["outcome"] for e in read(suite / "expectations.json")["items"]
    }
    records = []
    for case, inp in inputs.items():
        for i, _q in enumerate(inp["questions"]):
            path = output / case / f"q{i}/verification.json"
            records.append(read(path) if path.exists() else {})
    summary = dict(
        questions=len(run["results"]),
        statuses=dict(Counter(r["outcome"]["status"] for r in run["results"])),
        expected_matches=sum(
            r["outcome"] == expected[r["case"], r["question"]] for r in run["results"]
        ),
        source_reference_matches=sum(
            v.get("solver_answer_matches_reference") is True for v in records
        ),
        witnesses_checked=sum(len(v.get("witness_roles_checked", [])) for v in records),
        exclusion_questions=sum(
            any(e["role"] == "exclusion" for e in r["evidence"]) for r in run["results"]
        ),
        elapsed_ms=dict(
            min=min(r["elapsed_ms"] for r in run["results"]),
            median=statistics.median(r["elapsed_ms"] for r in run["results"]),
            max=max(r["elapsed_ms"] for r in run["results"]),
        ),
        peak_memory_kib=max((r["peak_memory_kib"] or 0) for r in run["results"]),
        translation="manual",
        automatic_translation_coverage=0,
        proof_certificates_checked=0,
    )
    write(output / "summary.json", summary)
    return summary


def comparisons(output: Path, selection: list[str]) -> dict:
    result = {}
    for route in ("idp", "smt"):
        original = {
            (r["case"], r["question"]): r["outcome"]
            for r in read(output / "original" / route / "results.json")["results"]
        }
        alpha = {
            (r["case"], r["question"]): r["outcome"]
            for r in read(output / "alpha" / route / "results.json")["results"]
        }
        pairs = [
            p
            for p in read(SUITE / "suite.json")["comparisons"]
            if p["before"] in selection and p["after"] in selection
        ]
        pairs.append(
            dict(
                title="检查上限三人变两人",
                before="heir-bella",
                after="heir-two-bound",
                questions=[q["id"] for q in read(SUITE / "inputs/heir-bella.json")["questions"]],
            )
        )
        result[route] = dict(
            alpha_changed=sum(original[k] != alpha[k] for k in original),
            alpha_questions=len(original),
            pairs=[
                dict(
                    title=p["title"],
                    before=p["before"],
                    after=p["after"],
                    questions=[
                        dict(
                            question=q,
                            before=original[p["before"], q],
                            after=original[p["after"], q],
                            changed=original[p["before"], q] != original[p["after"], q],
                        )
                        for q in p["questions"]
                    ],
                )
                for p in pairs
            ],
        )
    write(output / "comparisons.json", result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    plan = read(PLAN)
    if digest(read(SUITE / "suite.json")) != plan["suite_sha256"]:
        raise ValueError("Pilot plan no longer binds to the original suite")
    load_suite(SUITE)
    selection = plan["phases"][0]["selection"]
    sources = [
        Path(__file__),
        ROOT / "scripts/check_backend_contract.py",
        *sorted((ROOT / "scripts/backend_calibration").glob("*.py")),
        *sorted((ROOT / "benchmarks/backend-calibration").glob("*")),
    ]
    hashes = {str(p.relative_to(ROOT)): file_hash(p) for p in sources}
    revisions = dict(
        adapter=digest(hashes),
        encoding=digest(
            {k: v for k, v in hashes.items() if k.endswith(("encodings.py", "manual-models.json"))}
        ),
    )
    for p in sources:
        dest = output / "reproduction" / p.relative_to(ROOT)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, dest)
    shutil.copytree(
        ROOT / "src", output / "reproduction/src", ignore=shutil.ignore_patterns("__pycache__")
    )
    shutil.copytree(SUITE, output / "reproduction/benchmarks/backend-contract-v1")
    shutil.copy2(PLAN, output / "reproduction/benchmarks/backend-pilot-v1.json")
    write(output / "source-hashes.json", hashes)
    environment = dict(
        platform=platform.platform(),
        machine=platform.machine(),
        uv=subprocess.check_output(["uv", "--version"], text=True).strip(),
        dependencies={},
    )
    for route in ("idp", "smt"):
        command = [
            "uv",
            "run",
            "--no-project",
            "--python",
            str(ROOT / f".pcw/backend-env/{route}/bin/python"),
            "python",
            "-c",
            "import sys,json,importlib.metadata as m; print(json.dumps({'python':sys.version,'packages':{d.metadata['Name']:d.version for d in m.distributions()}}))",
        ]
        environment["dependencies"][route] = json.loads(subprocess.check_output(command, text=True))
    write(output / "environment.json", environment)
    limits = preflight(output / "preflight")
    timeout_log = read(output / "preflight/timeout.json")
    limits["actual_watchdog_outcome"] = interrupted(timeout_log)
    if limits["actual_watchdog_outcome"]["status"] != "incomplete":
        raise ValueError("Watchdog incorrectly produced a verdict")
    write(output / "preflight/summary.json", limits)
    alpha = alpha_suite(output, selection)
    summary = {}
    for variant, suite in [
        ("original", output / "reproduction/benchmarks/backend-contract-v1"),
        ("alpha", alpha),
    ]:
        summary[variant] = {}
        for route in ("idp", "smt"):
            summary[variant][route] = run_route(
                route,
                suite,
                output / variant / route,
                selection,
                revisions,
                environment["platform"] + "; environment.json",
            )
    pairs = comparisons(output, selection)
    summary["passed"] = all(
        s["questions"] == s["expected_matches"] == s["source_reference_matches"]
        for variant in ("original", "alpha")
        for s in summary[variant].values()
    )
    summary["passed"] &= all(p["alpha_changed"] == 0 for p in pairs.values())
    write(output / "summary.json", summary)
    print(summary, flush=True)
    raise SystemExit(0 if summary["passed"] else 1)


if __name__ == "__main__":
    main()
