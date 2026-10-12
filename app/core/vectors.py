"""Embedding / reranking / vector store.

Embedder 三档：ollama（bge-m3）| openai 兼容 | hash（确定性测试/降级）。
Reranker：CrossEncoder（若装了 sentence-transformers）否则 lexical 兜底。
VectorStore：LanceDB（嵌入式）。
任何嵌入失败都会降级到 HashEmbedder，保证应用永远可用（日志告警）。
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
import threading
from pathlib import Path

import lancedb

from app.config import settings

log = logging.getLogger("kb.vectors")


# ---------------- Embedder ----------------

def _normalize(vec: list[float]) -> list[float]:
    n = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / n for v in vec]


class Embedder:
    """嵌入接口：文本 → 归一化向量。"""

    @property
    def dim(self) -> int:
        raise NotImplementedError  # 子类必须提供具体维度（类属性或 property 均可）

    def embed(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError


class HashEmbedder(Embedder):
    """确定性 bag-of-tokens hash 嵌入（测试/降级用，非语义）。"""

    dim = 512

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for t in texts:
            v = [0.0] * self.dim
            for tok in re.findall(r"[a-zA-Z0-9_]+|[\u4e00-\u9fff]", (t or "").lower()):
                h = int(hashlib.sha256(tok.encode()).hexdigest(), 16) % self.dim
                v[h] += 1.0
            out.append(_normalize(v))
        return out


class OllamaEmbedder(Embedder):
    def __init__(self, base_url: str, model: str):
        import httpx

        # 连接失败应尽快进入 hash fallback，避免离线/服务未启动时每次入库阻塞两分钟。
        self._h = httpx.Client(timeout=httpx.Timeout(120.0, connect=5.0, pool=5.0))
        self.base = base_url.rstrip("/")
        self.model = model

    def embed(self, texts: list[str]) -> list[list[float]]:
        r = self._h.post(f"{self.base}/api/embed", json={"model": self.model, "input": texts})
        r.raise_for_status()
        return [list(map(float, e)) for e in r.json()["embeddings"]]

    @property
    def dim(self) -> int:
        if not hasattr(self, "_dim"):
            self._dim = len(self.embed(["probe"])[0])
        return self._dim


class OpenAIEmbedder(Embedder):
    def __init__(self, base_url: str, api_key: str, model: str):
        import httpx

        self._h = httpx.Client(timeout=httpx.Timeout(120.0, connect=5.0, pool=5.0))
        self.base = base_url.rstrip("/")
        self.key = api_key
        self.model = model

    def embed(self, texts: list[str]) -> list[list[float]]:
        r = self._h.post(
            f"{self.base}/embeddings",
            headers={"Authorization": f"Bearer {self.key}"},
            json={"model": self.model, "input": texts},
        )
        r.raise_for_status()
        data = r.json()["data"]
        data.sort(key=lambda d: d["index"])
        return [d["embedding"] for d in data]

    @property
    def dim(self) -> int:
        if not hasattr(self, "_dim"):
            self._dim = len(self.embed(["probe"])[0])
        return self._dim


_hash_fb = HashEmbedder()
_primary: Embedder | None = None


class _FallbackEmbedder(Embedder):
    def embed(self, texts: list[str]) -> list[list[float]]:
        if _primary is not None:
            try:
                return _primary.embed(texts)
            except Exception as e:
                log.warning("primary embedder failed (%s); falling back to hash", e)
        return _hash_fb.embed(texts)

    @property
    def dim(self) -> int:
        if _primary is not None:
            try:
                return _primary.dim
            except Exception as e:
                log.debug("primary embedder dim probe failed: %s", e)
        return _hash_fb.dim


def get_embedder() -> _FallbackEmbedder:
    global _primary
    if _primary is None:
        s = settings
        if s.embed_mode == "openai":
            _primary = OpenAIEmbedder(s.llm_strong_base_url, s.llm_strong_api_key, s.embed_model)
        elif s.embed_mode == "hash":
            _primary = None
        else:  # ollama (default)
            _primary = OllamaEmbedder(s.ollama_base_url, s.embed_model)
    return _FallbackEmbedder()


# ---------------- Reranker ----------------

def _tokens(t: str) -> set[str]:
    return set(re.findall(r"[a-zA-Z0-9_]+|[\u4e00-\u9fff]", (t or "").lower()))


class LexicalReranker:
    def rerank(self, query: str, docs: list[str], top_k: int = 10) -> list[tuple[int, float]]:
        qt = _tokens(query)
        scores = []
        for i, d in enumerate(docs):
            dt = _tokens(d)
            if not qt or not dt:
                scores.append((i, 0.0))
                continue
            inter = len(qt & dt)
            jac = inter / len(qt | dt)
            cov = inter / len(qt)
            scores.append((i, jac + cov * 2))
        scores.sort(key=lambda x: -x[1])
        return scores[:top_k]


class Reranker:
    """有 CrossEncoder 就用，否则 lexical。"""

    def __init__(self):
        self._ce = None
        try:
            from sentence_transformers import CrossEncoder  # type: ignore

            self._ce = CrossEncoder(settings.reranker_model)
        except Exception as e:
            log.debug("cross-encoder unavailable (lexical fallback): %s", e)
        self._lex = LexicalReranker()

    def rerank(self, query: str, docs: list[str], top_k: int = 10) -> list[tuple[int, float]]:
        if self._ce is None or not docs:
            return self._lex.rerank(query, docs, top_k)
        try:
            pairs = [[query, d] for d in docs]
            s = self._ce.predict(pairs)
            order = sorted(range(len(docs)), key=lambda i: -float(s[i]))[:top_k]
            return [(i, float(s[i])) for i in order]
        except Exception as e:
            log.warning("cross-encoder failed (%s); lexical fallback", e)
            return self._lex.rerank(query, docs, top_k)


_reranker: Reranker | None = None


def get_reranker() -> Reranker:
    global _reranker
    if _reranker is None:
        _reranker = Reranker()
    return _reranker


# ---------------- VectorStore (LanceDB) ----------------


class VectorStore:
    def __init__(self, data_dir: str | Path):
        self.path = Path(data_dir) / "cache" / "vectors"
        self.path.mkdir(parents=True, exist_ok=True)
        self.db = lancedb.connect(str(self.path))
        # LanceDB 嵌入式单连接被多池（入库/QA/同步）并发共享：写路径统一过这把锁，读路径不加锁
        self._lock = threading.Lock()

    def _tables(self) -> list[str]:
        if hasattr(self.db, "list_tables"):
            # lancedb 0.39: list_tables() 返回 ListTablesResponse 模型，表名在 .tables 属性上（直接迭代模型得到字段元组而非表名）
            return list(self.db.list_tables().tables)
        return list(self.db.table_names())

    def has_table(self, name: str) -> bool:
        return name in self._tables()

    def table_ids(self, name: str) -> set[str]:
        if name not in self._tables():
            return set()
        # lancedb 0.39: LanceTable.to_list() 已移除，改用 to_arrow().to_pylist()
        return {r["id"] for r in self.db.open_table(name).to_arrow().to_pylist()}

    def _table(self, name: str):
        if name in self._tables():
            return self.db.open_table(name)
        import pyarrow as pa

        schema = pa.schema(
            [
                pa.field("id", pa.string()),
                pa.field("vector", pa.list_(pa.float32(), get_embedder().dim)),
                pa.field("source_id", pa.string()),
                pa.field("seq", pa.int64()),
            ]
        )
        with self._lock:
            # exist_ok=True 保证建表幂等：并发首访时至多一方真正建表，其余得到同一表
            return self.db.create_table(name, schema=schema, exist_ok=True)

    def _ensure_kv_table(self, name: str):
        """{id, vector, title} 结构的通用向量表（notes / titles）。"""
        if name in self._tables():
            return self.db.open_table(name)
        import pyarrow as pa

        schema = pa.schema(
            [
                pa.field("id", pa.string()),
                pa.field("vector", pa.list_(pa.float32(), get_embedder().dim)),
                pa.field("title", pa.string()),
            ]
        )
        with self._lock:
            # exist_ok=True 保证建表幂等：并发首访时至多一方真正建表，其余得到同一表
            return self.db.create_table(name, schema=schema, exist_ok=True)

    def _replace(self, t, rows: list[dict]) -> None:
        import contextlib

        import pyarrow as pa

        ids = [r["id"] for r in rows]
        with self._lock:
            with contextlib.suppress(Exception):
                t.delete(f"id IN ({','.join(repr(i) for i in ids)})")
            t.add(pa.Table.from_pylist(rows))

    def upsert_segments(self, rows: list[dict]) -> None:
        """rows: [{id, vector, source_id, seq}]"""
        if not rows:
            return
        self._replace(self._table("segments"), rows)

    def delete_segments(self, ids: list[str]) -> None:
        if not ids:
            return
        t = self._table("segments")
        with self._lock:
            t.delete(f"id IN ({','.join(repr(i) for i in ids)})")

    def _query_dim_ok(self, t, vector: list[float]) -> bool:
        """查询向量维度必须与表 schema 的 vector 维度一致。

        主嵌入器故障 fallback 后维度可能与既有表（旧嵌入器建的）漂移，
        错配时 LanceDB 会报错/乱序——主动降级为空结果 + 日志，与"召回差"区分开。
        """
        f = t.schema.field("vector")
        dim = getattr(f.type, "list_size", None)  # fixed_size_list → 维度；变长 list 无固定维度，不校验
        if dim is not None and len(vector) != dim:
            log.warning(
                "vector search degraded: query dim %d != table dim %d (embedder fallback?), vector recall disabled for this query",
                len(vector), dim,
            )
            return False
        return True

    def _vector_search(self, t, vector: list[float], limit: int, source_ids: list[str] | None = None) -> list[dict]:
        """显式 cosine 度量（LanceDB 默认度量不能靠隐式假设），供三个 search_* 共用。"""
        query = t.search(vector).metric("cosine")
        if source_ids is not None:
            if not source_ids:
                return []
            ids = ",".join("'" + sid.replace("'", "''") + "'" for sid in source_ids)
            query = query.where(f"source_id IN ({ids})", prefilter=True)
        return query.limit(limit).to_list()

    def search_segments(self, vector: list[float], k: int = 20, source_ids: list[str] | None = None) -> list[dict]:
        t = self._table("segments")
        if t.count_rows() == 0:
            return []
        if not self._query_dim_ok(t, vector):
            return []
        return self._vector_search(t, vector, k, source_ids=source_ids)

    def upsert_note_sections(self, rows: list[dict]) -> None:
        """小节向量表沿用 segments schema，source_id 在此表中表示 note_id。"""
        if rows:
            self._replace(self._table("note_sections"), rows)

    def delete_note_sections(self, ids: list[str]) -> None:
        if not ids or not self.has_table("note_sections"):
            return
        with self._lock:
            self.db.open_table("note_sections").delete(f"id IN ({','.join(repr(i) for i in ids)})")

    def search_note_sections(self, vector: list[float], k: int = 10, note_ids: list[str] | None = None) -> list[dict]:
        if note_ids == [] or not self.has_table("note_sections"):
            return []
        t = self.db.open_table("note_sections")
        if t.count_rows() == 0 or not self._query_dim_ok(t, vector):
            return []
        return self._vector_search(t, vector, k, source_ids=note_ids)

    def upsert_notes(self, rows: list[dict]) -> None:
        """rows: [{id, vector, title}]"""
        if not rows:
            return
        self._replace(self._ensure_kv_table("notes"), rows)

    def delete_notes(self, ids: list[str]) -> None:
        if not ids or "notes" not in self._tables():
            return
        t = self.db.open_table("notes")
        with self._lock:
            t.delete(f"id IN ({','.join(repr(i) for i in ids)})")

    def search_notes(self, vector: list[float], k: int = 10) -> list[dict]:
        if "notes" not in self._tables():
            return []
        t = self.db.open_table("notes")
        if t.count_rows() == 0:
            return []
        if not self._query_dim_ok(t, vector):
            return []
        return self._vector_search(t, vector, k)

    def upsert_titles(self, rows: list[dict]) -> None:
        """rows: [{id (source_id), vector, title}]"""
        if not rows:
            return
        self._replace(self._ensure_kv_table("titles"), rows)

    def search_titles(self, vector: list[float], k: int = 5) -> list[dict]:
        if "titles" not in self._tables():
            return []
        t = self.db.open_table("titles")
        if t.count_rows() == 0:
            return []
        if not self._query_dim_ok(t, vector):
            return []
        return self._vector_search(t, vector, k)

    def delete_titles(self, ids: list[str]) -> None:
        if not ids or "titles" not in self._tables():
            return
        t = self.db.open_table("titles")
        with self._lock:
            t.delete(f"id IN ({','.join(repr(i) for i in ids)})")


_store: VectorStore | None = None


def get_vector_store() -> VectorStore:
    global _store
    if _store is None:
        _store = VectorStore(settings.data_dir)
    return _store
