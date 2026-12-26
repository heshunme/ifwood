"""Predeclare supplemental definition checks; retain the previous 30 combinations separately."""

from __future__ import annotations

import argparse
import copy
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "src")]

from backend_calibration.common import SUITE, digest, read, write  # noqa: E402
from check_backend_contract import load_suite  # noqa: E402

from backend_automatic.challenges import question, relation, scene  # noqa: E402


def definition(name, expr, *, types=(), temporal="static", equivalence=False):
    return dict(
        kind="definition",
        name=name,
        parameters=[dict(name=n, type=t) for n, t in types],
        temporal=temporal,
        semantics="equivalence" if equivalence else "least-positive-fixed-point",
        **({"expr": expr} if equivalence else {"rules": expr}),
    )


def domain():
    return [
        dict(kind="type", name="T"),
        dict(kind="object", name="a", type="T"),
        dict(kind="object", name="b", type="T"),
        dict(
            kind="table", name="domain", symbol="T", rows=[["a"], ["b"]], complete=True, at="static"
        ),
    ]


def build(output):
    shutil.copytree(ROOT / "benchmarks/backend-automatic/challenges", output)
    suite, expected = read(output / "suite.json"), read(output / "expectations.json")

    def add(name, entries, bounds, checks, dynamic=None):
        inp = dict(
            format="pcw-backend-input-v1",
            case=name,
            features=["finite-static", "positive-recursion"]
            + (["discrete-actions", "derived-state"] if dynamic else []),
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
                        status="answered",
                        answer=value,
                        satisfiable=value if q["mode"] in {"consistent", "trace_valid"} else True,
                        diagnostic=None,
                    ),
                    rationale="Supplemental definition expectation authored before backend execution; not blind evaluation.",
                )
            )

    add(
        "self-support",
        [definition("D", ["D()"])],
        {},
        [
            (question("context", "consistent"), True),
            (question("no-self-proof", "possible", "D()"), False),
            (question("empty", "necessary", "not D()"), True),
        ],
    )
    for seeded in (False, True):
        entries = domain() + [
            relation("Seed", ["T"]),
            dict(
                kind="table",
                name="seeds",
                symbol="Seed",
                rows=[["a"]] if seeded else [],
                complete=True,
                at="static",
            ),
            definition("A", ["Seed(x)", "B(x)"], types=[("x", "T")]),
            definition("B", ["A(x)"], types=[("x", "T")]),
        ]
        add(
            "mutual-seeded" if seeded else "mutual-empty",
            entries,
            {"T": 2},
            [
                (question("a", "necessary", "B(a)" if seeded else "not B(a)"), True),
                (question("b", "possible", "B(b)"), False),
                (question("same", "necessary", "forall x: T . (A(x) iff B(x))"), True),
            ],
        )

    inp = copy.deepcopy(read(SUITE / "inputs/ancestor-chain.json"))
    for e in inp["world"]["entries"]:
        if e["kind"] == "table" and e["symbol"] == "亲子":
            e["rows"] = [["甲", "乙"], ["乙", "甲"]]
    add(
        "supported-cycle",
        inp["world"]["entries"],
        inp["bounds"]["objects"],
        [
            (question("cycle-a", "necessary", "祖先(甲, 甲)"), True),
            (question("cycle-b", "necessary", "祖先(乙, 乙)"), True),
            (question("isolated", "possible", "祖先(丁, 丁)"), False),
        ],
    )

    add(
        "four-rounds-two-objects",
        domain()
        + [
            definition(
                "R",
                [
                    "x = a and y = a",
                    "x = a and y = b and R(a, a)",
                    "x = b and y = a and R(a, b)",
                    "x = b and y = b and R(b, a)",
                ],
                types=[("x", "T"), ("y", "T")],
            )
        ],
        {"T": 2},
        [
            (question("last", "necessary", "R(b, b)"), True),
            (question("all", "necessary", "forall x: T . (forall y: T . (R(x, y)))"), True),
            (question("context", "consistent"), True),
        ],
    )
    add(
        "empty-definition-domain",
        [
            dict(kind="type", name="T"),
            definition("D", ["true"], types=[("x", "T")]),
            definition("E", "not exists x: T . (D(x))", equivalence=True),
        ],
        {"T": 0},
        [
            (question("none", "possible", "exists x: T . (D(x))"), False),
            (question("all", "necessary", "forall x: T . (D(x))"), True),
            (question("dependent", "necessary", "E()"), True),
        ],
    )
    add(
        "derived-toggle",
        [
            relation("On", temporal="base"),
            definition("Idle", "not Active()", temporal="derived-state", equivalence=True),
            definition("Active", "On()", temporal="derived-state", equivalence=True),
            dict(kind="constraint", name="initial", at="initial", expr="not On()"),
            dict(
                kind="action",
                name="flip",
                parameters=[],
                requires="true",
                modifies=["On()"],
                outcomes=["after(On()) iff not On()"],
            ),
        ],
        {},
        [
            (question("initial", "necessary", "Idle()", step=0), True),
            (question("on", "necessary", "Active()", step=1), True),
            (question("off", "necessary", "Idle()", step=2), True),
            (question("cannot-persist", "possible", "Active()", step=2), False),
        ],
        scene(["flip"]),
    )
    add(
        "derived-recursive-cut",
        domain()
        + [
            relation("Edge", ["T", "T"], "base"),
            dict(
                kind="table",
                name="edges",
                symbol="Edge",
                rows=[["a", "b"]],
                complete=True,
                at="initial",
            ),
            definition(
                "Reach",
                ["Edge(x, y)", "exists z: T . (Edge(x, z) and Reach(z, y))"],
                types=[("x", "T"), ("y", "T")],
                temporal="derived-state",
            ),
            dict(
                kind="action",
                name="cut",
                parameters=[],
                requires="Edge(a, b)",
                modifies=["Edge(a, b)"],
                outcomes=["not after(Edge(a, b))"],
            ),
        ],
        {"T": 2},
        [
            (question("initial", "necessary", "Reach(a, b)", step=0), True),
            (question("cut", "necessary", "not Reach(a, b)", step=1), True),
            (question("no-self", "possible", "Reach(a, a)", step=1), False),
        ],
        scene(["cut"]),
    )
    add(
        "stratified-definitions",
        [
            definition("C", ["B()", "C()"]),
            relation("Seed"),
            definition("B", "not A()", equivalence=True),
            definition("A", ["Seed()"]),
        ],
        {},
        [
            (question("complement", "necessary", "C() iff not A()"), True),
            (question("seed-possible", "possible", "A()"), True),
            (question("absence-possible", "possible", "C()"), True),
        ],
    )
    add(
        "no-defining-rules",
        [definition("D", [])],
        {},
        [
            (question("context", "consistent"), True),
            (question("no-value", "possible", "D()"), False),
            (question("empty", "necessary", "not D()"), True),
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
