"""Recheck quotation identity and provenance independently of Boolean witnesses."""

from __future__ import annotations

import hashlib
import json

from pcw.formal.common import digest
from pcw.formal.reference.semantics import quotation_registry
from pcw.models import Question, QuotationBinding


def bindings(world):
    if not world.quotations:
        return []
    # Read the author entries directly: do not reuse compiler metadata.
    entries = []
    for entry in world.snapshot.entries:
        item = entry.item
        if item.kind in {"scene", "requirement"}:
            continue
        data = item.model_dump(exclude={"source"})
        if item.kind == "quotation":
            data["name"] = data.pop("object")
        entries.append(data)
    registry = quotation_registry({"world": {"entries": entries}})
    by_object = {e.item.object: e for e in world.quotations}
    return [
        QuotationBinding(
            entry=by_object[r["object"]].id,
            object=r["object"],
            object_ref=world.objects[r["object"]].id,
            type=r["type"],
            symbol=r["symbol"],
            args=r["args"],
            positive=r["positive"],
            source_path=by_object[r["object"]].source_path + ".expr",
            source_text=by_object[r["object"]].source_text,
            source_span=by_object[r["object"]].item.source,
        )
        for r in registry
    ]


def verify_result(world, result, question, limits):
    from pcw.logic.history import checked_input, evidence

    if (
        result.question != question
        or result.limits != limits
        or result.profile != world.profile
        or result.quotation_bindings != bindings(world)
    ):
        return False
    bundle = result.solver_evidence
    # An optional unfinished question cannot justify a Boolean verdict.
    if result.state in {"incomplete", "invalid_range"}:
        return result.answer is None and result.satisfiable is None
    inp, sources = checked_input(world, question, limits)
    registry = quotation_registry(inp)
    if (
        bundle["request"]
        != dict(input=inp, sources=sources, limits=limits.model_dump(), route="idp")
        or bundle["input_sha256"] != digest(inp)
        or bundle["status"] != "complete"
        or bundle["quotation_bindings_checked"] != registry
    ):
        return False
    artifacts, hashes = bundle["artifacts"], bundle["artifact_hashes"]
    if set(artifacts) != set(hashes) or any(
        hashlib.sha256(text.encode()).hexdigest() != hashes[name]
        for name, text in artifacts.items()
    ):
        return False
    if json.loads(artifacts["quotations.json"]) != registry:
        return False
    records = bundle["subchecks"]
    if not records or json.loads(artifacts["subchecks.json"]) != records:
        return False
    for record in records:
        mapping = json.loads(artifacts[record["directory"] + "/source-map.json"])
        if mapping["quotations"] != registry:
            return False
    for role in ("witness", "base_witness", "counterexample"):
        if getattr(result, role) != evidence(world, bundle.get(role)):
            return False
        if bundle.get(role) is not None and json.loads(artifacts[role + ".json"]) != bundle[role]:
            return False
    outcome = bundle["outcome"]
    state, answer = outcome["status"], outcome["answer"]
    if question.mode == "consistent" and answer is False:
        state = "no_models"
    if not world.dynamic and state == "no_models" and question.mode != "necessary":
        answer = False
    return (result.state, result.answer, result.satisfiable, result.exhausted) == (
        state,
        answer,
        outcome["satisfiable"],
        bundle["exclusion"],
    )


def verify_report(world, submission, report):
    try:
        checks = submission.checks
        if len(report.questions) != len(checks.questions) or len(report.requirements) != len(
            world.requirements
        ):
            return False
        results = [
            (report.consistency, Question(name="候选整体相容性", mode="consistent"), checks.limits)
        ]
        results.extend(
            zip(
                report.questions,
                checks.questions,
                [checks.limits] * len(checks.questions),
                strict=True,
            )
        )
        for saved, entry in zip(report.requirements, world.requirements, strict=True):
            item = entry.item
            if (saved.entry, saved.name, saved.required, saved.expect) != (
                entry.id,
                item.name,
                item.required,
                item.expect,
            ):
                return False
            results.append((saved.result, item.question, item.limits))
        return all(verify_result(world, *args) for args in results)
    except (KeyError, TypeError, ValueError, AttributeError):
        return False
