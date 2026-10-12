"""共享 fixture：每个测试用隔离的临时数据目录 + 重置单例缓存。"""

from __future__ import annotations

from concurrent.futures import wait

import pytest


@pytest.fixture(autouse=True)
def kb_env(tmp_path, monkeypatch):
    from app.config import Settings, settings
    from app.core import tasks

    # 测试不读取开发者的模型、认证和推送配置；直接赋值也会在测试结束后还原。
    for key, value in Settings(_env_file=None).model_dump().items():
        monkeypatch.setattr(settings, key, value)
    monkeypatch.setattr(settings, "llm_strong_base_url", "")
    monkeypatch.setattr(settings, "llm_cheap_base_url", "")
    data = str(tmp_path / "data")
    monkeypatch.setattr("app.config.settings.data_dir", data)
    monkeypatch.setattr("app.config.settings.embed_mode", "hash")
    from app.core import db, llm, vectors

    db._local = type(db._local)()  # 重置线程本地连接
    llm._cached = {}
    vectors._store = None
    monkeypatch.setattr(vectors, "_primary", None)
    monkeypatch.setattr(vectors, "_reranker", vectors.LexicalReranker())
    # 上传 API 返回后任务还在运行；切换全局 data_dir 前先等待该测试的 worker。
    futures = []
    def tracked_submit(submit):
        def wrapper(*args, **kwargs):
            future = submit(*args, **kwargs)
            futures.append(future)
            return future
        return wrapper
    for pool in (tasks._pool, tasks._long_pool):
        monkeypatch.setattr(pool, "submit", tracked_submit(pool.submit))
    db.init_db()
    yield
    _, pending = wait(futures, timeout=30)
    assert not pending, "后台任务未在 30 秒内结束，不能切换测试数据目录"
    db.close_conn()


@pytest.fixture()
def client(kb_env):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c
