"""Core tests: db schema + FTS, store, mock LLM, vectors roundtrip."""

import pytest

from app.core import db, store, tasks
from app.core.llm import LLM
from app.core.vectors import HashEmbedder, LexicalReranker, VectorStore


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setattr("app.config.settings.data_dir", str(tmp_path / "data"))
    # 重置 db 线程连接
    db._local = type(db._local)()
    db.init_db()
    yield


def test_schema_tables():
    tables = {r["name"] for r in db.q("SELECT name FROM sqlite_master WHERE type='table'")}
    for t in [
        "sources", "source_files", "segments", "notes", "note_sections", "anchors",
        "note_versions", "categories", "category_items", "classification_feedback",
        "interest_profile", "papers", "recommendations", "bibliography", "jobs",
        "qa_sessions", "qa_messages", "events", "glossary",
    ]:
        assert t in tables, t


def test_fts5_chinese_search():
    db.x("INSERT INTO sources(id,type,title,status,created_at) VALUES ('s1','paper','测试论文','ready','2026-10-02')")
    db.x(
        "INSERT INTO segments(id,source_id,seq,kind,locator,text,hash) VALUES "
        "('seg1','s1',0,'para','{}','大语言模型的强化学习对齐方法非常有趣','h1'),"
        "('seg2','s1',1,'para','{}','完全无关的厨房内容','h2')"
    )
    rows = db.fts_search_segments("强化学习", 10)
    assert rows and rows[0]["id"] == "seg1"


def test_store_atomic_content_addressed(tmp_path):
    path1, created1 = store.save_bytes(b"hello kb", "a.txt")
    path2, created2 = store.save_bytes(b"hello kb", "b.txt")
    assert path1 == path2 and created1 is True and created2 is False
    assert store.read_bytes(path1) == b"hello kb"
    with pytest.raises(ValueError):
        store.resolve("../../etc/passwd")


def test_mock_llm_note_writer():
    llm = LLM("", "", "mock")
    res = llm.chat(
        [
            {"role": "system", "content": "# agent: NOTE_WRITER\nYou write notes."},
            {"role": "user", "content": "TITLE: 测试论文\nSEQ=5|SID=s1|T=第一个要点文本\nSEQ=6|SID=s1|T=第二个要点文本"},
        ]
    )
    assert res.content and "auto:begin" in res.content
    assert "[[@src:s1#5]]" in res.content


def test_mock_llm_qa_loop():
    llm = LLM("", "", "mock")
    tools = [
        {"type": "function", "function": {"name": "search", "parameters": {}}},
        {"type": "function", "function": {"name": "answer", "parameters": {}}},
    ]
    msgs = [
        {"role": "system", "content": "# agent: QA_AGENT"},
        {"role": "user", "content": "QUESTION: 什么是强化学习？"},
    ]
    r1 = llm.chat(msgs, tools=tools)
    assert r1.tool_calls and r1.tool_calls[0].name == "search"
    msgs.append({"role": "assistant", "content": None, "tool_calls": r1.tool_calls})
    msgs.append(
        {
            "role": "tool",
            "name": "search",
            "content": '[{"segment_id":"seg9","source_id":"s1","text":"强化学习是让智能体与环境交互"}]',
        }
    )
    r2 = llm.chat(msgs, tools=tools)
    assert r2.tool_calls and r2.tool_calls[0].name == "answer"
    assert r2.tool_calls[0].args["citations"][0]["segment_id"] == "seg9"


def test_hash_embedder_deterministic():
    e = HashEmbedder()
    a = e.embed(["大语言模型"])[0]
    b = e.embed(["大语言模型"])[0]
    assert a == b and len(a) == e.dim


def test_lexical_reranker():
    r = LexicalReranker()
    out = r.rerank("大语言模型 对齐", ["完全无关", "大语言模型的对齐方法"], top_k=2)
    assert out[0][0] == 1


def test_vector_store_roundtrip(tmp_path):
    e = HashEmbedder()
    vs = VectorStore(tmp_path / "data")
    vecs = e.embed(["alpha segment", "beta segment"])
    vs.upsert_segments(
        [
            {"id": "s1", "vector": [float(x) for x in vecs[0]], "source_id": "srcA", "seq": 0},
            {"id": "s2", "vector": [float(x) for x in vecs[1]], "source_id": "srcB", "seq": 0},
        ]
    )
    qv = e.embed(["alpha"])[0]
    hits = vs.search_segments([float(x) for x in qv], k=2)
    assert hits[0]["id"] == "s1"
    vs.delete_segments(["s1"])
    assert vs.search_segments([float(x) for x in qv], k=2)[0]["id"] == "s2"


def test_tasks_queue():
    db.x("INSERT INTO sources(id,type,title,status,created_at) VALUES ('sx','paper','x','ready','2026-10-02')")

    def work(job_id, n):
        tasks.set_progress(job_id, 0.5, "halfway")
        return n * 2

    jid = tasks.submit("test", work, 21)
    import time

    for _ in range(50):
        j = tasks.get_job(jid)
        if j["status"] in ("done", "failed"):
            break
        time.sleep(0.1)
    assert j["status"] == "done" and j["progress"] == 1