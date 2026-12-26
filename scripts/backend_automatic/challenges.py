"""Additional authored combinations, kept separate from the frozen 83-question score."""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "src")]

from backend_calibration.common import SUITE, digest, file_hash, write  # noqa: E402
from check_backend_contract import load_suite  # noqa: E402


def relation(name, types=(), temporal="static"):
    return dict(
        kind="relation",
        name=name,
        parameters=[dict(name=f"arg{i}", type=t) for i, t in enumerate(types)],
        temporal=temporal,
    )


def question(name, mode, expr=None, *, step=None, within=None, trace=None, given=None):
    return dict(
        id=name,
        mode=mode,
        expr=expr,
        given=given or [],
        at_step=step,
        within_steps=within,
        trace=trace,
    )


def scene(actions):
    return dict(
        step="one-ground-action",
        frame="unmodified-base-locations-persist",
        domain="fixed-within-history",
        actions=actions,
        actions_complete=True,
    )


def build(output: Path):
    output.mkdir(parents=True, exist_ok=False)
    cases, expectations = [], []

    def add(name, entries, bounds, checks, dynamic=None):
        inp = dict(
            format="pcw-backend-input-v1",
            case=name,
            features=["finite-static", "discrete-actions"] if dynamic else ["finite-static"],
            world=dict(entries=entries, scene=dynamic, modules=[]),
            bounds=dict(objects=bounds),
            questions=[q for q, _ in checks],
        )
        write(output / f"inputs/{name}.json", inp)
        cases.append(
            dict(
                id=name,
                title=name,
                group="core",
                input=f"inputs/{name}.json",
                input_sha256=digest(inp),
            )
        )
        for q, value in checks:
            no_models = value is None
            outcome = dict(
                status="no_models" if no_models else "answered",
                answer=value,
                satisfiable=False
                if no_models
                else value
                if q["mode"] in {"consistent", "trace_valid"}
                else True,
                diagnostic=("empty_history_context" if dynamic else "empty_context")
                if no_models
                else None,
            )
            expectations.append(
                dict(
                    case=name,
                    question=q["id"],
                    outcome=outcome,
                    rationale="Separately authored Boolean/domain/transition combination; expected before backend execution.",
                )
            )

    add(
        "empty-type",
        [dict(kind="type", name="T"), relation("R", ["T"])],
        {"T": 0},
        [
            (question("initial", "consistent"), True),
            (question("exists", "possible", "exists x: T . (R(x))"), False),
            (question("forall", "necessary", "forall x: T . (R(x))"), True),
        ],
    )
    add(
        "nullary",
        [relation("v0")],
        {},
        [
            (question("yes", "possible", "v0()"), True),
            (question("no", "possible", "not v0()"), True),
            (question("not-forced", "necessary", "v0()"), False),
        ],
    )
    declarations = [
        dict(kind="type", name="D0"),
        dict(kind="object", name="o0", type="D0"),
        dict(kind="object", name="o1", type="D0"),
        relation("q0", ["D0"]),
    ]
    table = dict(
        kind="table", name="truth table", symbol="q0", rows=[["o0"]], complete=True, at="static"
    )
    add(
        "private-name-collision",
        list(reversed([*declarations, table])),
        {"D0": 2},
        [
            (question("count", "necessary", "exists_one q0: D0 . (q0(q0))"), True),
            (question("shadow", "necessary", "forall x: D0 . (exists x: D0 . (q0(x)))"), True),
            (question("second", "possible", "q0(o1)"), False),
        ],
    )
    add(
        "partial-table",
        [*declarations, {**table, "complete": False}],
        {"D0": 2},
        [
            (question("first", "necessary", "q0(o0)"), True),
            (question("second-yes", "possible", "q0(o1)"), True),
            (question("second-no", "possible", "not q0(o1)"), True),
        ],
    )
    add(
        "transition-toggle",
        [
            relation("r0"),
            relation("v0", temporal="base"),
            dict(kind="fact", name="static switch", expr="r0()", at="static"),
            dict(kind="fact", name="initial off", expr="not v0()", at="initial"),
            dict(
                kind="constraint",
                name="each transition toggles",
                expr="after(v0()) iff not v0()",
                at="each_transition",
            ),
            dict(
                kind="action",
                name="D0",
                parameters=[],
                requires="r0()",
                modifies=["v0()"],
                outcomes=["true"],
            ),
        ],
        {},
        [
            (question("one", "necessary", "v0()", step=1), True),
            (question("two", "necessary", "not v0()", step=2), True),
            (question("three", "trace_valid", trace=[dict(action="D0", args=[])] * 3), True),
        ],
        scene(["D0"]),
    )
    add(
        "no-actions",
        [
            relation("Flag", temporal="base"),
            dict(kind="fact", name="off", expr="not Flag()", at="initial"),
        ],
        {},
        [
            (question("initial", "consistent"), True),
            (question("never", "reachable", "Flag()", within=3), False),
            (question("no-step", "necessary", "Flag()", step=1), None),
        ],
        scene([]),
    )
    add(
        "no-action-instances",
        [
            dict(kind="type", name="T"),
            relation("Flag", temporal="base"),
            dict(
                kind="action",
                name="Move",
                parameters=[dict(name="x", type="T")],
                requires="true",
                modifies=["Flag()"],
                outcomes=["after(Flag())"],
            ),
        ],
        {"T": 0},
        [
            (question("initial", "consistent"), True),
            (question("can-start-on", "possible", "Flag()", step=0), True),
            (question("no-step", "necessary", "Flag()", step=1), None),
        ],
        scene(["Move"]),
    )
    add(
        "bound-below-declarations",
        declarations,
        {"D0": 1},
        [
            (question("empty", "consistent"), False),
            (question("no-necessity", "necessary", "q0(o0)"), None),
            (question("no-possibility", "possible", "q0(o0)"), None),
        ],
    )
    add(
        "two-complete-tables",
        [
            *declarations,
            dict(
                kind="table",
                name="first extent",
                symbol="D0",
                rows=[["o0"], ["o1"]],
                complete=True,
                at="static",
            ),
            dict(
                kind="table",
                name="second extent",
                symbol="D0",
                rows=[["o0"]],
                complete=True,
                at="static",
            ),
        ],
        {"D0": 2},
        [
            (question("empty", "consistent"), False),
            (question("no-necessity", "necessary", "q0(o0)"), None),
            (question("no-possibility", "possible", "q0(o0)"), None),
        ],
    )
    # Deliberately reuse a calibration case ID for a completely unrelated world.
    add(
        "heir-bella",
        [relation("Light")],
        {},
        [
            (
                question(
                    "assumption",
                    "possible",
                    "Light()",
                    given=[dict(at="static", expr="not Light()")],
                ),
                False,
            ),
            (question("independent", "possible", "Light()"), True),
            (question("not-forced", "necessary", "Light()"), False),
        ],
    )
    expected = dict(
        format="pcw-backend-expectations-v1",
        provenance="design-expectations-not-measurements",
        items=expectations,
    )
    write(output / "expectations.json", expected)
    shutil.copy2(SUITE / "SEMANTICS.md", output / "SEMANTICS.md")
    write(
        output / "suite.json",
        dict(
            format="pcw-backend-suite-v1",
            status="prepared-not-run",
            semantics="SEMANTICS.md",
            semantics_sha256=file_hash(output / "SEMANTICS.md"),
            expectations="expectations.json",
            expectations_sha256=digest(expected),
            cases=cases,
            comparisons=[],
        ),
    )
    load_suite(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    build(parser.parse_args().output)
