"""Canonical JSON and finite scope operations shared by the solver adapter."""

import hashlib
import itertools
import json
from pathlib import Path


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def digest(data):
    return hashlib.sha256(
        json.dumps(
            data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode()
    ).hexdigest()


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def domain_options(inp):
    entries = inp["world"]["entries"]
    types = [e["name"] for e in entries if e["kind"] == "type"]
    options = []
    for typ in types:
        named = [e["name"] for e in entries if e["kind"] == "object" and e["type"] == typ]
        complete = next(
            (e for e in entries if e["kind"] == "table" and e["symbol"] == typ and e["complete"]),
            None,
        )
        if complete:
            extent = [row[0] for row in complete["rows"]]
            values = [extent] if set(named) <= set(extent) else []
        else:
            values = [
                named + [f"@{typ}-anonymous{i}" for i in range(n - len(named))]
                for n in range(len(named), inp["bounds"]["objects"][typ] + 1)
            ]
        options.append([v for v in values if len(v) <= inp["bounds"]["objects"][typ]])
    for extent in itertools.product(*options):
        yield dict(zip(types, extent, strict=True))


def lengths(q):
    if q["trace"] is not None:
        return [len(q["trace"])]
    if q["at_step"] is not None:
        return [q["at_step"]]
    if q["within_steps"] is not None:
        return list(range(q["within_steps"] + 1))
    return [0]


def predicates(inp):
    return [
        e for e in inp["world"]["entries"] if e["kind"] in {"relation", "definition", "function"}
    ]


def tuples(pred, domains):
    return list(itertools.product(*(domains[p["type"]] for p in pred["parameters"])))


def slots(inp, domains, steps):
    result = []
    for pred in predicates(inp):
        times = [None] if pred["temporal"] == "static" else range(steps + 1)
        for time in times:
            result.extend((pred["name"], args, time) for args in tuples(pred, domains))
    return result


def answer(mode, base_exists, matching_exists, dynamic):
    """matching means a target witness, or a counterexample for necessary."""
    if mode in {"consistent", "trace_valid"}:
        return dict(status="answered", answer=base_exists, satisfiable=base_exists, diagnostic=None)
    if not base_exists:
        return dict(
            status="no_models",
            answer=None,
            satisfiable=False,
            diagnostic="empty_history_context" if dynamic else "empty_context",
        )
    return dict(
        status="answered",
        answer=not matching_exists if mode == "necessary" else matching_exists,
        satisfiable=True,
        diagnostic=None,
    )
