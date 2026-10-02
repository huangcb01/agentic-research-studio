"""BibTeX 导出：优先联网补齐（arXiv/Crossref/OpenLibrary），离线回退元数据构造，pybtex 标准化。"""

from __future__ import annotations

import re

import httpx

from app.core import db
from app.core.util import dumps, jloads, new_id, utcnow

# arXiv id：新式（2401.12345）/ 旧式（cs/0301001、q-bio.NC/0301001），允许尾部版本号 v\d+
_ARXIV_ID = re.compile(r"^(?:\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?$", re.IGNORECASE)


def _get(url: str, **kw) -> httpx.Response:
    r = httpx.get(url, timeout=20, follow_redirects=True, **kw)
    r.raise_for_status()
    return r


def _arxiv(arxiv_id: str) -> dict:
    import xml.etree.ElementTree as ET

    r = _get(f"https://export.arxiv.org/api/query?id_list={arxiv_id}")
    ns = {"a": "http://www.w3.org/2005/Atom"}
    e = ET.fromstring(r.text).find("a:entry", ns) if r.text else None
    if e is None:
        return {}
    title = " ".join((e.findtext("a:title", default="", namespaces=ns) or "").split())
    authors = "; ".join(
        (a.findtext("a:name", default="", namespaces=ns) or "") for a in e.findall("a:author", ns)
    )
    year = (e.findtext("a:published", default="", namespaces=ns) or "")[:4]
    summary = " ".join((e.findtext("a:summary", default="", namespaces=ns) or "").split())
    return {"title": title, "author": authors, "year": year, "abstract": summary, "url": f"https://arxiv.org/abs/{arxiv_id}"}


def _doi(doi: str) -> dict:
    r = _get(f"https://api.crossref.org/works/{doi}")
    j = (r.json() or {}).get("message", {})
    title = (j.get("title") or [""])[0]
    authors = "; ".join(
        f"{a.get('given', '')} {a.get('family', '')}".strip() for a in j.get("author", [])
    )
    year = str((j.get("issued", {}).get("date-parts") or [["?"]])[0][0])
    venue = (j.get("container-title") or [""])[0]
    return {"title": title, "author": authors, "year": year, "venue": venue, "doi": doi}


def _isbn(isbn: str) -> dict:
    r = _get(f"https://openlibrary.org/isbn/{isbn}.json")
    j = r.json() or {}
    return {
        "title": j.get("title", ""),
        "author": "; ".join(a.get("name", "") for a in j.get("authors", [])),
        "year": str(j.get("first_publish_year") or ""),
        "publisher": (j.get("publishers") or [{}])[0].get("name", ""),
    }


def fetch_fields(source: dict) -> dict:
    ext = (source.get("external_id") or "").strip()
    fields = {"title": source.get("title") or "", "author": source.get("authors") or ""}
    try:
        if _ARXIV_ID.match(ext) or ext.lower().startswith("arxiv:"):
            aid = re.sub(r"(?i)^arxiv:", "", ext)
            aid = re.sub(r"(?i)v\d+$", "", aid)
            fields.update(_arxiv(aid))  # 旧式 id 以完整形式调用（export API 的 id_list 接受）
        elif ext.lower().startswith("10."):
            fields.update({k: v for k, v in _doi(ext).items() if v})
        elif re.match(r"^97[89]\d{10}$", ext.replace("-", "")):
            fields.update({k: v for k, v in _isbn(ext.replace("-", "")).items() if v})
    except Exception:  # 离线/网络失败 → 用元数据兜底
        pass
    if not fields.get("url"):
        fields["url"] = source.get("url") or ""
    return fields


def _key(fields: dict) -> str:
    first = (fields.get("author") or fields.get("title") or "ref").split(";")[0].strip().split()
    surname = re.sub(r"[^a-zA-Z]", "", (first[-1] if first else "ref")).lower()
    year = re.sub(r"[^0-9]", "", str(fields.get("year") or "")) or "nd"
    return f"{surname or 'ref'}{year}"


def _etype(fields: dict, source: dict) -> str:
    stype = source.get("type")
    if stype == "textbook" or fields.get("publisher"):
        return "book"
    if source.get("external_id", "").lower().startswith("10."):
        return "article"
    return "article"


def to_bibtex(fields: dict, source: dict) -> str:
    etype = _etype(fields, source)
    allowed = {"title", "author", "year", "month", "journal", "booktitle", "publisher", "url", "doi", "abstract", "eprint", "archivePrefix"}
    clean = {k: v for k, v in fields.items() if v and k in allowed}
    if etype == "article" and not clean.get("journal"):
        clean["journal"] = fields.get("venue") or "arXiv preprint"
    ext = fields.get("external_id") or ""
    if ext and not ext.lower().startswith("10."):
        clean["eprint"] = ext
        clean["archivePrefix"] = "arXiv"
    clean = {k: v for k, v in clean.items() if v}
    try:
        import pybtex.database as bdb

        entry = bdb.Entry(etype, fields=clean, id=_key(fields))
        return str(bdb.BibliographyData(entries=[entry])).strip()
    except Exception:
        inner = ",\n  ".join(f"{k} = {{{v}}}" for k, v in clean.items())
        return f"@{etype}{{{_key(fields)},\n  {inner}\n}}"


def resolve(source_id: str, refresh: bool = False) -> str:
    """取缓存或（re）生成 BibTeX 并写 bibliography 表。

    refresh=True：manual/verified（人工编辑）条目不被重抓覆盖；否则删除旧行后重新生成
    （upsert 语义，行数恒定，避免无界增长）。
    """
    if not refresh:
        row = db.one("SELECT fields, entry_type, bib_key, status FROM bibliography WHERE source_id=? ORDER BY updated_at DESC LIMIT 1", (source_id,))
        if row and row["status"] in {"auto", "verified", "manual"}:
            return _render_cached(row)
    else:
        row = db.one(
            "SELECT fields, entry_type, bib_key, status FROM bibliography WHERE source_id=? AND status IN ('manual','verified') LIMIT 1",
            (source_id,),
        )
        if row:
            return _render_cached(row)
        db.x("DELETE FROM bibliography WHERE source_id=?", (source_id,))
    source = db.one("SELECT * FROM sources WHERE id=?", (source_id,))
    if not source:
        return ""
    fields = fetch_fields(source)
    bib = to_bibtex(fields, source)
    db.x(
        "INSERT INTO bibliography(id, source_id, external_ref, bib_key, entry_type, fields, status, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (
            new_id("bib_"),
            source_id,
            source.get("external_id") or "",
            _key(fields),
            _etype(fields, source),
            dumps(fields),
            "auto",
            utcnow(),
        ),
    )
    return bib


def _render_cached(row: dict) -> str:
    try:
        import pybtex.database as bdb

        entry = bdb.Entry(row["entry_type"] or "misc", fields=jloads(row["fields"], {}), id=row["bib_key"] or "ref")
        return str(bdb.BibliographyData(entries=[entry])).strip()
    except Exception:
        return jloads(row["fields"], {}).get("title", "")


def export(scope: dict | None = None) -> str:
    """按范围导出合并 .bib。scope: {source_ids?: [...], note_ids?: [...], category_id?: str, all?: bool}"""
    scope = scope or {"all": True}
    conds, args = [], []
    if scope.get("all"):
        pass
    else:
        if scope.get("source_ids"):
            conds.append("s.id IN (%s)" % ",".join("?" * len(scope["source_ids"])))
            args += scope["source_ids"]
        if scope.get("note_ids"):
            conds.append("s.id IN (SELECT json_each.value FROM notes n, json_each(n.source_ids) WHERE n.id IN (%s))" % ",".join("?" * len(scope["note_ids"])))
            args += scope["note_ids"]
        if scope.get("category_id"):
            conds.append(
                "s.id IN (SELECT item_id FROM category_items WHERE category_id=? AND item_kind='source')"
            )
            args.append(scope["category_id"])
    where = (" WHERE " + " AND ".join(conds)) if conds else ""
    # 外层表须带别名 s：各条件均引用 s.id（json_each 子查询本身不变）
    rows = db.q(f"SELECT s.id FROM sources s{where}", tuple(args))
    parts = [resolve(r["id"]) for r in rows]
    return "\n\n".join(p for p in parts if p).strip() + ("\n" if rows else "")
