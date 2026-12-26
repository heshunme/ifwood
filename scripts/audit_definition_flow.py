"""Replay frozen definitions through the application and exercise the guided lifecycle."""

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

from pcw.derived_presets import draft, questions  # noqa: E402
from pcw.dynamic_presets import limits  # noqa: E402
from pcw.formal.reference.semantics import reference  # noqa: E402
from pcw.formal.supervisor import execute  # noqa: E402
from pcw.models import PCWError  # noqa: E402
from pcw.service import PCWService  # noqa: E402


def submission(view, inp):
    dynamic = inp["world"]["scene"] is not None
    items = inp["world"]["entries"] + (
        [dict(kind="scene", name="审计场景", **inp["world"]["scene"])] if dynamic else []
    )
    requested = []
    for q in inp["questions"]:
        item = dict(name=q["id"], **{k: v for k, v in q.items() if k != "id"})
        if not dynamic:
            item["given"] = [g["expr"] for g in q["given"]]
        requested.append(item)
    return dict(
        schema_version="pcw-defined-1",
        base=view["revision"],
        scope=view["scope"],
        source="冻结定义题的应用映射；程序验收，非 owner 体验。",
        changes=[dict(op="add", item=e) for e in items],
        checks=dict(
            profile="history-v1" if dynamic else "defined-static-v1",
            limits=limits(inp["bounds"]["objects"]),
            questions=requested,
        ),
    )


def lifecycle(svc, output):
    records = {}

    def candidate(world, step, accept=False):
        c = svc.submit(world, draft(svc.read(world), step), "audit-program")
        write(output / f"{step}.json", c)
        for r in [
            c["report"]["consistency"],
            *c["report"]["questions"],
            *[r["result"] for r in c["report"]["requirements"]],
        ]:
            assert r["state"] not in {"incomplete", "invalid_range"}
        records[step] = c
        if accept:
            svc.accept(world, c["id"], "audit-program")
        return c

    def answers(c):
        return [r["answer"] for r in c["report"]["questions"]]

    svc.create_world("roads", "道路", "世界", "audit-program")
    closed = candidate("roads", "roads-start", True)
    partial = candidate("roads", "roads-partial")
    cut = candidate("roads", "roads-cut")
    assert answers(closed) == [True, False, True, False]
    assert answers(partial) == [True, True, True, True]
    assert answers(cut) == [False, False, True, False]
    for c in [partial, cut]:
        assert c["submission"]["checks"] == closed["submission"]["checks"]
    svc.create_world("dynamic", "道路变化", "世界", "audit-program")
    dyn = candidate("dynamic", "roads-dynamic", True)
    assert answers(dyn) == [True, False, True, True, False]
    svc.create_world("backup", "备用道路", "世界", "audit-program")
    backup = candidate("backup", "roads-backup", True)
    head = svc.read("backup")["revision"]
    removed = candidate("backup", "roads-remove-backup")
    assert removed["report"]["consistency"]["answer"] is True
    assert removed["report"]["requirements"][0]["met"] is False
    try:
        svc.accept("backup", removed["id"], "audit-program")
    except PCWError as exc:
        assert exc.diagnostic.code == "not_eligible"
        write(output / "accept-rejected.json", exc.diagnostic.model_dump())
    else:
        raise AssertionError("Broken requirement was accepted")
    assert svc.read("backup")["revision"] == head
    restored = candidate("backup", "roads-restore-backup")
    assert restored["report"]["requirements"][0]["met"] is True
    assert answers(backup) == answers(restored) != answers(removed)
    assert backup["submission"]["checks"] == removed["submission"]["checks"]
    svc.create_world("titles", "身份与称号", "世界", "audit-program")
    assert answers(candidate("titles", "titles-start", True)) == [True, True, True]
    reopened = PCWService(svc.repo.path).query("dynamic", questions("roads-dynamic"))
    write(output / "reopened-query.json", reopened)
    assert [r["answer"] for r in reopened["results"]] == answers(dyn)
    summary = dict(
        passed=True,
        formal_head_unchanged_on_rejection=True,
        fixed_changes=dict(closed_to_partial=2, closed_to_cut=1, backup_removed=3),
    )
    # Compute every reading from the original fixed questions rather than prefilled counters.
    for key, before, after in [
        ("closed_to_partial", closed, partial),
        ("closed_to_cut", closed, cut),
        ("backup_removed", backup, removed),
    ]:
        summary["fixed_changes"][key] = dict(
            changed=sum(a != b for a, b in zip(answers(before), answers(after), strict=True)),
            questions=len(answers(before)),
        )
    write(output / "summary.json", summary)
    return summary


def run(output):
    output.mkdir(parents=True, exist_ok=False)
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
    rows, signatures = [], {}
    groups = [
        ("original", ROOT / "benchmarks/backend-contract-v1"),
        ("supplemental", ROOT / "benchmarks/backend-automatic/definition-challenges"),
    ]
    for group, folder in groups:
        suite = read(folder / "suite.json")
        expected = {
            (e["case"], e["question"]): e["outcome"]
            for e in read(folder / "expectations.json")["items"]
        }
        cases = [
            c
            for c in suite["cases"]
            if (
                c["id"] in {"ancestor-chain", "ancestor-cut", "title-recomputed"}
                if group == "original"
                else c["group"] == "extension"
            )
        ]
        for variant in ["original", "alpha"]:
            for case in cases:
                source = read(folder / case["input"])
                inp = alpha_input(source)[0] if variant == "alpha" else source
                world_id = f"{group}-{variant}-{case['id']}"
                view = svc.create_world(world_id, world_id, "世界", "audit-program")
                doc = submission(view, inp)
                candidate = svc.submit(world_id, doc, "audit-program")
                target = output / group / variant / case["id"]
                target.mkdir(parents=True)
                write(target / "source-input.json", inp)
                write(target / "submission.json", doc)
                write(target / "candidate.json", candidate)
                assert candidate["report"]["consistency"]["state"] not in {
                    "incomplete",
                    "invalid_range",
                }
                for i, result in enumerate(candidate["report"]["questions"]):
                    evidence = result["solver_evidence"]
                    assert evidence["status"] == "complete"
                    mapped = evidence["request"]["input"]
                    original_q = inp["questions"][i]
                    # Check the original fixture, not only the application's normalized projection.
                    original_reference = reference(inp, original_q)
                    normalized_reference = reference(mapped, mapped["questions"][0])
                    smt = execute(
                        mapped,
                        doc["checks"]["limits"],
                        evidence["request"]["sources"],
                        comparison_route="smt",
                    )
                    write(target / f"q{i}-reference.json", original_reference)
                    write(target / f"q{i}-normalized-reference.json", normalized_reference)
                    write(target / f"q{i}-smt.json", smt)
                    assert (
                        evidence["outcome"]
                        == expected[case["id"], original_q["id"]]
                        == (original_reference["outcome"])
                        == normalized_reference["outcome"]
                        == smt.get("outcome")
                    )
                    key = (group, case["id"], original_q["id"])
                    signature = {k: result[k] for k in ["state", "answer", "satisfiable"]}
                    if variant == "original":
                        signatures[key] = signature
                    else:
                        assert signature == signatures[key]
                    rows.append(
                        dict(
                            group=group,
                            variant=variant,
                            case=case["id"],
                            question=original_q["id"],
                            signature=signature,
                            expected_match=True,
                            source_match=True,
                            smt_match=True,
                            alpha_changed=False,
                        )
                    )
                print(
                    f"{group}/{variant}: {case['id']} ({len(inp['questions'])} questions)",
                    flush=True,
                )
    lifecycle_result = lifecycle(svc, output / "lifecycle")
    assert all(file_hash(ROOT / p) == h for p, h in hashes.items())
    summary = dict(
        passed=True,
        original_questions=9,
        supplemental_questions=31,
        alpha_questions=len(signatures),
        alpha_changes=0,
        rows=rows,
        lifecycle=lifecycle_result,
        provenance="program audit; no owner experience or language model calls",
    )
    assert len(signatures) == 40 and len(rows) == 80
    write(output / "summary.json", summary)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = run(args.output)
    print(json.dumps({k: v for k, v in result.items() if k != "rows"}, ensure_ascii=False))
