"""File binding, finite domains and question scope shared by the experiment harness."""

from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path

from pcw.formal.common import answer as answer
from pcw.formal.common import domain_options as domain_options
from pcw.formal.common import lengths as lengths
from pcw.formal.common import predicates as predicates
from pcw.formal.common import slots as slots
from pcw.formal.common import tuples as tuples

ROOT = Path(__file__).resolve().parents[2]
SUITE = ROOT / "benchmarks/backend-contract-v1"
CATALOG = ROOT / "benchmarks/backend-calibration/manual-models.json"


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


def symbol_map(inp):
    """Rename declared symbols and binders, never the question IDs or prose labels."""
    names = set()
    for e in inp["world"]["entries"]:
        if e["kind"] in {"type", "object", "relation", "definition", "action", "function"}:
            names.add(e["name"])
        names.update(p["name"] for p in e.get("parameters", []))
        for expr in [e.get("expr", ""), *e.get("rules", [])]:
            names.update(re.findall(r"(?:exists_one|exists|forall)\s+(\w+)\s*:", expr))
    # Stable across before/after snapshots even when one formula removes a binder.
    return {name: "符号" + digest(name)[:16] for name in sorted(names)}


def renamed(inp, names):
    out = copy.deepcopy(inp)

    def expr(text):
        return re.sub(r"\w+", lambda m: names.get(m[0], m[0]), text)

    for e in out["world"]["entries"]:
        if e["kind"] in {"type", "object", "relation", "definition", "action", "function"}:
            e["name"] = names[e["name"]]
        for field in ("type", "symbol"):
            if field in e:
                e[field] = names[e[field]]
        for p in e.get("parameters", []):
            p["name"], p["type"] = names[p["name"]], names[p["type"]]
        for field in ("expr", "requires"):
            if field in e:
                e[field] = expr(e[field])
        for field in ("rules", "outcomes", "modifies"):
            if field in e:
                e[field] = [expr(s) for s in e[field]]
        if "rows" in e:
            e["rows"] = [[names[x] for x in row] for row in e["rows"]]
    if out["world"]["scene"]:
        out["world"]["scene"]["actions"] = [names[a] for a in out["world"]["scene"]["actions"]]
    out["bounds"]["objects"] = {names[k]: v for k, v in inp["bounds"]["objects"].items()}
    for q in out["questions"]:
        if q["expr"]:
            q["expr"] = expr(q["expr"])
        for obs in q["given"]:
            obs["expr"] = expr(obs["expr"])
        for action in q["trace"] or []:
            action["action"] = names[action["action"]]
            action["args"] = [names[a] for a in action["args"]]
    return out


def manual_config(inp):
    catalog = read(CATALOG)
    config = catalog["cases"][inp["case"]]
    original = read(SUITE / "inputs" / f"{inp['case']}.json")
    if digest(original) != config["input_sha256"]:
        raise ValueError("Manual model is bound to a different frozen input")
    names = {}
    if digest(inp) != digest(original):
        names = symbol_map(original)
        if inp != renamed(original, names):
            raise ValueError("Only the frozen input or its declared alpha transform is calibrated")

    def transform(value):
        if isinstance(value, str):
            return names.get(value, value)
        if isinstance(value, list):
            return [transform(x) for x in value]
        if isinstance(value, dict):
            return {k: transform(v) for k, v in value.items()}
        return value

    return transform(config["model"])
