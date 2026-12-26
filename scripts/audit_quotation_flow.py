"""Replay frozen quotation/qualitative questions through the application and isolated solvers."""

from __future__ import annotations

import argparse
import copy
import json
import shutil
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "src")]

from run_backend_automatic import alpha_input  # noqa: E402

from pcw.dynamic_presets import limits  # noqa: E402
from pcw.formal.common import file_hash, read, write  # noqa: E402
from pcw.formal.reference.semantics import reference  # noqa: E402
from pcw.formal.supervisor import execute  # noqa: E402
from pcw.models import PCWError  # noqa: E402
from pcw.quotation_presets import draft, questions  # noqa: E402
from pcw.service import PCWService  # noqa: E402


def submission(view, inp):
    items = copy.deepcopy(inp["world"]["entries"])
    names = {e["name"] for e in items}
    for i, item in enumerate(items):
        if item["kind"] == "quotation":
            name = f"引用条目{i}"
            while name in names:
                name += "_"
            item.update(object=item["name"], name=name)
            names.add(name)
    dynamic = inp["world"]["scene"] is not None
    if dynamic:
        items.append(dict(kind="scene", name="审计场景", **inp["world"]["scene"]))
    profile = (
        "history-v1"
        if dynamic
        else "defined-static-v1"
        if any(e["kind"] == "definition" for e in items)
        else "quoted-static-v1"
        if any(e["kind"] == "quotation" for e in items)
        else "static-v1"
    )
    budget = limits(inp["bounds"]["objects"])
    if profile == "static-v1":
        budget = dict(
            objects=inp["bounds"]["objects"], max_interpretations=100000, max_operations=10000000
        )
    requested = []
    for q in inp["questions"]:
        question = dict(name=q["id"], **{k: v for k, v in q.items() if k != "id"})
        if not dynamic:
            question["given"] = [g["expr"] for g in q["given"]]
        requested.append(question)
    return dict(
        schema_version="pcw-quotation-1",
        base=view["revision"],
        scope=view["scope"],
        source="冻结题的应用映射；程序审计，非 owner 体验。",
        changes=[dict(op="add", item=e) for e in items],
        checks=dict(profile=profile, limits=budget, questions=requested),
    )


def signature(result):
    return {k: result[k] for k in ["state", "answer", "satisfiable"]}


def lifecycle(svc, output):
    def candidate(world, step, accept=False):
        c = svc.submit(world, draft(svc.read(world), step), "audit-program")
        write(output / f"{step}.json", c)
        assert c["report"]["consistency"]["state"] == "answered"
        if accept:
            svc.accept(world, c["id"], "audit-program")
        return c

    def answers(c):
        return [r["answer"] for r in c["report"]["questions"]]

    svc.create_world("bridge", "桥", "世界", "audit-program")
    before = candidate("bridge", "beliefs-start", True)
    after = candidate("bridge", "beliefs-reality", True)
    assert answers(before) == [True, False, True, True, True, False, True, True]
    assert answers(after) == [True, True, True, True, True, False, True, True]
    assert before["submission"]["checks"] == after["submission"]["checks"]
    required = candidate("bridge", "beliefs-require", True)
    head = svc.read("bridge")["revision"]
    denied = candidate("bridge", "beliefs-deny")
    assert denied["report"]["consistency"]["answer"] is True
    assert denied["report"]["requirements"][0]["met"] is False
    try:
        svc.accept("bridge", denied["id"], "audit-program")
    except PCWError as exc:
        assert exc.diagnostic.code == "not_eligible"
        write(output / "accept-rejected.json", exc.diagnostic.model_dump())
    else:
        raise AssertionError("Broken requirement accepted")
    assert svc.read("bridge")["revision"] == head
    restored = candidate("bridge", "beliefs-restore", True)
    assert answers(required) == answers(restored)
    reopened = PCWService(svc.repo.path).query(
        "bridge", questions("beliefs"), actor="audit-program"
    )
    write(output / "reopened.json", reopened)
    assert [r["answer"] for r in reopened["results"]] == answers(restored)
    svc.create_world("dynamic", "动态信念", "世界", "audit-program")
    dynamic = candidate("dynamic", "beliefs-dynamic", True)
    assert answers(dynamic) == [True, False, True, False]
    # Definitions read ordinary belief relations; quotation bodies remain static base literals.
    combinations = []
    for mode in ["static", "dynamic"]:
        world = "combined-" + mode
        svc.create_world(world, world, "世界", "audit-program")
        doc = draft(svc.read(world), "beliefs-start" if mode == "static" else "beliefs-dynamic")
        doc["changes"].append(
            dict(
                op="add",
                item=dict(
                    kind="definition",
                    name="正信念",
                    parameters=[],
                    temporal="static" if mode == "static" else "derived-state",
                    semantics="equivalence",
                    expr="相信(诺拉, 桥可通)",
                ),
            )
        )
        if mode == "static":
            doc["checks"]["profile"] = "defined-static-v1"
            q = dict(name="读取信念", mode="necessary", expr="正信念()")
        else:
            q = dict(
                name="信念更新后派生撤销",
                mode="trace_valid",
                trace=[dict(action="改信桥不通", args=[])],
                given=[dict(at="final", expr="not 正信念()")],
            )
        doc["checks"]["questions"] = [q]
        c = svc.submit(world, doc, "audit-program")
        assert answers(c) == [True]
        result = c["report"]["questions"][0]
        evidence = result["solver_evidence"]
        inp = evidence["request"]["input"]
        assert reference(inp, inp["questions"][0])["outcome"] == evidence["outcome"]
        svc.accept(world, c["id"], "audit-program")
        write(output / f"{world}.json", c)
        combinations.append(dict(mode=mode, passed=True))
    # Explicit cause removal: identical question, assumptions, limits; remove only the bridge law.
    source = read(
        ROOT / "benchmarks/backend-automatic/belief-challenges/inputs/explicit-truth-bridge.json"
    )
    world = "cause-removal"
    svc.create_world(world, world, "世界", "audit-program")
    doc = submission(svc.read(world), source)
    first = svc.submit(world, doc, "audit-program")
    svc.accept(world, first["id"], "audit-program")
    view = svc.read(world)
    rule = next(e for e in view["snapshot"]["entries"] if e["item"]["name"] == "bridge")
    doc.update(base=view["revision"], changes=[dict(op="remove", target=rule["id"])])
    second = svc.submit(world, doc, "audit-program")
    assert answers(first)[0] is True and answers(second)[0] is False
    assert first["submission"]["checks"] == second["submission"]["checks"]
    write(output / "cause-before.json", first)
    write(output / "cause-after.json", second)
    summary = dict(
        passed=True,
        fixed_eight_changes=sum(
            a != b for a, b in zip(answers(before), answers(after), strict=True)
        ),
        fixed_eight_questions=8,
        blocked_acceptance=True,
        restored=True,
        reopened=True,
        explicit_dynamic_answers=answers(dynamic),
        definition_combinations=combinations,
        cause_ablation=dict(question=source["questions"][0], before=True, after=False),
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
    shutil.copy(__file__, output / "reproduction/audit_quotation_flow.py")
    svc = PCWService(output / "worlds.sqlite3")
    old_ids = {
        c["id"]
        for c in read(ROOT / "benchmarks/backend-automatic/definition-challenges/suite.json")[
            "cases"
        ]
    }
    rows, signatures, counts, frozen = [], {}, Counter(), {}
    for group, folder in [
        ("original", ROOT / "benchmarks/backend-contract-v1"),
        ("supplemental", ROOT / "benchmarks/backend-automatic/belief-challenges"),
    ]:
        expected = {
            (e["case"], e["question"]): e["outcome"]
            for e in read(folder / "expectations.json")["items"]
        }
        cases = (
            [
                c
                for c in read(folder / "suite.json")["cases"]
                if c["id"] in {"belief-broken", "belief-working", "qualitative-order"}
            ]
            if group == "original"
            else [c for c in read(folder / "suite.json")["cases"] if c["id"] not in old_ids]
        )
        for path in [
            folder / "suite.json",
            folder / "expectations.json",
            *[folder / c["input"] for c in cases],
        ]:
            frozen[str(path.relative_to(ROOT))] = file_hash(path)
        for variant in ["original", "alpha"]:
            for case in cases:
                source = read(folder / case["input"])
                inp = alpha_input(source)[0] if variant == "alpha" else source
                topic = "quotation" if "ground-quotations" in source["features"] else "qualitative"
                world = f"{group}-{variant}-{case['id']}"
                doc = submission(svc.create_world(world, world, "世界", "audit-program"), inp)
                c = svc.submit(world, doc, "audit-program")
                target = output / group / variant / case["id"]
                write(target / "source-input.json", inp)
                write(target / "submission.json", doc)
                write(target / "candidate.json", c)
                assert c["report"]["consistency"]["state"] not in {"incomplete", "invalid_range"}
                for i, result in enumerate(c["report"]["questions"]):
                    q = inp["questions"][i]
                    ref = reference(inp, q)
                    single = dict(inp, questions=[q])
                    smt = execute(
                        single, limits(inp["bounds"]["objects"]), {}, comparison_route="smt"
                    )
                    write(target / f"q{i}-source.json", ref)
                    write(target / f"q{i}-smt.json", smt)
                    expected_outcome = expected[case["id"], q["id"]]
                    assert ref["outcome"] == smt.get("outcome") == expected_outcome
                    outcome = dict(expected_outcome)
                    if (
                        not inp["world"]["scene"]
                        and outcome["status"] == "no_models"
                        and q["mode"] != "necessary"
                    ):
                        outcome["answer"] = False
                    if q["mode"] == "consistent" and outcome["answer"] is False:
                        outcome["status"] = "no_models"
                    assert signature(result) == dict(
                        state=outcome["status"],
                        answer=outcome["answer"],
                        satisfiable=outcome["satisfiable"],
                    )
                    if result["solver_evidence"]:
                        assert result["solver_evidence"]["outcome"] == expected_outcome
                    key = (group, case["id"], q["id"])
                    if variant == "original":
                        signatures[key] = signature(result)
                        counts[group + "_" + topic] += 1
                    else:
                        assert signature(result) == signatures[key]
                    rows.append(
                        dict(
                            group=group,
                            topic=topic,
                            variant=variant,
                            case=case["id"],
                            question=q["id"],
                            signature=signature(result),
                            source_match=True,
                            smt_match=True,
                            alpha_changed=False,
                        )
                    )
                if c["report"]["eligible"]:
                    svc.accept(world, c["id"], "audit-program")
                print(
                    f"{group}/{variant}/{topic}: {case['id']} ({len(inp['questions'])})", flush=True
                )
    lifecycle_result = lifecycle(svc, output / "lifecycle")
    assert len(signatures) == 52 and len(rows) == 104
    assert all(file_hash(ROOT / p) == h for p, h in {**hashes, **frozen}.items())
    write(output / "frozen-hashes.json", frozen)
    summary = dict(
        passed=True,
        counts=dict(counts),
        alpha_questions=len(signatures),
        alpha_changes=0,
        rows=rows,
        lifecycle=lifecycle_result,
        provenance="program audit; no owner experience or language model calls",
    )
    write(output / "summary.json", summary)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    summary = run(args.output)
    print(json.dumps({k: v for k, v in summary.items() if k != "rows"}, ensure_ascii=False))
