"""Paseo 面板的全库问答：混合检索 + 来源片段引用。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.agents.prompts import GLOBAL_QA_SYS
from app.core import llm
from app.notes import anchors
from app.qa import retrieval

router = APIRouter()


@router.post("")
def ask(body: dict):
    question = (body.get("question") or "").strip()
    if not question:
        raise HTTPException(400, "question required")
    scope = body.get("scope") if isinstance(body.get("scope"), dict) else None
    hits = retrieval.search(question, k=8, scope=scope)
    if not hits:
        return {"answer": "库中没有足够依据回答这个问题。", "citations": [], "evidence": []}
    context = "\n".join(
        f"[[@src:{h['source_id']}#{h['seq']}]] {h['text'][:900]}" for h in hits
    )
    res = llm.get_strong().chat(
        [
            {"role": "system", "content": GLOBAL_QA_SYS},
            {"role": "user", "content": f"问题：{question}\n\n可用证据：\n{context}"},
        ],
        temperature=0.2,
        max_tokens=8192,
    )
    answer = anchors.sanitize(res.content or "库中没有足够依据回答这个问题。", [h["source_id"] for h in hits])
    citations = anchors.resolve(answer)
    evidence = [
        {"source_id": h["source_id"], "seq": h["seq"], "text": h["text"], "locator": h.get("locator") or "{}"}
        for h in hits
    ]
    return {"answer": answer, "citations": citations, "evidence": evidence}
