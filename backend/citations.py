from __future__ import annotations

from typing import Any

from . import database as db


def compact_snippet(text: str, limit: int = 180) -> str:
    snippet = " ".join((text or "").split())
    if len(snippet) > limit:
        return snippet[:limit].rstrip()
    return snippet


def verify_quote(chunk_text: str, quote: str) -> dict[str, Any]:
    text = chunk_text or ""
    candidate = quote or ""
    if not candidate:
        return {"status": "missing_quote", "confidence": 0.0, "char_start": None, "char_end": None, "reason": "引用片段为空。"}
    start = text.find(candidate)
    if start >= 0:
        return {
            "status": "verified",
            "confidence": 1.0,
            "char_start": start,
            "char_end": start + len(candidate),
            "reason": "引用片段可在 chunk 原文中精确定位。",
        }
    normalized = " ".join(text.split())
    normalized_candidate = " ".join(candidate.split())
    start = normalized.find(normalized_candidate)
    if start >= 0:
        return {
            "status": "normalized_verified",
            "confidence": 0.82,
            "char_start": None,
            "char_end": None,
            "reason": "引用片段经空白归一化后可定位。",
        }
    return {"status": "unverified", "confidence": 0.25, "char_start": None, "char_end": None, "reason": "未在 chunk 原文中找到完整引用片段。"}


def citation_from_chunk(course_id: str, retrieval_run_id: str, chunk: dict[str, Any], *, snippet_limit: int = 180) -> dict[str, Any]:
    quote = compact_snippet(chunk.get("text") or "", snippet_limit)
    verification = verify_quote(chunk.get("text") or "", quote)
    citation_id = db.generate_id()
    db.execute(
        """
        INSERT INTO Citation (
            id, retrieval_run_id, course_id, chunk_id, material_id, quote,
            char_start, char_end, verifier_status, confidence, reason
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            citation_id,
            retrieval_run_id,
            course_id,
            chunk.get("id"),
            chunk.get("material_id"),
            quote,
            verification.get("char_start"),
            verification.get("char_end"),
            verification.get("status"),
            verification.get("confidence"),
            verification.get("reason"),
        ),
    )
    return {
        "id": citation_id,
        "citation_id": citation_id,
        "chunk_id": chunk.get("id"),
        "material_id": chunk.get("material_id"),
        "material": chunk.get("filename") or "未知资料",
        "material_type": chunk.get("material_type") or "其他资料",
        "weight": chunk.get("weight_level") or "C",
        "page": chunk.get("page_number") or 1,
        "page_number": chunk.get("page_number") or 1,
        "slide": chunk.get("slide_number"),
        "slide_number": chunk.get("slide_number"),
        "section_title": chunk.get("section_title") or "",
        "snippet": quote,
        "quote": quote,
        "char_start": chunk.get("char_start"),
        "char_end": chunk.get("char_end"),
        "verifier_status": verification.get("status"),
        "confidence": verification.get("confidence"),
        "reason": verification.get("reason"),
    }


def unsupported_claims_for_answer(answer_markdown: str, citations: list[dict[str, Any]]) -> list[str]:
    if citations:
        unverified = [item for item in citations if item.get("verifier_status") not in {"verified", "normalized_verified"}]
        if not unverified:
            return []
        return ["部分引用只能弱核验，建议打开来源片段复查。"]
    if "当前没有足够资料" in (answer_markdown or ""):
        return []
    return ["当前回答缺少可核验的上传资料引用。"]
