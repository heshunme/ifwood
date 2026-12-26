"""The sole authoring path: read, submit/check, query, accept."""

from __future__ import annotations

from pathlib import Path

from pydantic import ValidationError

from pcw.logic.reasoning import check, verify
from pcw.logic.world import World
from pcw.models import (
    ENGINE,
    POLICY,
    Add,
    Checks,
    Entry,
    PCWError,
    Question,
    Remove,
    Replace,
    Report,
    RequirementResult,
    Snapshot,
    Submission,
    digest,
    identifier,
    new_id,
)
from pcw.repository.db import Repository


def validated(model, data):
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        error = exc.errors()[0]
        path = ".".join(str(part) for part in error["loc"]) or "$"
        raise PCWError("invalid_input", error["msg"], path) from exc


def binding(record: dict) -> str:
    return digest(
        {
            key: record[key]
            for key in (
                "world",
                "base",
                "base_hash",
                "snapshot",
                "submission",
                "submitted_by",
                "engine",
                "policy",
            )
        }
    )


def apply_changes(
    base: Snapshot, submission: Submission, actor: str, added_ids: list[str] | None = None
) -> Snapshot:
    if submission.scope != base.scope:
        raise PCWError("scope_mismatch", "当前切片只支持本世界的一个模块。", "scope")
    entries = {entry.id: entry for entry in base.entries}
    touched = set()
    ids = iter(added_ids) if added_ids is not None else None
    for i, change in enumerate(submission.changes):
        path = f"changes[{i}]"
        if isinstance(change, Add):
            ref = next(ids) if ids is not None else new_id("entry")
            if ref in entries:
                raise PCWError("duplicate_reference", "新增条目的引用重复。", path)
        else:
            ref = change.target
            if ref not in entries or ref in touched:
                raise PCWError(
                    "invalid_target",
                    "替换／删除须指向基准中的条目，且同批只能修改一次。",
                    path + ".target",
                )
            if isinstance(change, Replace) and entries[ref].item.kind != change.item.kind:
                raise PCWError(
                    "kind_changed",
                    "替换保持条目种类；改变种类请明确删除并新增。",
                    path + ".item.kind",
                )
        touched.add(ref)
        if isinstance(change, Remove):
            del entries[ref]
            continue
        span = change.item.source
        if span and not (0 <= span.start < span.end <= len(submission.source)):
            raise PCWError(
                "invalid_source", "来源区间须指向本次原文的非空片段。", path + ".item.source"
            )
        entries[ref] = Entry(
            id=ref,
            item=change.item,
            source_text=submission.source,
            source_path=path + ".item",
            submitted_by=actor,
        )
    dynamic = any(
        e.item.kind in {"action", "scene"}
        or e.item.kind == "relation"
        and e.item.temporal == "base"
        for e in entries.values()
    )
    return Snapshot(
        world=base.world,
        scope=base.scope,
        entries=list(entries.values()),
        profile=(
            "history-v1"
            if dynamic
            else "defined-static-v1"
            if any(e.item.kind == "definition" for e in entries.values())
            else "quoted-static-v1"
            if any(e.item.kind == "quotation" for e in entries.values())
            else "static-v1"
        ),
    )


def checked_report(world: World, submission: Submission, record_binding: str) -> Report:
    if submission.checks.profile != world.profile:
        raise PCWError("invalid_profile", f"本候选须使用 {world.profile}。", "checks.profile")
    world.check_limits(submission.checks.limits, "checks.limits")
    for i, question in enumerate(submission.checks.questions):
        world.question(question, f"checks.questions[{i}]")
    completed = {}
    reused = {}

    def checked(question, limits, path):
        # Only this report's exact question (including its label) and limits
        # may share a completed result. New submissions/acceptance replays
        # start fresh; an incomplete run never stands in for another check.
        key = digest(dict(question=question.model_dump(), limits=limits.model_dump()))
        if key in completed:
            origin, result = completed[key]
            reused[path] = origin
            return result.model_copy(deep=True)
        result = check(world, question, limits)
        if result.state in {"answered", "no_models"}:
            completed[key] = (path, result)
        return result

    consistency = checked(
        Question(name="候选整体相容性", mode="consistent"), submission.checks.limits, "consistency"
    )
    if consistency.answer is True and not verify(
        world, consistency.witness, consistency.question, consistency.limits
    ):
        raise PCWError("invalid_evidence", "相容性见证复核失败。")
    questions = [
        checked(q, submission.checks.limits, f"questions/{i}")
        for i, q in enumerate(submission.checks.questions)
    ]
    requirements = []
    blockers = []
    if consistency.answer is not True:
        blockers.append("整体相容性未取得合法见证：" + consistency.reason)
    for i, entry in enumerate(world.requirements):
        item = entry.item
        result = checked(item.question, item.limits, f"requirements/{i}/result")
        # A contradictory given-context never satisfies a persistent creative requirement.
        met = (
            result.answer == item.expect
            if result.state == "answered" and result.satisfiable is True
            else (False if result.state == "no_models" or result.satisfiable is False else None)
        )
        requirements.append(
            RequirementResult(
                entry=entry.id,
                name=item.name,
                required=item.required,
                expect=item.expect,
                met=met,
                result=result,
            )
        )
        if item.required and met is not True:
            blockers.append(
                f"必需要求“{item.name}”" + ("尚未完成。" if met is None else "不满足。")
            )
    return Report(
        consistency=consistency,
        questions=questions,
        requirements=requirements,
        eligible=not blockers,
        blockers=blockers,
        binding=record_binding,
        reused_checks=reused,
    )


class PCWService:
    def __init__(self, database: str | Path):
        self.repo = Repository(database)

    def create_world(self, world_id: str, name: str, scope: str, actor="python-local") -> dict:
        self._actor(actor)
        if not world_id.strip() or not name.strip():
            raise PCWError("invalid_input", "世界引用和名称不能为空。")
        try:
            identifier(scope)
        except ValueError as exc:
            raise PCWError("invalid_scope", str(exc), "scope") from exc
        self.repo.create_world(world_id, name, scope, actor)
        return self.read(world_id)

    @staticmethod
    def _actor(actor):
        if not isinstance(actor, str) or not actor.strip():
            raise PCWError("invalid_actor", "宿主须记录实际调用者。")

    def read(self, world_id: str, revision: str | None = None) -> dict:
        world = self.repo.world(world_id)
        record = self.repo.revision(revision or world["head"])
        if record["world"] != world_id:
            raise PCWError("world_mismatch", "版本不属于所选世界。")
        snapshot = validated(Snapshot, record["snapshot"])
        compiled = World(snapshot, for_display=True)
        return {
            **world,
            "revision": record["id"],
            "snapshot": snapshot.model_dump(),
            "view": compiled.view(),
            "profile": compiled.profile,
            "policy": POLICY,
            "complete_snapshot": True,
            "capabilities": [
                "static",
                "consistent",
                "possible",
                "necessary",
                "base-state",
                "actions",
                "trace_valid",
                "reachable",
                "definitions",
                "positive-recursion",
                "ground-quotations",
            ]
            + ([] if compiled.dynamic else ["witness"]),
            "limits_note": "对象上限与对应静态／动态预算须显式提供；完整名单是另一个世界条件。",
        }

    def submit(self, world_id: str, payload: dict, actor="python-local") -> dict:
        self._actor(actor)
        submission = validated(Submission, payload)
        current = self.repo.world(world_id)
        base_record = self.repo.revision(submission.base)
        if base_record["world"] != world_id:
            raise PCWError("world_mismatch", "基准版本不属于所选世界。", "base")
        if current["head"] != submission.base:
            raise PCWError("stale_base", "基准已过期；请重新读取世界。", "base")
        base = validated(Snapshot, base_record["snapshot"])
        snapshot = apply_changes(base, submission, actor)
        world = World(snapshot)
        record = {
            "id": new_id("candidate"),
            "world": world_id,
            "base": submission.base,
            "base_hash": base_record["hash"],
            "snapshot": snapshot.model_dump(),
            "submission": submission.model_dump(),
            "submitted_by": actor,
            "engine": ENGINE,
            "policy": POLICY,
        }
        report = checked_report(world, submission, binding(record))
        view = world.view()
        old_by_ref = {row["ref"]: row for row in World(base, for_display=True).view()}
        new_by_name = {row["name"]: row for row in view}
        changes_view = []
        for change in submission.changes:
            before = None if isinstance(change, Add) else old_by_ref[change.target]
            after = None if isinstance(change, Remove) else new_by_name[change.item.name]
            changes_view.append(
                {
                    "op": change.op,
                    "name": (after or before)["name"],
                    "before": before["meaning"] if before else None,
                    "after": after["meaning"] if after else None,
                }
            )
        record.update(report=report.model_dump(), view=view, changes_view=changes_view)
        return self.repo.save_candidate(record)

    def candidate(self, world_id: str, candidate: str | None = None) -> dict:
        record = self.repo.candidate(candidate or self.repo.latest_candidate(world_id))
        if record["world"] != world_id:
            raise PCWError("world_mismatch", "候选不属于所选世界。")
        return record

    def accept(self, world_id: str, candidate: str, actor="python-local") -> dict:
        self._actor(actor)
        self.candidate(world_id, candidate)

        def validate(record, base_doc):
            if record["engine"] != ENGINE or record["policy"] != POLICY:
                raise PCWError("outdated_check", "检查实现或接受策略已变化；请重新提交检查。")
            report = validated(Report, record["report"])
            if (
                report.binding != binding(record)
                or report.engine != ENGINE
                or report.policy != POLICY
            ):
                raise PCWError("evidence_changed", "候选与检查所绑定的内容、配置或策略不一致。")
            snapshot = validated(Snapshot, record["snapshot"])
            base = validated(Snapshot, base_doc)
            base_ids = {entry.id for entry in base.entries}
            added = [e.id for e in snapshot.entries if e.id not in base_ids]
            try:
                submission = validated(Submission, record["submission"])
                rebuilt = apply_changes(base, submission, record["submitted_by"], added)
            except (StopIteration, PCWError) as exc:
                raise PCWError("evidence_changed", "候选无法由已记录的整组修改重建。") from exc
            if digest(rebuilt) != digest(snapshot):
                raise PCWError("evidence_changed", "候选内容与整组修改不一致。")
            if (
                not report.eligible
                or report.consistency.answer is not True
                or any(r.required and r.met is not True for r in report.requirements)
            ):
                raise PCWError("not_eligible", "候选暂不可接纳：" + "；".join(report.blockers))
            # The persisted evidence is re-evaluated, never converted into accepted facts.
            compiled = World(rebuilt)
            for i, question in enumerate(submission.checks.questions):
                compiled.question(question, f"checks.questions[{i}]")
            if compiled.quotations:
                from pcw.logic.quotations import verify_report

                if not verify_report(compiled, submission, report):
                    raise PCWError("invalid_evidence", "保存的引用内容、来源或检查记录无法复核。")
            replay_checks = submission.checks.model_copy(update={"questions": []})
            fresh = checked_report(
                compiled, submission.model_copy(update={"checks": replay_checks}), report.binding
            )
            if not fresh.eligible:
                raise PCWError("not_eligible", "接纳复查未通过：" + "；".join(fresh.blockers))
            if not verify(
                compiled,
                report.consistency.witness,
                report.consistency.question,
                report.consistency.limits,
            ):
                raise PCWError("invalid_evidence", "保存的相容性见证无法复核。")

        revision = self.repo.accept(candidate, actor, validate)
        return self.read(world_id, revision)

    def query(
        self, world_id: str, payload: dict, *, revision=None, candidate=None, actor="python-local"
    ) -> dict:
        self._actor(actor)
        if revision and candidate:
            raise PCWError("invalid_target", "查询一次只能选择一个版本或候选。")
        checks = validated(Checks, payload)
        if not checks.questions:
            raise PCWError("invalid_input", "独立查询至少需要一个问题。", "questions")
        if candidate:
            record = self.candidate(world_id, candidate)
            snapshot = validated(Snapshot, record["snapshot"])
            target = record["id"]
        else:
            data = self.read(world_id, revision)
            snapshot = validated(Snapshot, data["snapshot"])
            target = data["revision"]
        world = World(snapshot)
        if checks.profile != world.profile:
            raise PCWError("invalid_profile", f"本世界须使用 {world.profile}。", "profile")
        world.check_limits(checks.limits)
        for i, question in enumerate(checks.questions):
            world.question(question, f"questions[{i}]")
        results = [check(world, q, checks.limits).model_dump() for q in checks.questions]
        document = {
            "target": target,
            "snapshot_hash": digest(snapshot),
            "profile": checks.profile,
            "engine": ENGINE,
            "checks": checks.model_dump(),
            "results": results,
            "queried_by": actor,
        }
        ref = self.repo.save_query(world_id, target, document)
        return {"id": ref, **document}
