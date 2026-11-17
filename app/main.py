"""FastAPI 应用入口。"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import __version__
from app.config import settings
from app.core import db

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Paseo-only 个人模式：后台只供本机面板使用，不提供登录流程。
    from app.api import admin

    admin.load_overrides()
    db.init_db()
    # 迁移后启动维护：回填 notes.source_ids 列 + 清扫重启遗留的 running 任务（失败只记日志，不阻塞启动）
    try:
        from app.core import tasks
        from app.notes import service

        service.backfill_source_ids()
        tasks.sweep_stale_jobs()
    except Exception:
        logging.getLogger("kb").exception("startup maintenance failed")
    # 同步启动：初始化 notes 仓库 + 吸收对端变更 + 消解冲突
    try:
        from app.sync import rebuild as sync_rebuild

        sync_rebuild.startup_sync()
    except Exception:
        logging.getLogger("kb").exception("startup_sync failed")
    from app.scheduler import jobs as sched

    sched.start()
    yield
    sched.shutdown()
    db.close_conn()


def create_app() -> FastAPI:
    app = FastAPI(title="Agentic Knowledge Base", version=__version__, lifespan=lifespan)

    @app.get("/healthz")
    async def healthz() -> dict:
        from app.core import llm

        return {
            "status": "ok",
            "version": __version__,
            "llm_mode": "mock" if llm.is_mock_mode() else "api",
            "fts5": db.FTS_AVAILABLE,
            "embed_mode": settings.embed_mode,
            "is_primary": settings.is_primary,
        }

    from app.api import admin, categories, digest, export, jobs, lint, notes, qa, search, sources
    from app.api import compile as compile_api

    app.include_router(sources.router, prefix="/api/sources", tags=["sources"])
    app.include_router(notes.router, prefix="/api/notes", tags=["notes"])
    app.include_router(categories.router, prefix="/api/categories", tags=["categories"])
    app.include_router(digest.router, prefix="/api/digest", tags=["digest"])
    app.include_router(export.router, prefix="/api/export", tags=["export"])
    app.include_router(jobs.router, prefix="/api/jobs", tags=["jobs"])
    app.include_router(admin.router, prefix="/api/admin", tags=["admin"])
    app.include_router(lint.router, prefix="/api/lint", tags=["lint"])
    app.include_router(search.router, prefix="/api/search", tags=["search"])
    app.include_router(qa.router, prefix="/api/qa", tags=["qa"])
    app.include_router(compile_api.router, prefix="/api/compile", tags=["compile"])
    return app


app = create_app()
