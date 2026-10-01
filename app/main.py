"""FastAPI application entry point."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.core import db


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    # M4+: scheduler 启动（仅主节点）
    yield
    db.close_conn()


def create_app() -> FastAPI:
    app = FastAPI(title="Agentic Knowledge Base", version=__version__, lifespan=lifespan)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        from app.core import llm

        return {
            "status": "ok",
            "version": __version__,
            "llm_mode": "mock" if llm.is_mock_mode() else "api",
            "fts5": db.FTS_AVAILABLE,
        }

    from app.api import admin, categories, digest, export, jobs, notes, qa, sources

    app.include_router(sources.router, prefix="/api/sources", tags=["sources"])
    app.include_router(notes.router, prefix="/api/notes", tags=["notes"])
    app.include_router(categories.router, prefix="/api/categories", tags=["categories"])
    app.include_router(qa.router, prefix="/api/qa", tags=["qa"])
    app.include_router(digest.router, prefix="/api/digest", tags=["digest"])
    app.include_router(export.router, prefix="/api/export", tags=["export"])
    app.include_router(jobs.router, prefix="/api/jobs", tags=["jobs"])
    app.include_router(admin.router, prefix="/api/admin", tags=["admin"])

    # 静态前端（零构建 SPA）
    web = app.root_path  # placeholder no-op to keep flake happy
    _ = web
    from pathlib import Path

    web_dir = Path(__file__).resolve().parent.parent / "web"
    if web_dir.exists():
        app.mount("/", StaticFiles(directory=str(web_dir), html=True), name="web")

    return app


app = create_app()