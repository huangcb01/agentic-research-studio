"""笔记 AI 生成 detached worker。"""

from __future__ import annotations

from app.workers import base


def run(note_id: str, job_id: str = "") -> dict:
    from app.core import db
    from app.notes import generator, sections, service

    md = service.read_note(note_id)
    if not md:
        raise ValueError("note not found")
    doc = sections.parse_note(md)
    title = str(doc.frontmatter.get("title") or note_id)
    source_ids = list(doc.frontmatter.get("source_ids") or [])
    if not source_ids:
        return {"note_id": note_id, "skipped": "no_sources"}
    new_md = generator.generate_note_md(title, source_ids, existing_md=md)
    service.persist_note(note_id, new_md, "ai")
    db.record_event("agent:note-writer", "note-generated", note_id, {"source_count": len(source_ids)})
    return {"note_id": note_id}


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(prog="app.workers.note")
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--note-id", required=True)
    args = parser.parse_args()
    base.run_job(args.job_id, lambda job_id="": run(args.note_id, job_id=job_id))
