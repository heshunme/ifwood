"""Local HTTP transport for the same authoring contract used by the CLI."""

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from pcw.models import Label, Model, Name, PCWError, read_json
from pcw.service import PCWService, validated
from pcw.settings import database_path


class NewWorld(Model):
    id: Label
    name: Label
    scope: Name


class Acceptance(Model):
    candidate: str


async def payload(request):
    try:
        return read_json((await request.body()).decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise PCWError("invalid_json", "请求须使用 UTF-8 JSON。") from exc


def actor(request):
    # A host declaration, not authenticated identity. No actor field in author input.
    return request.headers.get("X-PCW-Actor", "api-local")


def create_app(database: str | Path | None = None) -> FastAPI:
    app = FastAPI(title="PCW 世界构建内核", version="0.2.0")
    service = PCWService(database or database_path())
    app.state.service = service

    @app.exception_handler(PCWError)
    async def pcw_error(request: Request, exc: PCWError):
        code = exc.diagnostic.code
        status = (
            404
            if code == "not_found"
            else 409
            if code in {"stale_base", "not_eligible", "world_exists"}
            else 422
        )
        return JSONResponse(status_code=status, content={"error": exc.diagnostic.model_dump()})

    @app.get("/worlds")
    def worlds():
        return service.repo.worlds()

    @app.post("/worlds", status_code=201)
    async def create_world(request: Request):
        data = validated(NewWorld, await payload(request))
        return service.create_world(data.id, data.name, data.scope, actor(request))

    @app.get("/worlds/{world}")
    def read(world: str, revision: str | None = None):
        return service.read(world, revision)

    @app.post("/worlds/{world}/candidates", status_code=201)
    async def submit(world: str, request: Request):
        data = await payload(request)
        # Run enumeration off the event loop, as for the synchronous read handlers.
        from starlette.concurrency import run_in_threadpool

        return await run_in_threadpool(service.submit, world, data, actor(request))

    @app.get("/worlds/{world}/candidates/latest")
    def latest(world: str):
        return service.candidate(world)

    @app.get("/worlds/{world}/candidates/{ref}")
    def candidate(world: str, ref: str):
        return service.candidate(world, ref)

    @app.post("/worlds/{world}/accept")
    async def accept(world: str, request: Request):
        data = validated(Acceptance, await payload(request))
        from starlette.concurrency import run_in_threadpool

        return await run_in_threadpool(service.accept, world, data.candidate, actor(request))

    @app.post("/worlds/{world}/queries", status_code=201)
    async def query(
        world: str, request: Request, revision: str | None = None, candidate: str | None = None
    ):
        data = await payload(request)
        from starlette.concurrency import run_in_threadpool

        return await run_in_threadpool(
            service.query, world, data, revision=revision, candidate=candidate, actor=actor(request)
        )

    @app.get("/queries/{ref}")
    def query_record(ref: str):
        return service.repo.query_record(ref)

    @app.get("/worlds/{world}/history")
    def history(world: str):
        return service.repo.events(world)

    return app
