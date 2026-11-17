"""SQLite metadata store + schema migrations + FTS5 index.

SQLite 是"可重建缓存"层：事实来源是 data/raw 与 data/notes 下的文件。
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from pathlib import Path

from app.config import settings
from app.core import util

log = logging.getLogger("kb.db")
_local = threading.local()

SCHEMA: list[tuple[int, str]] = [
    (
        1,
        """
CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL);

CREATE TABLE IF NOT EXISTS sources (
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL,              -- paper | textbook | slides | transcript | webpage | note
    title TEXT NOT NULL,
    authors TEXT DEFAULT '',
    external_id TEXT DEFAULT '',     -- arxiv id / doi / isbn
    dedup_key TEXT DEFAULT '',
    url TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',  -- pending|parsing|ready|failed
    meta TEXT DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sources_dedup ON sources(dedup_key);

CREATE TABLE IF NOT EXISTS source_files (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    raw_path TEXT NOT NULL,
    filename TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    ts TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS segments (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    kind TEXT NOT NULL DEFAULT 'para',   -- para | slide | section | speaker-turn
    heading_path TEXT DEFAULT '',
    locator TEXT DEFAULT '{}',           -- {page} | {slide} | {start_ts, end_ts}
    text TEXT NOT NULL,
    hash TEXT NOT NULL,
    embed_id TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_segments_source ON segments(source_id, seq);

CREATE TABLE IF NOT EXISTS notes (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    md_path TEXT NOT NULL,
    type TEXT NOT NULL DEFAULT 'note',
    category_id TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS note_sections (
    id TEXT PRIMARY KEY,
    note_id TEXT NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    kind TEXT NOT NULL DEFAULT 'auto',   -- auto | user
    heading TEXT DEFAULT '',
    body_md TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'ok'
);

CREATE TABLE IF NOT EXISTS anchors (
    id TEXT PRIMARY KEY,
    note_id TEXT NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
    section_id TEXT NOT NULL REFERENCES note_sections(id) ON DELETE CASCADE,
    source_id TEXT NOT NULL,
    segment_id TEXT NOT NULL,
    quote TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS note_versions (
    id TEXT PRIMARY KEY,
    note_id TEXT NOT NULL REFERENCES notes(id) ON DELETE CASCADE,
    rev INTEGER NOT NULL,
    content TEXT NOT NULL,
    actor TEXT NOT NULL,                 -- ai | user | merge
    ts TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS categories (
    id TEXT PRIMARY KEY,
    parent_id TEXT DEFAULT '',
    name TEXT NOT NULL,
    slug TEXT NOT NULL,
    description TEXT DEFAULT '',
    confidence REAL DEFAULT 0.5,
    user_locked INTEGER NOT NULL DEFAULT 0,
    ts TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS category_items (
    category_id TEXT NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
    item_kind TEXT NOT NULL,             -- source | note
    item_id TEXT NOT NULL,
    score REAL DEFAULT 0.5,
    origin TEXT NOT NULL DEFAULT 'auto', -- auto | user
    PRIMARY KEY (category_id, item_kind, item_id)
);

CREATE TABLE IF NOT EXISTS classification_feedback (
    id TEXT PRIMARY KEY,
    item_kind TEXT NOT NULL,
    item_id TEXT NOT NULL,
    from_cat TEXT DEFAULT '',
    to_cat TEXT DEFAULT '',
    ts TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS interest_profile (
    id TEXT PRIMARY KEY,                 -- 'long' | 'short'
    keywords TEXT DEFAULT '[]',
    pinned TEXT DEFAULT '[]',
    vector_path TEXT DEFAULT '',
    version INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS papers (
    id TEXT PRIMARY KEY,
    external_id TEXT NOT NULL UNIQUE,
    origin TEXT NOT NULL,                -- arxiv | hfpapers | openreview | manual
    title TEXT NOT NULL,
    authors TEXT DEFAULT '',
    abstract TEXT DEFAULT '',
    url TEXT DEFAULT '',
    pdf_url TEXT DEFAULT '',
    venue TEXT DEFAULT '',
    published TEXT DEFAULT '',
    meta TEXT DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS recommendations (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    score REAL DEFAULT 0,
    reasons TEXT DEFAULT '{}',
    note_id TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'new',     -- new|pushed|read|noted|ignored|blacklisted
    feedback TEXT DEFAULT '',
    ts TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_rec_run ON recommendations(run_id);

CREATE TABLE IF NOT EXISTS bibliography (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
    external_ref TEXT DEFAULT '',
    bib_key TEXT DEFAULT '',
    entry_type TEXT DEFAULT 'misc',
    fields TEXT DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'auto',   -- auto | verified | manual
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    agent TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'queued', -- queued|running|done|failed
    progress REAL NOT NULL DEFAULT 0,
    log TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    finished_at TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS qa_sessions (
    id TEXT PRIMARY KEY,
    title TEXT DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS qa_messages (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES qa_sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL,                   -- user | assistant
    scope TEXT DEFAULT '{}',
    content TEXT NOT NULL,
    citations TEXT DEFAULT '[]',
    steps TEXT DEFAULT '[]',
    ts TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor TEXT NOT NULL,                  -- user | agent:<name> | system
    action TEXT NOT NULL,
    target TEXT DEFAULT '',
    payload TEXT DEFAULT '{}',
    ts TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS glossary (
    id TEXT PRIMARY KEY,
    term TEXT NOT NULL,
    translation TEXT NOT NULL,
    lang TEXT DEFAULT 'zh',
    ts TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_glossary_term ON glossary(term, lang);
""",
    ),
    (
        2,
        """
CREATE VIRTUAL TABLE IF NOT EXISTS segments_fts USING fts5(
    text, content='segments', content_rowid='rowid', tokenize='trigram'
);
CREATE TRIGGER IF NOT EXISTS segments_ai AFTER INSERT ON segments BEGIN
    INSERT INTO segments_fts(rowid, text) VALUES (new.rowid, new.text);
END;
CREATE TRIGGER IF NOT EXISTS segments_ad AFTER DELETE ON segments BEGIN
    INSERT INTO segments_fts(segments_fts, rowid, text) VALUES ('delete', old.rowid, old.text);
END;
CREATE TRIGGER IF NOT EXISTS segments_au AFTER UPDATE ON segments BEGIN
    INSERT INTO segments_fts(segments_fts, rowid, text) VALUES ('delete', old.rowid, old.text);
    INSERT INTO segments_fts(rowid, text) VALUES (new.rowid, new.text);
END;
""",
    ),
    (
        3,
        """
CREATE TABLE IF NOT EXISTS digest_runs (
    id TEXT PRIMARY KEY,
    ts TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 0,
    profile_version INTEGER NOT NULL DEFAULT 0,
    log TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS pdf_highlights (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    page INTEGER NOT NULL,
    quad TEXT DEFAULT '[]',
    text TEXT DEFAULT '',
    ts TEXT NOT NULL
);
""",
    ),
    (
        4,
        """
CREATE TABLE IF NOT EXISTS lint_issues (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,           -- dead-anchor | orphan-note | empty-section | stale-index | duplicate | contradiction
    severity TEXT NOT NULL DEFAULT 'warn',
    target_kind TEXT DEFAULT '',  -- source | note | segment
    target_id TEXT DEFAULT '',
    detail TEXT DEFAULT '',
    payload TEXT DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'open',  -- open | fixed | ignored
    ts TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_lint_status ON lint_issues(status);

CREATE TABLE IF NOT EXISTS compilations (
    category_id TEXT PRIMARY KEY,
    rev INTEGER NOT NULL DEFAULT 1,
    md TEXT NOT NULL,
    ts TEXT NOT NULL
);

""",
    ),
    (
        5,
        """
ALTER TABLE pdf_highlights ADD COLUMN note_id TEXT DEFAULT '';
ALTER TABLE pdf_highlights ADD COLUMN seq INTEGER DEFAULT -1;
CREATE INDEX IF NOT EXISTS idx_highlights_source ON pdf_highlights(source_id);
""",
    ),
    # source_ids 落列：文件 frontmatter 仍是事实来源，列是可重建缓存（回填见 notes/service.backfill_source_ids）
    (6, "ALTER TABLE notes ADD COLUMN source_ids TEXT DEFAULT '[]';"),
    (7, """
CREATE VIRTUAL TABLE IF NOT EXISTS note_sections_fts USING fts5(
    body_md, content='note_sections', content_rowid='rowid', tokenize='trigram'
);
CREATE TRIGGER IF NOT EXISTS note_sections_ai AFTER INSERT ON note_sections BEGIN
    INSERT INTO note_sections_fts(rowid, body_md) VALUES (new.rowid, new.body_md);
END;
CREATE TRIGGER IF NOT EXISTS note_sections_ad AFTER DELETE ON note_sections BEGIN
    INSERT INTO note_sections_fts(note_sections_fts, rowid, body_md) VALUES ('delete', old.rowid, old.body_md);
END;
CREATE TRIGGER IF NOT EXISTS note_sections_au AFTER UPDATE ON note_sections BEGIN
    INSERT INTO note_sections_fts(note_sections_fts, rowid, body_md) VALUES ('delete', old.rowid, old.body_md);
    INSERT INTO note_sections_fts(rowid, body_md) VALUES (new.rowid, new.body_md);
END;
INSERT INTO note_sections_fts(note_sections_fts) VALUES ('rebuild');
"""),
    # 雷达论文多轮问答：每条推荐一个会话线程，消息落库（刷新页面/入库后继续问都能接上）
    (8, """
CREATE TABLE IF NOT EXISTS paper_qa_sessions (
    id TEXT PRIMARY KEY,
    rec_id TEXT NOT NULL,
    title TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pqa_sessions_rec ON paper_qa_sessions(rec_id);
CREATE TABLE IF NOT EXISTS paper_qa_messages (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    role TEXT NOT NULL,              -- user | assistant
    content TEXT NOT NULL,
    ts TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pqa_msgs_session ON paper_qa_messages(session_id);
"""),
    # 笔记层级化：来源原件进笔记目录（附件，原始名/用户指定名），content hash 支撑改名自愈
    (9, "ALTER TABLE source_files ADD COLUMN sha256 TEXT DEFAULT '';"),
    # 兴趣画像范围变更：记录画像由哪套来源规则生成，规则变化时自动重建
    (10, "ALTER TABLE interest_profile ADD COLUMN scope_key TEXT DEFAULT '';"),
    # 旧版本把所有推荐误记成 pushed；恢复为“待处理”，pushed 只表示真实渠道送达
    (11, "UPDATE recommendations SET status='new' WHERE status='pushed';"),
    # 论文画像缓存大模型总结
    (12, "ALTER TABLE interest_profile ADD COLUMN summary TEXT DEFAULT '';"),
]

FTS_AVAILABLE = True


# utcnow 唯一实现在 util 模块，这里仅保留别名，既有 db.utcnow() 调用点无需改动
utcnow = util.utcnow


def cache_dir() -> Path:
    """可重建缓存目录（kb.db / vectors/）——永不参与同步，可随时重建。"""
    d = Path(settings.data_dir) / "cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def db_path() -> Path:
    return cache_dir() / "kb.db"


def get_conn() -> sqlite3.Connection:
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = sqlite3.connect(str(db_path()), check_same_thread=False, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        _local.conn = conn
    return conn


def close_conn() -> None:
    conn = getattr(_local, "conn", None)
    if conn is not None:
        conn.close()
        _local.conn = None


def apply_retention() -> None:
    """保留策略：缓存 DB 封顶，防止无界增长。

    jobs 保留最新 200 条、events 保留最新 5000 条、note_versions 每个 note 保留最新 20 条，
    均按 rowid 判定新旧。空表调用无副作用。
    """
    conn = get_conn()
    conn.execute("DELETE FROM jobs WHERE rowid NOT IN (SELECT rowid FROM jobs ORDER BY rowid DESC LIMIT 200)")
    conn.execute("DELETE FROM events WHERE rowid NOT IN (SELECT rowid FROM events ORDER BY rowid DESC LIMIT 5000)")
    conn.execute(
        """
        DELETE FROM note_versions
        WHERE rowid NOT IN (
            SELECT rowid FROM (
                SELECT rowid, ROW_NUMBER() OVER (PARTITION BY note_id ORDER BY rowid DESC) AS rn
                FROM note_versions
            ) AS ranked
            WHERE rn <= 20
        )
    """
    )
    conn.commit()


def init_db() -> None:
    global FTS_AVAILABLE
    conn = get_conn()
    # 先确保版本表存在，避免"查 schema_version 时表还不存在"
    conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
    conn.commit()
    for version, sql in SCHEMA:
        row = conn.execute("SELECT 1 FROM schema_version WHERE version=?", (version,)).fetchone()
        if row is not None:
            continue
        try:
            conn.executescript(sql)
        except sqlite3.OperationalError as e:
            if version in (2, 7):
                # FTS5 / trigram 不可用时降级，跳过该迁移
                conn.rollback()
                FTS_AVAILABLE = False
                log.warning("FTS5 migration skipped (fallback to LIKE search): %s", e)
                continue
            raise
        conn.execute("INSERT INTO schema_version(version) VALUES (?)", (version,))
        conn.commit()
    if FTS_AVAILABLE:
        try:
            conn.execute("SELECT count(*) FROM segments_fts").fetchone()
            FTS_AVAILABLE = True
        except sqlite3.OperationalError:
            FTS_AVAILABLE = False
    # 保留策略：缓存 DB 封顶（失败不阻塞启动，缓存库可随时重建）
    try:
        apply_retention()
    except Exception as e:
        log.warning("apply_retention failed（缓存库可随时重建，忽略）: %s", e)
    # 数据布局迁移（v9 笔记层级化）：幂等，失败不阻塞启动（文件迁移可下次再跑）
    try:
        from app.core import layout

        layout.migrate_layout()
    except Exception as e:
        log.warning("layout migration failed（下次启动重试）: %s", e)


def _args(args) -> tuple:
    if args is None:
        return ()
    if isinstance(args, (tuple, list)):
        return tuple(args)
    return (args,)


def q(sql: str, args: tuple = ()) -> list[dict]:
    rows = get_conn().execute(sql, _args(args)).fetchall()
    return [dict(r) for r in rows]


def one(sql: str, args: tuple = ()) -> dict | None:
    row = get_conn().execute(sql, _args(args)).fetchone()
    return dict(row) if row is not None else None


def x(sql: str, args: tuple = ()) -> int:
    conn = get_conn()
    cur = conn.execute(sql, _args(args))
    conn.commit()
    return cur.lastrowid or 0


def exec_many(sql: str, seq: list[tuple]) -> None:
    conn = get_conn()
    conn.executemany(sql, seq)
    conn.commit()


def record_event(actor: str, action: str, target: str = "", payload: dict | None = None) -> None:
    import json

    x(
        "INSERT INTO events(actor, action, target, payload, ts) VALUES (?,?,?,?,?)",
        (actor, action, target, json.dumps(payload or {}, ensure_ascii=False), utcnow()),
    )


def fts_search_segments(match: str, limit: int = 20, source_ids: list[str] | None = None) -> list[dict]:
    """关键词检索 segments：优先 trigram FTS5，短查询或无 FTS 时退化为 LIKE。"""
    match = (match or "").strip()
    if not match:
        return []
    if source_ids == []:
        return []
    cond = " AND s.source_id IN (%s)" % ",".join("?" * len(source_ids)) if source_ids else ""
    args = tuple(source_ids or [])
    if FTS_AVAILABLE and len(match) >= 3:
        safe = f'"{match.replace(chr(34), "")}"'
        try:
            return q(
                """
                SELECT s.*, bm25(segments_fts) AS rank FROM segments_fts
                JOIN segments s ON s.rowid = segments_fts.rowid
                WHERE segments_fts MATCH ?
                """ + cond + " ORDER BY rank LIMIT ?",
                (safe, *args, limit),
            )
        except sqlite3.OperationalError:
            pass
    # LIKE 兜底（FTS 缺失 / 过短查询 / 分词无命中）
    return q(
        "SELECT s.*, 0.0 AS rank FROM segments s WHERE text LIKE ?" + cond + " LIMIT ?",
        (f"%{match}%", *args, limit),
    )


def fts_search_note_sections(match: str, limit: int = 20, note_ids: list[str] | None = None) -> list[dict]:
    match = (match or "").strip()
    if not match or note_ids == []:
        return []
    cond = " AND ns.note_id IN (%s)" % ",".join("?" * len(note_ids)) if note_ids else ""
    args = tuple(note_ids or [])
    if FTS_AVAILABLE and len(match) >= 3:
        try:
            return q(
                "SELECT ns.*, n.title, bm25(note_sections_fts) AS rank FROM note_sections_fts "
                "JOIN note_sections ns ON ns.rowid=note_sections_fts.rowid JOIN notes n ON n.id=ns.note_id "
                "WHERE note_sections_fts MATCH ?" + cond + " ORDER BY rank LIMIT ?",
                (f'"{match.replace(chr(34), "")}"', *args, limit),
            )
        except sqlite3.OperationalError:
            pass
    return q(
        "SELECT ns.*, n.title, 0.0 AS rank FROM note_sections ns JOIN notes n ON n.id=ns.note_id "
        "WHERE ns.body_md LIKE ?" + cond + " ORDER BY ns.note_id, ns.seq LIMIT ?",
        (f"%{match}%", *args, limit),
    )
