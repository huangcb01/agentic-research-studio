from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_healthz() -> None:
    resp = client.get("/healthz")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert "version" in body


def test_admin_stats(client) -> None:
    """Paseo 插件总览面板的 HTTP 快路径端点：counts 形状与 kbstat 一致。"""
    resp = client.get("/api/admin/stats")
    assert resp.status_code == 200
    counts = resp.json()["counts"]
    for key in ("sources", "notes", "segments", "categories", "conflict_files"):
        assert isinstance(counts[key], int)
    assert isinstance(counts["sources_by_status"], dict)
    assert counts["sources"] == sum(counts["sources_by_status"].values())
