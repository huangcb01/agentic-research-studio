"""导出：标准化 BibTeX（按范围）+ 笔记 zip + 全量备份 zip。"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import Response

from app.core import paths
from app.notes import bibtex

router = APIRouter()


def _zip_bytes(include: list[tuple[str, Path]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for arc, p in include:
            if p.is_file():
                z.write(p, arc)
    return buf.getvalue()


@router.post("/bib")
def export_bib(body: dict | None = None):
    scope = (body or {}).get("scope") or {"all": True}
    text = bibtex.export(scope)
    return Response(content=text + ("\n" if text else ""), media_type="application/x-bibtex",
                    headers={"Content-Disposition": "attachment; filename=kb.bib"})


@router.get("/notes")
def export_notes():
    nd = paths.notes_dir()
    files = [(f"notes/{p.relative_to(nd)}", p) for p in nd.rglob("*") if p.is_file() and ".git" not in p.parts]
    return Response(content=_zip_bytes(files), media_type="application/zip",
                    headers={"Content-Disposition": "attachment; filename=kb-notes.zip"})


@router.get("/backup")
def backup():
    root = paths.data_dir()
    files = []
    for sub in ("raw", "notes", "state"):
        d = root / sub
        if d.exists():
            for p in d.rglob("*"):
                if p.is_file() and ".git" not in p.parts and not p.name.endswith((".db-wal", ".db-shm")):
                    files.append((str(p.relative_to(root)), p))
    return Response(content=_zip_bytes(files), media_type="application/zip",
                    headers={"Content-Disposition": "attachment; filename=kb-backup.zip"})
