from __future__ import annotations

import json
from typing import Any

from . import citations
from . import database as db


IMPORTANCE_SCORE = {"S": 1.0, "A": 0.88, "B": 0.72, "C": 0.52, "D": 0.32, "E": 0.18, "F": 0.05}
IMPORTANCE_RANK = {"S": 0, "A": 1, "B": 2, "C": 3, "D": 4, "E": 5, "F": 6}


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _safe_json(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        parsed = json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default
    return parsed if isinstance(parsed, type(default)) else default


def _topic_rows(course_id: str) -> list[dict[str, Any]]:
    rows = db.query_all("SELECT * FROM Topic WHERE course_id = ? ORDER BY importance, created_at", (course_id,))
    for row in rows:
        row["source_refs"] = _safe_json(row.get("source_refs_json"), [])
        row["possible_question_types"] = _safe_json(row.get("possible_question_types_json"), [])
        row["common_mistakes"] = _safe_json(row.get("common_mistakes_json"), [])
        row["mastery_score"] = float(row.get("mastery_score") or 0)
    return rows


def _ref_key(ref: dict[str, Any]) -> tuple[str, str]:
    return (str(ref.get("chunk_id") or ""), str(ref.get("material_id") or ref.get("material") or ""))


def _coverage_for_refs(refs: list[dict[str, Any]]) -> tuple[float, str]:
    if not refs:
        return 0.0, "missing"
    base = max(IMPORTANCE_SCORE.get((ref.get("weight") or ref.get("weight_level") or "C").upper(), 0.42) for ref in refs)
    count_boost = min(0.22, max(0, len(refs) - 1) * 0.07)
    chunk_boost = 0.08 if any(ref.get("chunk_id") for ref in refs) else 0
    score = round(min(1.0, base + count_boost + chunk_boost), 3)
    if score >= 0.78:
        return score, "strong"
    if score >= 0.48:
        return score, "medium"
    return score, "weak"


def _evidence_from_ref(course_id: str, node_id: str, ref: dict[str, Any]) -> dict[str, Any]:
    quote = ref.get("quote") or ref.get("snippet") or ""
    chunk = None
    if ref.get("chunk_id"):
        chunk = db.query_one("SELECT text FROM Chunk WHERE id = ? AND course_id = ?", (ref.get("chunk_id"), course_id))
    verification = citations.verify_quote((chunk or {}).get("text") or quote, quote)
    ref_weight = (ref.get("weight") or ref.get("weight_level") or "C").upper()
    coverage = IMPORTANCE_SCORE.get(ref_weight, 0.42)
    return {
        "id": db.generate_id(),
        "course_id": course_id,
        "concept_node_id": node_id,
        "chunk_id": ref.get("chunk_id") or None,
        "material_id": ref.get("material_id") or None,
        "material": ref.get("material") or "资料",
        "page_number": ref.get("page") or ref.get("page_number") or 1,
        "weight_level": ref_weight,
        "quote": quote,
        "verifier_status": verification.get("status") or "source_ref",
        "coverage_score": round(coverage, 3),
    }


def _shared_ref_weight(left: dict[str, Any], right: dict[str, Any]) -> float:
    left_refs = {_ref_key(ref) for ref in left.get("source_refs") or [] if _ref_key(ref) != ("", "")}
    right_refs = {_ref_key(ref) for ref in right.get("source_refs") or [] if _ref_key(ref) != ("", "")}
    shared = left_refs & right_refs
    if not shared:
        return 0.0
    return min(1.0, 0.35 + len(shared) * 0.18)


def _relation_type(left: dict[str, Any], right: dict[str, Any], shared_weight: float) -> str:
    left_rank = IMPORTANCE_RANK.get((left.get("importance") or "C").upper(), 3)
    right_rank = IMPORTANCE_RANK.get((right.get("importance") or "C").upper(), 3)
    if left_rank < right_rank:
        return "supports"
    if right_rank < left_rank:
        return "depends_on"
    if shared_weight >= 0.55:
        return "co_evidence"
    return "related"


def sync_concept_graph(course_id: str) -> dict[str, Any]:
    topics = _topic_rows(course_id)
    with db.transaction() as conn:
        conn.execute("DELETE FROM ConceptEvidence WHERE course_id = ?", (course_id,))
        conn.execute("DELETE FROM ConceptRelation WHERE course_id = ?", (course_id,))
        conn.execute("DELETE FROM ConceptNode WHERE course_id = ?", (course_id,))

        node_by_topic: dict[str, dict[str, Any]] = {}
        for topic in topics:
            refs = topic.get("source_refs") or []
            coverage_score, confidence = _coverage_for_refs(refs)
            node_id = db.generate_id()
            metadata = {
                "summary": topic.get("summary") or "",
                "exam_answer_short": topic.get("exam_answer_short") or "",
                "exam_answer_full": topic.get("exam_answer_full") or "",
                "possible_question_types": topic.get("possible_question_types") or [],
                "common_mistakes": topic.get("common_mistakes") or [],
                "coverage_level": confidence,
            }
            conn.execute(
                """
                INSERT INTO ConceptNode (
                    id, course_id, topic_id, name, category, importance, mastery_score,
                    evidence_count, coverage_score, confidence, metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    node_id,
                    course_id,
                    topic.get("id"),
                    topic.get("name") or "未命名考点",
                    topic.get("category") or "核心考点",
                    (topic.get("importance") or "B").upper(),
                    topic.get("mastery_score") or 0,
                    len(refs),
                    coverage_score,
                    confidence,
                    _json_dumps(metadata),
                ),
            )
            node = {**topic, "node_id": node_id, "coverage_score": coverage_score, "confidence": confidence}
            node_by_topic[topic.get("id") or node_id] = node
            for ref in refs:
                evidence = _evidence_from_ref(course_id, node_id, ref)
                conn.execute(
                    """
                    INSERT INTO ConceptEvidence (
                        id, course_id, concept_node_id, chunk_id, material_id, material,
                        page_number, weight_level, quote, verifier_status, coverage_score
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        evidence["id"],
                        evidence["course_id"],
                        evidence["concept_node_id"],
                        evidence["chunk_id"],
                        evidence["material_id"],
                        evidence["material"],
                        evidence["page_number"],
                        evidence["weight_level"],
                        evidence["quote"],
                        evidence["verifier_status"],
                        evidence["coverage_score"],
                    ),
                )

        nodes = list(node_by_topic.values())
        relation_keys: set[tuple[str, str, str]] = set()
        for index, left in enumerate(nodes):
            for right in nodes[index + 1 :]:
                shared_weight = _shared_ref_weight(left, right)
                same_category = left.get("category") and left.get("category") == right.get("category")
                name_overlap = str(left.get("name") or "") in str(right.get("summary") or "") or str(right.get("name") or "") in str(left.get("summary") or "")
                if not shared_weight and not same_category and not name_overlap:
                    continue
                relation_type = _relation_type(left, right, shared_weight)
                weight = round(min(1.0, shared_weight + (0.15 if same_category else 0) + (0.12 if name_overlap else 0)), 3)
                source_id = left["node_id"]
                target_id = right["node_id"]
                if relation_type == "depends_on":
                    source_id, target_id = target_id, source_id
                key = (source_id, target_id, relation_type)
                if key in relation_keys:
                    continue
                relation_keys.add(key)
                conn.execute(
                    """
                    INSERT INTO ConceptRelation (
                        id, course_id, source_node_id, target_node_id, relation_type, weight, evidence_json
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        db.generate_id(),
                        course_id,
                        source_id,
                        target_id,
                        relation_type,
                        weight,
                        _json_dumps({"shared_evidence_weight": shared_weight, "same_category": bool(same_category)}),
                    ),
                )
    return get_concept_graph(course_id)


def get_concept_graph(course_id: str) -> dict[str, Any]:
    nodes = db.query_all("SELECT * FROM ConceptNode WHERE course_id = ? ORDER BY importance, coverage_score DESC, name", (course_id,))
    if not nodes and db.query_one("SELECT id FROM Topic WHERE course_id = ? LIMIT 1", (course_id,)):
        return sync_concept_graph(course_id)

    evidence_rows = db.query_all("SELECT * FROM ConceptEvidence WHERE course_id = ? ORDER BY coverage_score DESC, created_at", (course_id,))
    evidence_by_node: dict[str, list[dict[str, Any]]] = {}
    for item in evidence_rows:
        evidence_by_node.setdefault(item.get("concept_node_id"), []).append(item)

    for node in nodes:
        metadata = _safe_json(node.get("metadata_json"), {})
        node["metadata"] = metadata
        node["coverage_level"] = metadata.get("coverage_level") or node.get("confidence") or "missing"
        node["evidence"] = evidence_by_node.get(node.get("id"), [])[:4]
        node["next_actions"] = _node_actions(node)

    relations = db.query_all(
        """
        SELECT r.*, s.name AS source_name, t.name AS target_name
        FROM ConceptRelation r
        JOIN ConceptNode s ON s.id = r.source_node_id
        JOIN ConceptNode t ON t.id = r.target_node_id
        WHERE r.course_id = ?
        ORDER BY r.weight DESC, r.created_at
        """,
        (course_id,),
    )
    for relation in relations:
        relation["evidence"] = _safe_json(relation.get("evidence_json"), {})

    avg_coverage = round(sum(float(node.get("coverage_score") or 0) for node in nodes) / len(nodes), 3) if nodes else 0
    weak_nodes = [node for node in nodes if node.get("coverage_level") in {"weak", "missing"} or float(node.get("mastery_score") or 0) < 2.5]
    high_priority = [node for node in nodes if node.get("importance") in {"S", "A", "B"}]
    return {
        "nodes": nodes,
        "relations": relations,
        "summary": {
            "node_count": len(nodes),
            "relation_count": len(relations),
            "avg_coverage": avg_coverage,
            "strong_count": sum(1 for node in nodes if node.get("coverage_level") == "strong"),
            "weak_count": len(weak_nodes),
            "high_priority_count": len(high_priority),
        },
        "weak_nodes": weak_nodes[:8],
        "next_actions": _graph_actions(nodes, weak_nodes),
    }


def _node_actions(node: dict[str, Any]) -> list[dict[str, str]]:
    name = node.get("name") or "这个考点"
    return [
        {"type": "source-chat", "title": f"问 {name} 怎么考"},
        {"type": "practice", "title": "生成训练题"},
        {"type": "open-book", "title": "加入开卷索引"},
    ]


def _graph_actions(nodes: list[dict[str, Any]], weak_nodes: list[dict[str, Any]]) -> list[dict[str, str]]:
    if not nodes:
        return [{"type": "knowledge-map", "title": "先生成知识地图"}]
    actions = []
    if weak_nodes:
        actions.append({"type": "practice", "title": f"优先补 {len(weak_nodes)} 个薄弱概念"})
    if any(node.get("coverage_level") in {"weak", "missing"} for node in nodes):
        actions.append({"type": "materials", "title": "补充低覆盖考点资料"})
    actions.append({"type": "open-book", "title": "生成概念定位索引"})
    return actions
