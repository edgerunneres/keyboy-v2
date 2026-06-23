from __future__ import annotations

import json
import re
from typing import Any

from . import citations
from . import database as db
from . import embeddings


WEIGHT_SCORE = {"S": 14.0, "A": 10.0, "B": 7.0, "C": 4.0, "D": 2.0, "E": 0.5, "F": 0.0}
STOP_TERMS = {
    "以及", "或者", "一个", "一种", "进行", "通过", "可以", "需要", "包括", "主要", "系统",
    "课程", "考试", "资料", "老师", "学生", "内容", "学习", "复习", "要求", "相关", "中的",
}


def tokenize(text: str, limit: int = 24) -> list[str]:
    tokens = re.findall(r"[A-Za-z][A-Za-z0-9+#./-]{1,}", text or "")
    for seq in re.findall(r"[\u4e00-\u9fff]+", text or ""):
        if len(seq) <= 8:
            tokens.append(seq)
        for size in (4, 3, 2):
            if len(seq) >= size:
                tokens.extend(seq[i : i + size] for i in range(0, len(seq) - size + 1))
    cleaned = []
    for token in tokens:
        if token in STOP_TERMS:
            continue
        lowered = token.lower()
        if lowered not in {item.lower() for item in cleaned}:
            cleaned.append(token)
        if len(cleaned) >= limit:
            break
    return cleaned


def _base_chunk_query(where: str = "", order: str = "") -> str:
    return f"""
        SELECT c.id, c.material_id, c.course_id, c.document_page_id, c.ordinal,
               c.page_number, c.slide_number, c.section_title, c.char_start, c.char_end,
               c.content_hash, c.text, c.token_count,
               m.filename, m.material_type, m.weight_level
        FROM Chunk c
        JOIN Material m ON m.id = c.material_id
        {where}
        {order}
    """


def _fts_query(tokens: list[str]) -> str:
    safe = []
    for token in tokens[:8]:
        normalized = re.sub(r"[^\w\u4e00-\u9fff+#./-]", " ", token).strip()
        if normalized:
            safe.append(f'"{normalized}"')
    return " OR ".join(safe)


def _search_fts(course_id: str, tokens: list[str], limit: int) -> list[dict[str, Any]]:
    if not tokens:
        return []
    query = _fts_query(tokens)
    if not query:
        return []
    try:
        return db.query_all(
            """
            SELECT c.id, c.material_id, c.course_id, c.document_page_id, c.ordinal,
                   c.page_number, c.slide_number, c.section_title, c.char_start, c.char_end,
                   c.content_hash, c.text, c.token_count,
                   m.filename, m.material_type, m.weight_level,
                   bm25(ChunkFTS) AS bm25_score
            FROM ChunkFTS
            JOIN Chunk c ON c.id = ChunkFTS.chunk_id
            JOIN Material m ON m.id = c.material_id
            WHERE ChunkFTS MATCH ? AND c.course_id = ?
            ORDER BY bm25_score
            LIMIT ?
            """,
            (query, course_id, max(limit, 20)),
        )
    except Exception:
        return []


def _search_keyword(course_id: str, tokens: list[str], limit: int) -> list[dict[str, Any]]:
    rows = db.query_all(
        _base_chunk_query(
            "WHERE c.course_id = ?",
            """
            ORDER BY
                CASE COALESCE(m.weight_level, 'C')
                    WHEN 'S' THEN 1 WHEN 'A' THEN 2 WHEN 'B' THEN 3
                    WHEN 'C' THEN 4 WHEN 'D' THEN 5 WHEN 'E' THEN 6 ELSE 7
                END,
                COALESCE(c.ordinal, c.page_number, 9999)
            LIMIT 180
            """,
        ),
        (course_id,),
    )
    if not tokens:
        return rows[:limit]
    candidates = []
    for idx, row in enumerate(rows):
        haystack = f"{row.get('filename') or ''} {row.get('section_title') or ''} {row.get('text') or ''}".lower()
        token_hits = sum(1 for token in tokens if token.lower() in haystack)
        exact_hits = sum(1 for token in tokens if token and token in (row.get("text") or ""))
        if token_hits or exact_hits:
            item = dict(row)
            item["_keyword_hits"] = token_hits + exact_hits
            item["_source_order"] = idx
            candidates.append(item)
    return candidates[: max(limit, 20)]


def _embedding_row(conn, chunk_id: str, model: str, content_hash: str) -> dict[str, Any] | None:
    cur = conn.execute(
        """
        SELECT id FROM ChunkEmbedding
        WHERE chunk_id = ? AND model = ? AND content_hash = ?
        LIMIT 1
        """,
        (chunk_id, model, content_hash),
    )
    row = cur.fetchone()
    return dict(row) if row else None


def _store_chunk_embedding(chunk: dict[str, Any], vector: list[float], meta: dict[str, Any], *, conn=None) -> str | None:
    text = chunk.get("text") or ""
    if not text or not vector:
        return None
    content_hash = chunk.get("content_hash") or embeddings.content_hash(text)
    model = meta.get("model") or embeddings.LOCAL_EMBEDDING_MODEL
    provider = meta.get("provider") or "local"
    dimension = int(meta.get("dimension") or len(vector))

    owns_connection = conn is None
    if owns_connection:
        conn = db.get_connection()
    try:
        existing = _embedding_row(conn, chunk.get("id"), model, content_hash)
        if existing:
            return existing["id"]
        embedding_id = db.generate_id()
        conn.execute(
            """
            INSERT INTO ChunkEmbedding (
                id, chunk_id, course_id, model, provider, dimension, vector_json, content_hash
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                embedding_id,
                chunk.get("id"),
                chunk.get("course_id"),
                model,
                provider,
                dimension,
                json.dumps(vector, ensure_ascii=False),
                content_hash,
            ),
        )
        conn.execute("UPDATE Chunk SET embedding_id = ? WHERE id = ?", (embedding_id, chunk.get("id")))
        if owns_connection:
            conn.commit()
        return embedding_id
    except Exception:
        if owns_connection:
            conn.rollback()
        raise
    finally:
        if owns_connection:
            conn.close()


def insert_chunk_embedding(chunk: dict[str, Any], *, conn=None, force_local: bool = True) -> str | None:
    text = chunk.get("text") or ""
    if not text:
        return None
    vectors, meta = embeddings.embed_texts([text], force_local=force_local)
    if not vectors:
        return None
    return _store_chunk_embedding(chunk, vectors[0], meta, conn=conn)


def _ensure_course_embeddings(course_id: str, *, model: str, force_local: bool, max_chunks: int = 240) -> dict[str, Any]:
    rows = db.query_all(
        _base_chunk_query(
            "WHERE c.course_id = ? AND COALESCE(c.text, '') != ''",
            "ORDER BY COALESCE(c.ordinal, c.page_number, 9999) LIMIT ?",
        ),
        (course_id, max_chunks),
    )
    missing = []
    conn = db.get_connection()
    try:
        for row in rows:
            content_hash = row.get("content_hash") or embeddings.content_hash(row.get("text") or "")
            if not _embedding_row(conn, row.get("id"), model, content_hash):
                item = dict(row)
                item["content_hash"] = content_hash
                missing.append(item)
    finally:
        conn.close()
    if not missing:
        return {"model": model, "created": 0, "available": len(rows)}

    created = 0
    batch_size = 12 if not force_local else 64
    for offset in range(0, len(missing), batch_size):
        batch = missing[offset : offset + batch_size]
        vectors, meta = embeddings.embed_texts([row.get("text") or "" for row in batch], force_local=force_local)
        if not vectors:
            continue
        if meta.get("model") != model:
            return {"model": meta.get("model"), "created": created, "available": len(rows), "model_switched": True}
        with db.transaction() as conn:
            for row, vector in zip(batch, vectors):
                if _store_chunk_embedding(row, vector, meta, conn=conn):
                    created += 1
    return {"model": model, "created": created, "available": len(rows)}


def _embedding_rows(course_id: str, model: str) -> list[dict[str, Any]]:
    return db.query_all(
        """
        SELECT c.id, c.material_id, c.course_id, c.document_page_id, c.ordinal,
               c.page_number, c.slide_number, c.section_title, c.char_start, c.char_end,
               c.content_hash, c.text, c.token_count,
               m.filename, m.material_type, m.weight_level,
               e.vector_json, e.model AS embedding_model, e.provider AS embedding_provider,
               e.dimension AS embedding_dimension
        FROM ChunkEmbedding e
        JOIN Chunk c ON c.id = e.chunk_id
        JOIN Material m ON m.id = c.material_id
        WHERE e.course_id = ? AND e.model = ?
        """,
        (course_id, model),
    )


def _search_vector(course_id: str, query: str, limit: int) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if not query.strip():
        return [], {"model": embeddings.LOCAL_EMBEDDING_MODEL, "provider": "local", "created": 0}
    query_vectors, query_meta = embeddings.embed_texts([query], force_local=False)
    if not query_vectors:
        query_vectors, query_meta = embeddings.embed_texts([query], force_local=True)
    model = query_meta.get("model") or embeddings.LOCAL_EMBEDDING_MODEL
    ensure_meta = _ensure_course_embeddings(
        course_id,
        model=model,
        force_local=not bool(query_meta.get("used_remote")),
    )
    rows = _embedding_rows(course_id, model)
    if not rows and query_meta.get("used_remote"):
        query_vectors, query_meta = embeddings.embed_texts([query], force_local=True)
        model = query_meta.get("model") or embeddings.LOCAL_EMBEDDING_MODEL
        ensure_meta = _ensure_course_embeddings(course_id, model=model, force_local=True)
        rows = _embedding_rows(course_id, model)

    query_vector = query_vectors[0] if query_vectors else []
    candidates = []
    for row in rows:
        try:
            vector = [float(value) for value in json.loads(row.get("vector_json") or "[]")]
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        score = embeddings.cosine(query_vector, vector)
        if score <= 0:
            continue
        item = dict(row)
        item["vector_score"] = round(score, 5)
        item["_embedding_model"] = model
        item["_embedding_provider"] = query_meta.get("provider") or "local"
        candidates.append(item)
    candidates.sort(key=lambda item: item.get("vector_score") or 0, reverse=True)
    meta = {
        "model": model,
        "provider": query_meta.get("provider") or "local",
        "used_remote": bool(query_meta.get("used_remote")),
        "created": ensure_meta.get("created", 0),
        "available": ensure_meta.get("available", len(rows)),
    }
    return candidates[: max(limit, 20)], meta


def _score(row: dict[str, Any], tokens: list[str]) -> float:
    weight = WEIGHT_SCORE.get((row.get("weight_level") or "C").upper(), 4.0)
    text = f"{row.get('filename') or ''} {row.get('section_title') or ''} {row.get('text') or ''}".lower()
    token_score = 0.0
    for token in tokens:
        if not token:
            continue
        if token.lower() in text:
            token_score += 6.0 if re.search(r"[\u4e00-\u9fff]", token) else 3.0
    bm25 = row.get("bm25_score")
    bm25_boost = max(0.0, min(6.0, -float(bm25))) if bm25 is not None else 0.0
    vector_boost = max(0.0, float(row.get("vector_score") or 0)) * 18.0
    exact_boost = 4.0 if tokens and any(token.lower() in text for token in tokens[:3]) else 0.0
    return round(weight + token_score + bm25_boost + vector_boost + exact_boost + float(row.get("_keyword_hits") or 0), 3)


def _merge_candidate(merged: dict[str, dict[str, Any]], row: dict[str, Any], source: str) -> None:
    chunk_id = row.get("id")
    if not chunk_id:
        return
    current = merged.setdefault(chunk_id, dict(row))
    sources = set(current.get("_retrieval_sources") or [])
    sources.add(source)
    current["_retrieval_sources"] = sorted(sources)
    for key in ("bm25_score", "vector_score", "_keyword_hits"):
        if row.get(key) is None:
            continue
        if current.get(key) is None or float(row.get(key) or 0) > float(current.get(key) or 0):
            current[key] = row.get(key)
    for key in ("embedding_model", "embedding_provider", "embedding_dimension", "_embedding_model", "_embedding_provider"):
        if row.get(key) and not current.get(key):
            current[key] = row.get(key)


def _diversify(ranked: list[dict[str, Any]], limit: int, *, max_per_material: int = 2) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    counts: dict[str, int] = {}
    for row in ranked:
        material_id = row.get("material_id") or row.get("filename") or "unknown"
        if counts.get(material_id, 0) >= max_per_material:
            continue
        selected.append(row)
        counts[material_id] = counts.get(material_id, 0) + 1
        if len(selected) >= limit:
            return selected
    for row in ranked:
        if row not in selected:
            selected.append(row)
        if len(selected) >= limit:
            break
    return selected


def search_course(course_id: str, query: str, *, limit: int = 6, mode: str = "hybrid", filters: dict[str, Any] | None = None) -> dict[str, Any]:
    query = (query or "").strip()
    mode = mode if mode in {"hybrid", "fts", "keyword", "vector"} else "hybrid"
    tokens = tokenize(query)
    fts_rows = _search_fts(course_id, tokens, limit * 5) if mode in {"hybrid", "fts"} else []
    keyword_rows = _search_keyword(course_id, tokens, limit * 5) if mode in {"hybrid", "keyword"} else []
    vector_rows, vector_meta = _search_vector(course_id, query, limit * 5) if mode in {"hybrid", "vector"} else ([], {})

    merged: dict[str, dict[str, Any]] = {}
    for row in fts_rows:
        _merge_candidate(merged, row, "fts")
    for row in keyword_rows:
        _merge_candidate(merged, row, "keyword")
    for row in vector_rows:
        _merge_candidate(merged, row, "vector")

    ranked = []
    for row in merged.values():
        row["retrieval_score"] = _score(row, tokens)
        ranked.append(row)
    ranked.sort(key=lambda item: (item.get("retrieval_score") or 0, -int(item.get("ordinal") or 0)), reverse=True)
    ranked = _diversify(ranked, limit)

    retrieval_run_id = db.generate_id()
    result_preview = [
        {
            "chunk_id": row.get("id"),
            "material": row.get("filename"),
            "page": row.get("page_number"),
            "slide": row.get("slide_number"),
            "score": row.get("retrieval_score"),
            "vector_score": row.get("vector_score"),
            "sources": row.get("_retrieval_sources") or [],
            "weight": row.get("weight_level"),
        }
        for row in ranked
    ]
    db.execute(
        """
        INSERT INTO RetrievalRun (id, course_id, query, mode, filters_json, candidate_count, result_json)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            retrieval_run_id,
            course_id,
            query,
            mode,
            json.dumps(filters or {}, ensure_ascii=False),
            len(merged),
            json.dumps(
                {
                    "results": result_preview,
                    "meta": {
                        "ranker": "hybrid-bm25-keyword-vector-v1",
                        "vector": vector_meta,
                        "source_counts": {
                            "fts": len(fts_rows),
                            "keyword": len(keyword_rows),
                            "vector": len(vector_rows),
                        },
                    },
                },
                ensure_ascii=False,
            ),
        ),
    )
    verified_citations = [
        citations.citation_from_chunk(course_id, retrieval_run_id, row)
        for row in ranked
    ]
    return {
        "retrieval_run_id": retrieval_run_id,
        "query": query,
        "mode": mode,
        "tokens": tokens,
        "chunks": ranked,
        "citations": verified_citations,
        "candidate_count": len(merged),
        "retrieval_meta": {
            "ranker": "hybrid-bm25-keyword-vector-v1",
            "vector": vector_meta,
            "source_counts": {
                "fts": len(fts_rows),
                "keyword": len(keyword_rows),
                "vector": len(vector_rows),
            },
            "diversity": {"max_per_material": 2},
        },
    }


def insert_chunk_fts(chunk: dict[str, Any], *, filename: str = "", conn=None, strict: bool = True) -> None:
    try:
        params = (
            chunk.get("id"),
            chunk.get("course_id"),
            chunk.get("material_id"),
            filename,
            chunk.get("section_title") or "",
            chunk.get("text") or "",
        )
        sql = (
            """
            INSERT INTO ChunkFTS (chunk_id, course_id, material_id, filename, section_title, text)
            VALUES (?, ?, ?, ?, ?, ?)
            """
        )
        if conn is not None:
            conn.execute(sql, params)
        else:
            db.execute(sql, params)
    except Exception:
        if strict:
            raise
