"""Declare integer/module challenges before actual backend execution; retain earlier 99 questions."""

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


def function(name="Stock", types=()):
    return dict(
        kind="function",
        name=name,
        parameters=[dict(name=f"p{i}", type=t) for i, t in enumerate(types)],
        returns="integer",
        unit="portion",
        temporal="base",
    )


def law(name, expr, at="initial"):
    return dict(kind="constraint", name=name, expr=expr, at=at)


def action(
    name="tick",
    modifies=("Stock()",),
    outcomes=("after(Stock()) = Stock() - 3",),
    requires="true",
    parameters=(),
):
    return dict(
        kind="action",
        name=name,
        parameters=list(parameters),
        modifies=list(modifies),
        outcomes=list(outcomes),
        requires=requires,
    )


def module(name, entries, exports=(), imports=(), version="1"):
    return dict(
        name=name, version=version, entries=entries, exports=list(exports), imports=list(imports)
    )


def build(output):
    shutil.copytree(ROOT / "benchmarks/backend-automatic/belief-challenges", output)
    suite, expected = read(output / "suite.json"), read(output / "expectations.json")

    def add(name, entries, checks, *, bounds=None, dynamic=None, modules=None):
        features = ["finite-static"] + (
            ["versioned-modules"] if modules else ["local-integers", "discrete-actions"]
        )
        inp = dict(
            format="pcw-backend-input-v1",
            case=name,
            features=features,
            world=dict(entries=entries, scene=dynamic, modules=modules or []),
            bounds=dict(objects=bounds or {}),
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
                        if q["mode"] in {"consistent", "trace_valid"}
                        else True,
                        diagnostic=("empty_history_context" if dynamic else "empty_context")
                        if value is None
                        else None,
                    ),
                    rationale="Integer/module expectation authored before backend execution; not external blind evaluation.",
                )
            )

    huge = 10**30
    add(
        "integer-large",
        [function(), law("initial", f"Stock() = {huge}"), action()],
        [
            (question("exact", "necessary", f"Stock() = {huge - 3}", step=1), True),
            (question("not-wrapped", "possible", "Stock() < 0", step=1), False),
            (question("initial", "necessary", f"Stock() >= {huge}", step=0), True),
        ],
        dynamic=scene(["tick"]),
    )
    add(
        "integer-negative",
        [function(), law("initial", "Stock() = -2"), action()],
        [
            (question("negative", "necessary", "Stock() = -5", step=1), True),
            (question("no-nonnegative-law", "consistent"), True),
            (question("subtraction", "necessary", "Stock() - (-3) = 1", step=0), True),
        ],
        dynamic=scene(["tick"]),
    )
    add(
        "integer-unbounded",
        [function()],
        [
            (question("large", "possible", f"Stock() > {huge}", step=0), True),
            (question("negative", "possible", f"Stock() < {-huge}", step=0), True),
            (question("not-default-zero", "necessary", "Stock() = 0", step=0), False),
            (question("no-action", "necessary", "Stock() = 0", step=1), None),
        ],
        dynamic=scene([]),
    )
    add(
        "integer-release",
        [function(), law("initial", "Stock() = 10"), action(outcomes=("true",))],
        [
            (question("large-after", "possible", f"Stock() > {huge}", step=1), True),
            (question("can-stay", "possible", "Stock() = 10", step=1), True),
            (question("not-frozen", "necessary", "Stock() = 10", step=1), False),
        ],
        dynamic=scene(["tick"]),
    )
    add(
        "integer-readonly",
        [function(), law("initial", "Stock() = 10"), action(modifies=())],
        [
            (question("initial", "consistent"), True),
            (question("blocked", "trace_valid", trace=[dict(action="tick", args=[])]), False),
            (question("no-vacuity", "necessary", "Stock() = 7", step=1), None),
        ],
        dynamic=scene(["tick"]),
    )
    add(
        "integer-correlated-branches",
        [
            function(),
            relation("Flag", temporal="base"),
            law("initial", "Stock() = 0 and not Flag()"),
            action(
                modifies=("Stock()", "Flag()"),
                outcomes=(
                    "after(Stock()) = 1 and after(Flag())",
                    "after(Stock()) = 2 and not after(Flag())",
                ),
            ),
        ],
        [
            (question("first", "possible", "Stock() = 1 and Flag()", step=1), True),
            (question("second", "possible", "Stock() = 2 and not Flag()", step=1), True),
            (question("not-mixed", "possible", "Stock() = 1 and not Flag()", step=1), False),
        ],
        dynamic=scene(["tick"]),
    )
    domain = [
        dict(kind="type", name="T"),
        dict(kind="object", name="a", type="T"),
        dict(kind="object", name="b", type="T"),
        dict(
            kind="table", name="domain", symbol="T", rows=[["a"], ["b"]], complete=True, at="static"
        ),
    ]
    add(
        "integer-local-frame",
        domain
        + [
            function(types=["T"]),
            law("initial", "Stock(a) = 10 and Stock(b) = 20"),
            action(
                modifies=("Stock(x)",),
                outcomes=("after(Stock(x)) = Stock(x) - 3",),
                parameters=[dict(name="x", type="T")],
            ),
        ],
        [
            (
                question(
                    "a-update",
                    "trace_valid",
                    trace=[dict(action="tick", args=["a"])],
                    given=[dict(at="final", expr="Stock(a) = 7 and Stock(b) = 20")],
                ),
                True,
            ),
            (
                question(
                    "b-update",
                    "trace_valid",
                    trace=[dict(action="tick", args=["b"])],
                    given=[dict(at="final", expr="Stock(a) = 10 and Stock(b) = 17")],
                ),
                True,
            ),
            (question("no-two", "possible", "Stock(a) = 7 and Stock(b) = 17", step=1), False),
        ],
        bounds={"T": 2},
        dynamic=scene(["tick"]),
    )
    add(
        "integer-quantified",
        domain
        + [
            function(types=["T"]),
            law("interval", "forall x: T . (Stock(x) >= -1 and Stock(x) <= 1)"),
            law("different", "Stock(a) != Stock(b)"),
        ],
        [
            (question("ordered", "possible", "Stock(a) < Stock(b)", step=0), True),
            (question("reverse", "possible", "Stock(a) > Stock(b)", step=0), True),
            (question("some-zero", "necessary", "exists x: T . (Stock(x) = 0)", step=0), False),
            (question("one-zero", "possible", "exists_one x: T . (Stock(x) = 0)", step=0), True),
        ],
        bounds={"T": 2},
        dynamic=scene([]),
    )
    add(
        "integer-empty-domain",
        [dict(kind="type", name="T"), function(types=["T"])],
        [
            (question("all", "necessary", "forall x: T . (Stock(x) > 0)", step=0), True),
            (question("none", "possible", "exists x: T . (Stock(x) > 0)", step=0), False),
        ],
        bounds={"T": 0},
        dynamic=scene([]),
    )

    shared = module("S", [dict(kind="type", name="T"), relation("R", ["T"])], exports=["T", "R"])
    imp = [dict(module="S", version="1")]
    left = module(
        "L",
        [dict(kind="object", name="a", type="S::T"), law("left", "S::R(a)", "static")],
        exports=["a"],
        imports=imp,
    )
    right = module(
        "M",
        [dict(kind="object", name="a", type="S::T"), law("right", "not S::R(a)", "static")],
        exports=["a"],
        imports=imp,
    )
    add(
        "modules-distinct-objects",
        [],
        [
            (question("consistent", "consistent"), True),
            (question("distinct", "necessary", "L::a != M::a"), True),
            (question("opposite", "necessary", "S::R(L::a) and not S::R(M::a)"), True),
        ],
        bounds={"S::T": 2},
        modules=[shared, left, right],
    )
    raw = read(SUITE / "inputs/modules-red.json")
    private = module(
        "Unused",
        [law("private-law", "not 共享::居所(共享::阿岚, 共享::红室)", "static")],
        imports=[dict(module="共享", version="1")],
    )
    add(
        "modules-private-constraint",
        [],
        [
            (question("conflict", "consistent"), False),
            (question("no-vacuity", "necessary", "共享::居所(共享::阿岚, 共享::红室)"), None),
        ],
        bounds=raw["bounds"]["objects"],
        modules=raw["world"]["modules"] + [private],
    )
    renamed = copy.deepcopy(raw["world"]["modules"])
    for m in renamed:
        m["version"] = "2"
        for i in m["imports"]:
            i["version"] = "2"
    add(
        "modules-pinned-version",
        [],
        [
            (question("valid", "consistent"), True),
            (question("shared-fact", "necessary", "共享::居所(共享::阿岚, 共享::红室)"), True),
        ],
        bounds=raw["bounds"]["objects"],
        modules=renamed,
    )
    scoped = module(
        "Scope",
        domain + [relation("R", ["T"]), law("body", "forall a: T . (R(a))", "static")],
        exports=["T", "a", "b", "R"],
    )
    add(
        "modules-lexical-scope",
        [],
        [
            (question("object", "necessary", "Scope::R(Scope::a)"), True),
            (question("quantifier", "necessary", "forall a: Scope::T . (Scope::R(a))"), True),
            (question("distinct", "necessary", "Scope::a != Scope::b"), True),
        ],
        bounds={"Scope::T": 2},
        modules=[scoped],
    )
    write(output / "expectations.json", expected)
    suite["expectations_sha256"] = digest(expected)
    write(output / "suite.json", suite)
    load_suite(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    build(parser.parse_args().output)
