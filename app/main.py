"""FastAPI application entry point."""

from fastapi import FastAPI

from app import __version__


def create_app() -> FastAPI:
    app = FastAPI(title="Agentic Knowledge Base", version=__version__)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    # M0: 路由占位，后续里程碑逐步挂载
    # from app.api import sources, notes, categories, qa, digest, export, admin
    # app.include_router(sources.router, prefix="/api/sources", tags=["sources"])
    # ...

    return app


app = create_app()