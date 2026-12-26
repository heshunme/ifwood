"""World-authoring CLI. It delegates every state change to PCWService."""

import shlex
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

import typer

from pcw.cli.display import restore_requirement_details, show
from pcw.models import Checks, PCWError, Submission, read_json
from pcw.presets import STEPS, bella_questions, checks, draft
from pcw.service import PCWService
from pcw.settings import database_path

app = typer.Typer(
    no_args_is_help=True,
    help="构建部分知识世界，检查静态设定与有限历史；检查范围与世界条件分别保存。",
)


@app.callback()
def main(
    ctx: typer.Context,
    database: Annotated[
        Path | None, typer.Option(help="SQLite 文件；默认 .pcw/worlds.sqlite3")
    ] = None,
    json_output: Annotated[bool, typer.Option("--json", help="输出完整机器记录与证据")] = False,
    actor: Annotated[
        str, typer.Option(help="宿主声明的实际调用者；不由程序猜测身份")
    ] = "cli-local",
):
    ctx.obj = {"database": database or database_path(), "json": json_output, "actor": actor}


@contextmanager
def operation():
    try:
        yield
    except PCWError as exc:
        show({"error": exc.diagnostic.model_dump()}, True)
        raise typer.Exit(2) from exc
    except OSError as exc:
        show({"error": {"code": "io_error", "message": str(exc)}}, True)
        raise typer.Exit(2) from exc


def service(ctx):
    return PCWService(ctx.obj["database"])


def output(ctx, data):
    show(data, ctx.obj["json"], world=ctx.params.get("world"))


def load(path):
    value = read_json(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise PCWError("invalid_input", "输入必须是一个 JSON 对象。")
    return value


@app.command()
def init_db(ctx: typer.Context):
    """建立空库；不附带世界、对象或领域规则。"""
    with operation():
        output(ctx, {"database": str(service(ctx).repo.path), "initialized": True})


@app.command()
def create_world(
    ctx: typer.Context,
    world: str,
    name: Annotated[str, typer.Option()] = "未命名世界",
    scope: Annotated[str, typer.Option()] = "世界",
):
    """创建一个空世界及其唯一模块。"""
    with operation():
        output(ctx, service(ctx).create_world(world, name, scope, ctx.obj["actor"]))


@app.command()
def worlds(ctx: typer.Context):
    """列出独立保存的世界。"""
    with operation():
        output(ctx, service(ctx).repo.worlds())


@app.command("show")
def show_world(
    ctx: typer.Context, world: str, revision: Annotated[str | None, typer.Option()] = None
):
    """读取完整正式快照；没有隐含分页。"""
    with operation():
        output(ctx, service(ctx).read(world, revision))


@app.command()
def submit(ctx: typer.Context, world: str, file: Path):
    """提交并检查绑定了 base 的完整变更文件；不自动接纳。"""
    with operation():
        output(ctx, service(ctx).submit(world, load(file), ctx.obj["actor"]))


@app.command()
def candidate(
    ctx: typer.Context,
    world: str,
    ref: Annotated[str | None, typer.Option(help="省略则读取最近候选")] = None,
):
    """重读候选、理解和检查记录。"""
    with operation():
        svc = service(ctx)
        record = svc.candidate(world, ref)
        if not ctx.obj["json"]:
            record = restore_requirement_details(
                record, lambda: svc.read(world, record["base"])["view"]
            )
        output(ctx, record)


@app.command()
def accept(
    ctx: typer.Context,
    world: str,
    candidate_ref: Annotated[str | None, typer.Option("--candidate")] = None,
    latest: Annotated[bool, typer.Option(help="显式选择本世界最近的候选")] = False,
):
    """接纳一整组已检查的候选；失败或基准过期时正式世界不变。"""
    with operation():
        if (candidate_ref is None) == (not latest):
            raise PCWError("invalid_target", "请指定 --candidate 引用或 --latest，二者选一。")
        svc = service(ctx)
        ref = candidate_ref or svc.repo.latest_candidate(world)
        output(ctx, svc.accept(world, ref, ctx.obj["actor"]))


@app.command()
def query(
    ctx: typer.Context,
    world: str,
    file: Path,
    revision: Annotated[str | None, typer.Option()] = None,
    candidate_ref: Annotated[str | None, typer.Option("--candidate")] = None,
):
    """独立提问；given 仅用于此次查询。"""
    with operation():
        output(
            ctx,
            service(ctx).query(
                world,
                load(file),
                revision=revision,
                candidate=candidate_ref,
                actor=ctx.obj["actor"],
            ),
        )


@app.command()
def record(ctx: typer.Context, ref: str):
    """重读已保存的查询及依据，不重新计算。用全局 --json 查看完整原始记录。"""
    with operation():
        output(ctx, service(ctx).repo.query_record(ref))


@app.command()
def history(ctx: typer.Context, world: str):
    """查看接受记录及实际调用者。"""
    with operation():
        output(ctx, service(ctx).repo.events(world))


@app.command()
def schema(
    ctx: typer.Context,
    kind: Annotated[str, typer.Argument(help="submission 或 query")] = "submission",
):
    """导出当前严格输入合同的 JSON Schema。"""
    with operation():
        if kind not in {"submission", "query"}:
            raise PCWError("invalid_input", "schema 支持 submission 或 query。")
        output(ctx, (Submission if kind == "submission" else Checks).model_json_schema())


@app.command()
def preset(
    ctx: typer.Context,
    world: str,
    step: Annotated[str, typer.Argument(help=", ".join(STEPS))] = "existence",
    file: Annotated[Path, typer.Option("--output")] = Path(".pcw/heirs-submit.json"),
):
    """生成可审阅的世界预设；起步步骤可创建空世界。"""
    with operation():
        if file.exists():
            raise PCWError("file_exists", f"{file} 已存在，请使用另一个输出文件名。")
        svc = service(ctx)
        try:
            view = svc.read(world)
        except PCWError as exc:
            from pcw.presets import STARTERS

            if exc.diagnostic.code != "not_found" or step not in {"existence", *STARTERS}:
                raise
            name, scope = STARTERS.get(step, ("继承人练习", "王国"))
            view = svc.create_world(world, name, scope, ctx.obj["actor"])
        document = draft(view, step)
        if file.exists():
            raise PCWError("file_exists", f"{file} 已存在，请使用另一个输出文件名。")
        file.parent.mkdir(parents=True, exist_ok=True)
        with file.open("x", encoding="utf-8") as stream:
            import json

            stream.write(json.dumps(document, ensure_ascii=False, indent=2) + "\n")
        command = ["pcw", "--database", str(ctx.obj["database"].absolute())]
        if ctx.obj["actor"] != "cli-local":
            command.extend(("--actor", ctx.obj["actor"]))
        command.extend(("submit", "--", world, str(file.absolute())))
        next_command = shlex.join(command)
        note = "这是 assistant 编写的体验输入，尚未提交或接纳；请先阅读文件中的 source 和 changes。"
        if ctx.obj["json"]:
            output(
                ctx,
                {"file": str(file), "world": world, "step": step, "next": next_command, "note": note},
            )
        else:
            typer.echo(f"已为世界 {world} 生成预设 {step}，写入 {file}。")
            typer.echo(note)
            typer.echo("下一步")
            typer.echo(next_command)


@app.command()
def questions(
    ctx: typer.Context,
    file: Annotated[Path, typer.Option("--output")] = Path(".pcw/heirs-query.json"),
    cap: Annotated[int, typer.Option(min=0)] = 3,
    preset_name: Annotated[
        str, typer.Option("--preset", help="heirs、keys、branches、roads、roads-dynamic、titles、beliefs、beliefs-dynamic")
    ] = "heirs",
):
    """生成所选预设的固定对照问题；使用 --preset 选择。"""
    with operation():
        if file.exists():
            raise PCWError("file_exists", f"{file} 已存在，请使用另一个输出文件名。")
        file.parent.mkdir(parents=True, exist_ok=True)
        import json

        if preset_name == "heirs":
            document = checks(cap, bella_questions())
        else:
            from pcw import derived_presets, quotation_presets
            from pcw.dynamic_presets import questions as dynamic_questions

            document = (
                derived_presets.questions(preset_name)
                if preset_name in derived_presets.QUESTION_SETS
                else quotation_presets.questions(preset_name)
                if preset_name in quotation_presets.QUESTION_SETS
                else dynamic_questions(preset_name)
            )
        with file.open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(document, ensure_ascii=False, indent=2) + "\n")
        output(
            ctx,
            {
                "file": str(file),
                "objects": document["limits"]["objects"],
                "note": "计算上限不是世界的人物总数。",
            },
        )


@app.command()
def demo(ctx: typer.Context, world: Annotated[str, typer.Option()] = "heirs-demo"):
    """程序离线演示：存在性→新增贝拉→对比两个范围；会创建并接纳预设。"""
    with operation():
        svc = service(ctx)
        svc.create_world(world, "程序演示：继承人", "王国", "demo-program")
        outputs = []
        for step in ("existence", "add-bella"):
            prepared = draft(svc.read(world), step)
            candidate = svc.submit(world, prepared, "demo-program")
            svc.accept(world, candidate["id"], "demo-program")
            outputs.append(candidate)
        queries = [
            svc.query(world, checks(cap, bella_questions()), actor="demo-program") for cap in (3, 2)
        ]
        if ctx.obj["json"]:
            output(
                ctx,
                {
                    "candidates": outputs,
                    "queries": queries,
                    "world": svc.read(world),
                    "provenance": "deterministic-program-demo; not owner experience",
                },
            )
        else:
            for row in outputs + queries:
                output(ctx, row)
            typer.echo("演示由程序执行。亲自体验请从 MANUAL.md 的 preset 命令开始。")


@app.command()
def serve(
    ctx: typer.Context,
    host: Annotated[str, typer.Option()] = "127.0.0.1",
    port: Annotated[int, typer.Option(min=1, max=65535)] = 8000,
):
    """提供同一内核的本地 JSON API（/docs）；没有旧网页或 LLM 编排。"""
    import uvicorn

    from pcw.app import create_app

    with operation():
        uvicorn.run(create_app(ctx.obj["database"]), host=host, port=port)


@app.command()
def audit_static(
    ctx: typer.Context,
    file: Annotated[
        Path | None, typer.Option("--output", help="写入新证据文件；不会覆盖既有档案")
    ] = None,
):
    """重算改名不变性、固定问题前后对照、原因撤除和见证复核。"""
    import json

    from pcw.audit import run_audit

    with operation():
        if file and file.exists():
            raise PCWError("file_exists", "证据文件已经存在；请使用新的输出路径。")
        report = run_audit()
        if file:
            file.parent.mkdir(parents=True, exist_ok=True)
            with file.open("x", encoding="utf-8") as stream:
                stream.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        if ctx.obj["json"]:
            output(ctx, report)
        else:
            typer.echo(f"改名后答案变化：{report['alpha']['flips']}/{report['alpha']['total']}")
            typer.echo(
                f"固定问题在显式采用贝拉继承后，答案变化：{report['fixed_questions']['answer_changes']}/{report['fixed_questions']['total']}"
            )
            typer.echo(
                f"原因撤除：{sum(r['passed'] for r in report['cause_ablation'])}/3；证据复核失败 {len(report['evidence_failures'])}。"
            )
            typer.echo(
                "房间组合回归：合法解释从 2 个变为 0 个。"
                if all(r["passed"] for r in report["rooms_regression"])
                else "房间组合回归失败。"
            )
            if file:
                typer.echo(f"证据：{file}")
        if not report["passed"]:
            raise typer.Exit(1)
