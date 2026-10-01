"""共享 fixture：每个测试用隔离的临时数据目录 + 重置单例缓存。"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def kb_env(tmp_path, monkeypatch):
    data = str(tmp_path / "data")
    monkeypatch.setattr("app.config.settings.data_dir", data)
    monkeypatch.setattr("app.config.settings.embed_mode", "hash")
    from app.core import db, llm, vectors

    db._local = type(db._local)()  # 重置线程本地连接
    llm._cached = {}
    vectors._store = None
    db.init_db()
    yield
    db.close_conn()


@pytest.fixture()
def client(kb_env):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c
