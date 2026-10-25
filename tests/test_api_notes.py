"""笔记 API 层级展示：列表带目录文件 + 笔记目录文件取件端点（防穿越）。"""

from __future__ import annotations


def _ingest(client) -> str:
    from app.ingest import pipeline

    data = "# 层级测试 note.md\n\n正文内容。\n".encode("utf-8")
    prepared = pipeline.prepare(data, "hierarchy-doc.md")
    out = pipeline.run_ingest(prepared["source_id"], prepared["parsed"])
    return out["note_id"]


def _note_row(client, note_id: str) -> dict:
    rows = client.get("/api/notes?limit=200").json()["notes"]
    return next(r for r in rows if r["id"] == note_id)


def test_list_notes_includes_dir_files(client):
    note_id = _ingest(client)
    row = _note_row(client, note_id)
    # 目录名=标题（标题带 .md 后缀也成立）
    assert row["md_path"].startswith("notes/层级测试 note.md/")
    files = {f["name"]: f for f in row["files"]}
    # 笔记本体（kind=note）+ 原件附件（kind=attachment）
    assert sum(1 for f in row["files"] if f["kind"] == "note") == 1
    assert files["hierarchy-doc.md"]["kind"] == "attachment"
    assert files["hierarchy-doc.md"]["size"] > 0
    note_file = next(f for f in row["files"] if f["kind"] == "note")
    assert note_file["name"].endswith(".md")


def test_list_notes_includes_category_id(client):
    """列表带 category_id（笔记页/面板按分类树分组的依据）。"""
    note_id = _ingest(client)
    cat = client.post("/api/categories", json={"name": "分组测试"}).json()["id"]
    assert (
        client.post(
            "/api/categories/items/move", json={"item_kind": "note", "item_id": note_id, "to_cat": cat}
        ).status_code
        == 200
    )
    assert _note_row(client, note_id)["category_id"] == cat


def test_note_file_endpoint_serves_note_and_attachment(client):
    from app.core import db

    note_id = _ingest(client)
    md_path = db.one("SELECT md_path FROM notes WHERE id=?", (note_id,))["md_path"]
    rel = md_path.removeprefix("notes/")
    d = rel.split("/")[0]
    # 笔记本体
    r = client.get("/api/notes/file", params={"path": rel})
    assert r.status_code == 200
    assert "层级测试" in r.text
    # 原件附件（文本内联）
    r2 = client.get("/api/notes/file", params={"path": f"{d}/hierarchy-doc.md"})
    assert r2.status_code == 200
    assert "正文内容" in r2.text


def test_note_file_endpoint_pdf_inline(client):
    from app.core import db, paths

    note_id = _ingest(client)
    d = (paths.data_dir() / db.one("SELECT md_path FROM notes WHERE id=?", (note_id,))["md_path"]).parent
    (d / "fake.pdf").write_bytes(b"%PDF-1.4 fake")
    r = client.get("/api/notes/file", params={"path": f"{d.name}/fake.pdf"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/pdf")
    # 列表里能看到新附件
    row = _note_row(client, note_id)
    assert any(f["name"] == "fake.pdf" and f["kind"] == "attachment" for f in row["files"])


def test_note_file_endpoint_blocks_traversal(client):
    assert client.get("/api/notes/file", params={"path": "../x.md"}).status_code in (400, 404)
    assert client.get("/api/notes/file", params={"path": "a/../../x.md"}).status_code in (400, 404)
    assert client.get("/api/notes/file", params={"path": ""}).status_code == 400
    assert client.get("/api/notes/file", params={"path": ".git/config"}).status_code in (400, 404)
    assert client.get("/api/notes/file", params={"path": "no-such/file.pdf"}).status_code == 404


def test_note_files_missing_note_file_placeholder(client):
    """笔记本体文件被删（对端删除未及清理）时，树形展示仍有一行占位。"""
    from app.core import db
    from app.notes import service

    note_id = _ingest(client)
    service.note_path(note_id).unlink()
    row = _note_row(client, note_id)
    note_files = [f for f in row["files"] if f["kind"] == "note"]
    assert len(note_files) == 1 and note_files[0]["size"] == 0
    # md_path 仍在（DB 行存在）
    assert db.one("SELECT md_path FROM notes WHERE id=?", (note_id,))["md_path"].startswith("notes/")
