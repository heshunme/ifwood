"""Replay frozen dynamic core through the application, plus rename/source/SMT checks."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "src")]

from backend_calibration.common import file_hash, read, write  # noqa: E402
from run_backend_automatic import alpha_input  # noqa: E402

from pcw.dynamic_presets import limits  # noqa: E402
from pcw.formal.reference.semantics import reference  # noqa: E402
from pcw.formal.supervisor import execute  # noqa: E402
from pcw.service import PCWService  # noqa: E402


def run(output):
    output.mkdir(parents=True, exist_ok=False)
    inputs = ROOT / "benchmarks/backend-contract-v1"
    suite = read(inputs / "suite.json")
    expected = read(inputs / "expectations.json")
    expected = {(e["case"], e["question"]): e["outcome"] for e in expected["items"]}
    hashes = {
        str(p.relative_to(ROOT)): file_hash(p)
        for p in sorted((ROOT / "src").rglob("*"))
        if p.is_file() and "__pycache__" not in p.parts
    }
    write(output / "source-hashes.json", hashes)
    shutil.copytree(
        ROOT / "src", output / "reproduction/src", ignore=shutil.ignore_patterns("__pycache__")
    )
    svc = PCWService(output / "worlds.sqlite3")
    rows = []
    signatures = {}
    for variant in ["original", "alpha"]:
        for case in suite["cases"]:
            original = read(inputs / case["input"])
            if case["group"] != "core" or not original["world"]["scene"]:
                continue
            inp = alpha_input(original)[0] if variant == "alpha" else original
            world_id = variant + "-" + case["id"]
            svc.create_world(world_id, world_id, "世界", "audit-program")
            items = inp["world"]["entries"] + [
                dict(kind="scene", name="审计场景", **inp["world"]["scene"])
            ]
            requested = [
                dict(name=q["id"], **{k: v for k, v in q.items() if k != "id"})
                for q in inp["questions"]
            ]
            doc = dict(
                schema_version="pcw-history-1",
                base=svc.read(world_id)["revision"],
                scope="世界",
                source="冻结动态用例的确定性应用映射；非 owner 体验。",
                changes=[dict(op="add", item=e) for e in items],
                checks=dict(
                    profile="history-v1",
                    limits=limits(inp["bounds"]["objects"]),
                    questions=requested,
                ),
            )
            candidate = svc.submit(world_id, doc, "audit-program")
            folder = output / variant / case["id"]
            folder.mkdir(parents=True)
            write(folder / "source-input.json", inp)
            write(folder / "submission.json", doc)
            write(folder / "candidate.json", candidate)
            assert candidate["report"]["consistency"]["state"] not in {
                "incomplete",
                "invalid_range",
            }
            for i, result in enumerate(candidate["report"]["questions"]):
                evidence = result["solver_evidence"]
                assert evidence["status"] == "complete"
                mapped = evidence["request"]["input"]
                q = mapped["questions"][0]
                source = reference(mapped, q)
                smt = execute(
                    mapped,
                    doc["checks"]["limits"],
                    evidence["request"]["sources"],
                    comparison_route="smt",
                )
                write(folder / f"q{i}-reference.json", source)
                write(folder / f"q{i}-smt.json", smt)
                expected_outcome = expected[case["id"], inp["questions"][i]["id"]]
                assert (
                    evidence["outcome"]
                    == expected_outcome
                    == source["outcome"]
                    == smt.get("outcome")
                )
                signature = {k: result[k] for k in ["state", "answer", "satisfiable"]}
                key = (case["id"], q["id"])
                changed = False
                if variant == "original":
                    signatures[key] = signature
                else:
                    changed = signature != signatures[key]
                assert not changed
                rows.append(
                    dict(
                        variant=variant,
                        case=case["id"],
                        question=q["id"],
                        signature=signature,
                        expected_match=True,
                        source_match=True,
                        smt_match=True,
                        alpha_changed=changed,
                    )
                )
            print(f"{variant}: {case['id']} ({len(requested)} questions)", flush=True)
    assert all(file_hash(ROOT / p) == h for p, h in hashes.items())
    summary = dict(
        passed=True,
        original_questions=len(signatures),
        alpha_questions=len(signatures),
        alpha_changes=sum(r["alpha_changed"] for r in rows),
        rows=rows,
        provenance="program audit; not owner experience; no language model calls",
    )
    write(output / "summary.json", summary)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.output)
    print(json.dumps({k: v for k, v in result.items() if k != "rows"}, ensure_ascii=False))
