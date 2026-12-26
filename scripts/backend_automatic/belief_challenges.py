"""Predeclare quotation/order combinations, retaining earlier challenge inputs unchanged."""

from __future__ import annotations

import argparse
import copy
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "src")]

from backend_calibration.common import digest, read, write  # noqa: E402
from check_backend_contract import load_suite  # noqa: E402

from backend_automatic.challenges import question, relation, scene  # noqa: E402


def constraint(name, expr, at="static"):
    return dict(kind="constraint", name=name, expr=expr, at=at)


def quoted_world():
    return [
        dict(kind="type", name="Statement"),
        *[dict(kind="object", name=n, type="Statement") for n in ("p", "n", "alias")],
        dict(
            kind="table",
            name="statements",
            symbol="Statement",
            rows=[["p"], ["n"], ["alias"]],
            complete=True,
            at="static",
        ),
        relation("P"),
        relation("Holds", ["Statement"]),
        dict(kind="quotation", name="p", expr="P()"),
        dict(kind="quotation", name="n", expr="not P()"),
        dict(kind="quotation", name="alias", expr="P()"),
    ]


def order_world():
    return [
        dict(kind="type", name="T"),
        *[dict(kind="object", name=n, type="T") for n in ("a", "b", "c")],
        dict(
            kind="table",
            name="domain",
            symbol="T",
            rows=[["a"], ["b"], ["c"]],
            complete=True,
            at="static",
        ),
        relation("Above", ["T", "T"]),
    ]


def build(output):
    shutil.copytree(ROOT / "benchmarks/backend-automatic/definition-challenges", output)
    suite, expected = read(output / "suite.json"), read(output / "expectations.json")

    def add(name, entries, bounds, checks, dynamic=None):
        features = ["finite-static"]
        if any(e["kind"] == "quotation" for e in entries):
            features.append("ground-quotations")
        if dynamic:
            features.append("discrete-actions")
        inp = dict(
            format="pcw-backend-input-v1",
            case=name,
            features=features,
            world=dict(entries=entries, scene=dynamic, modules=[]),
            bounds=dict(objects=bounds),
            questions=[q for q, _ in checks],
        )
        write(output / f"inputs/{name}.json", inp)
        suite["cases"].append(
            dict(
                id=name,
                title=name,
                group="extension",
                input=f"inputs/{name}.json",
                input_sha256=digest(inp),
            )
        )
        for q, value in checks:
            expected["items"].append(
                dict(
                    case=name,
                    question=q["id"],
                    outcome=dict(
                        status="no_models" if value is None else "answered",
                        answer=value,
                        satisfiable=False
                        if value is None
                        else value
                        if q["mode"] == "consistent"
                        else True,
                        diagnostic="empty_context" if value is None else None,
                    ),
                    rationale="Quotation/order expectation authored before backend execution; not blind evaluation.",
                )
            )

    add(
        "quotation-no-truth",
        quoted_world(),
        {"Statement": 3},
        [
            (question("true", "possible", "P()"), True),
            (question("false", "possible", "not P()"), True),
            (question("no-belief", "possible", "not Holds(p) and not Holds(n)"), True),
            (question("not-required", "necessary", "Holds(p)"), False),
        ],
    )
    add(
        "contradictory-beliefs",
        quoted_world() + [constraint("both", "Holds(p) and Holds(n)")],
        {"Statement": 3},
        [
            (question("allowed", "consistent"), True),
            (question("positive", "necessary", "Holds(p)"), True),
            (question("negative", "necessary", "Holds(n)"), True),
            (question("still-false", "possible", "not P()"), True),
        ],
    )
    add(
        "explicit-truth-bridge",
        quoted_world()
        + [
            constraint("believed", "Holds(p)"),
            constraint("bridge", "Holds(p) => P()"),
        ],
        {"Statement": 3},
        [
            (question("true", "necessary", "P()"), True),
            (question("false", "possible", "not P()"), False),
            (question("other-belief", "possible", "Holds(n)"), True),
        ],
    )
    entries = quoted_world() + [
        relation("Q"),
        constraint("world-rule", "P() => Q()"),
        constraint("believed", "Holds(p)"),
    ]
    next(e for e in entries if e["kind"] == "quotation" and e["name"] == "alias")["expr"] = "Q()"
    add(
        "no-logical-omniscience",
        entries,
        {"Statement": 3},
        [
            (question("no-consequence-belief", "possible", "not Holds(alias)"), True),
            (question("false-world", "possible", "not P() and not Q()"), True),
            (question("truth-no-belief", "possible", "Q() and not Holds(alias)"), True),
        ],
    )
    add(
        "quotation-object-identity",
        quoted_world() + [constraint("first", "Holds(p)")],
        {"Statement": 3},
        [
            (question("distinct", "necessary", "p != alias and p != n"), True),
            (question("no-copy", "possible", "not Holds(alias)"), True),
            (question("copy-possible", "possible", "Holds(alias)"), True),
        ],
    )
    renamed = copy.deepcopy(quoted_world())
    for e in renamed:
        if e.get("name") == "Holds":
            e["name"] = "相信"
    add(
        "belief-name-is-ordinary",
        renamed,
        {"Statement": 3},
        [
            (question("both", "possible", "相信(p) and 相信(n) and not P()"), True),
            (question("neither", "possible", "not 相信(p) and not 相信(n)"), True),
            (question("unknown", "necessary", "相信(p) or 相信(n)"), False),
        ],
    )
    for update in (False, True):
        entries = quoted_world()
        next(e for e in entries if e.get("name") == "Holds")["temporal"] = "base"
        entries += [
            constraint("initial", "not Holds(p)", "initial"),
            dict(
                kind="action",
                name="learn",
                parameters=[],
                requires="true",
                modifies=["Holds(p)"] if update else [],
                outcomes=["after(Holds(p))"] if update else ["true"],
            ),
        ]
        add(
            "belief-explicit-update" if update else "belief-persists",
            entries,
            {"Statement": 3},
            [
                (question("initial", "necessary", "not Holds(p)", step=0), True),
                (
                    question("next", "necessary", "Holds(p)" if update else "not Holds(p)", step=1),
                    True,
                ),
                (question("reality-independent", "possible", "not P()", step=1), True),
            ],
            scene(["learn"]),
        )

    transitive = constraint(
        "transitive",
        "forall x: T . (forall y: T . (forall z: T . ((Above(x, y) and Above(y, z)) => Above(x, z))))",
    )
    irreflexive = constraint("irreflexive", "forall x: T . (not Above(x, x))")
    chain = constraint("chain", "Above(a, b) and Above(b, c)")
    add(
        "order-name-no-rules",
        order_world(),
        {"T": 3},
        [
            (question("reflexive-possible", "possible", "Above(a, a)"), True),
            (question("cycle-possible", "possible", "Above(a, b) and Above(b, a)"), True),
            (
                question(
                    "no-automatic-closure",
                    "possible",
                    "Above(a, b) and Above(b, c) and not Above(a, c)",
                ),
                True,
            ),
        ],
    )
    add(
        "order-partial",
        order_world() + [transitive, irreflexive, constraint("edge", "Above(a, b)")],
        {"T": 3},
        [
            (question("incomparable", "possible", "not Above(a, c) and not Above(c, a)"), True),
            (question("comparable", "possible", "Above(c, a)"), True),
            (question("not-forced", "necessary", "not Above(a, c) and not Above(c, a)"), False),
            (question("no-reverse", "possible", "Above(b, a)"), False),
        ],
    )
    add(
        "order-cycle-rejected",
        order_world() + [transitive, irreflexive, chain, constraint("cycle", "Above(c, a)")],
        {"T": 3},
        [
            (question("inconsistent", "consistent"), False),
            (question("no-vacuity", "necessary", "Above(a, c)"), None),
        ],
    )
    add(
        "order-transitivity-removed",
        order_world() + [irreflexive, chain],
        {"T": 3},
        [
            (question("no-closure", "possible", "not Above(a, c)"), True),
            (question("closure-possible", "possible", "Above(a, c)"), True),
            (question("not-entailed", "necessary", "Above(a, c)"), False),
        ],
    )
    write(output / "expectations.json", expected)
    suite["expectations_sha256"] = digest(expected)
    write(output / "suite.json", suite)
    load_suite(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    build(parser.parse_args().output)
