from __future__ import annotations

import datetime
import hashlib
import html
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from . import database as db
from . import citations as citation_utils
from . import retrieval as retrieval_engine
from .llm import LLMProvider


WEIGHT_ORDER = {"S": 0, "A": 1, "B": 2, "C": 3, "D": 4, "E": 5, "F": 6}
WEIGHT_LABELS = {
    "S": "老师考试通知/考试范围",
    "A": "老师课件/作业/实验要求",
    "B": "往年题/复习资料/本校资料",
    "C": "相近课程资料",
    "D": "其他高校资料",
    "E": "公开网络资料",
    "F": "模型自身补充",
}
KNOWN_TOPIC_TERMS = [
    "QGIS", "PostGIS", "PostgreSQL", "GeoServer", "WebGIS", "WMS", "WFS", "SLD",
    "开源GIS", "空间数据库", "空间索引", "空间分析", "坐标系", "投影", "栅格数据", "矢量数据",
    "需求分析", "用例图", "类图", "时序图", "状态图", "软件架构", "软件测试", "单元测试",
    "集成测试", "项目管理", "敏捷开发", "瀑布模型", "原型模型", "数据库", "数据结构",
    "操作系统", "计算机网络", "机器学习", "深度学习", "编译原理", "黑盒测试",
    "白盒测试", "等价类划分", "边界值分析", "判定表法", "因果图", "测试用例",
    "测试覆盖", "语句覆盖", "判定覆盖", "条件覆盖", "路径覆盖", "逻辑覆盖",
    "JUnit", "UML", "SQL", "Java", "JML", "需求规格", "功能测试", "回归测试",
]
STOP_TERMS = {
    "以及", "或者", "一个", "一种", "进行", "通过", "可以", "需要", "包括", "主要", "系统",
    "课程", "考试", "资料", "老师", "学生", "内容", "学习", "复习", "要求", "相关", "中的",
    "增加", "支持", "对象", "函数", "扩展", "作用", "步骤", "方法", "问题", "情况",
    "部分", "提交", "参考", "答案", "代码", "错误", "做法", "关系", "类型", "场景",
    "任务", "项目", "说明", "文件", "注意", "规范",
}
NOISE_TOPIC_TERMS = {
    "true", "false", "return", "public", "private", "protected", "static", "final", "void",
    "class", "new", "null", "boolean", "string", "int", "double", "float", "main", "args",
    "this", "self", "get", "set", "if", "else", "for", "while", "case", "break", "continue",
    "import", "package", "extends", "implements", "throws", "try", "catch", "finally",
    "rejected", "accepted", "success", "error", "creditok", "incomeok", "meetscriteria",
    "creditscore", "credit", "income", "score", "flag", "result", "status", "value",
    "sys", "user", "db", "actor", "alt", "opt", "loop", "activate", "deactivate",
    "usecase", "rectangle", "plantuml", "puml", "doc", "zip", "rar", "evaluate",
    "loanapply", "loanapprovalengine",
}
KNOWN_TOPIC_LOOKUP = {term.lower() for term in KNOWN_TOPIC_TERMS}
QUESTION_TYPE_PATTERNS = [
    ("填空题", ["填空题", "填空"]),
    ("选择题", ["选择题", "单选", "多选"]),
    ("判断题", ["判断题"]),
    ("名词解释", ["名词解释"]),
    ("简答题", ["简答题", "简答"]),
    ("分析题", ["分析题"]),
    ("综合题", ["综合题"]),
]


def safe_json_load(value: Any, default: Any) -> Any:
    if not value:
        return default
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return default


def json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def compact_snippet(text: str, limit: int = 180) -> str:
    snippet = re.sub(r"\s+", " ", text or "").strip()
    if len(snippet) > limit:
        return snippet[: limit - 1] + "…"
    return snippet


def is_noise_topic(name: str | None) -> bool:
    term = (name or "").strip()
    if not term:
        return True
    lowered = term.lower().strip("_-")
    if lowered in KNOWN_TOPIC_LOOKUP:
        return False
    if lowered in NOISE_TOPIC_TERMS:
        return True
    if re.fullmatch(r"\d+(?:\.\d+)?", lowered):
        return True
    has_chinese = bool(re.search(r"[\u4e00-\u9fff]", term))
    if has_chinese:
        return term in STOP_TERMS
    if len(term) <= 2:
        return True
    if re.fullmatch(r"[A-Z0-9_]{3,}", term):
        return True
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", term):
        if re.fullmatch(r"[a-z]{3,}", term) or re.fullmatch(r"[A-Z][a-z]{2,}", term):
            return True
        if re.search(r"[a-z][A-Z]", term):
            return True
        if lowered.endswith(("ok", "score", "flag", "result", "status", "value", "id", "name", "count")):
            return True
    return False


def classify_material(filename: str, text: str = "") -> tuple[str, str]:
    target = f"{filename} {text[:1200]}".lower()
    if any(key in target for key in ["考试通知", "考试范围", "考纲", "群通知", "闭卷", "开卷"]):
        return "考试通知/范围", "S"
    if any(key in target for key in ["往年", "真题", "试卷", "样题", "模拟题", "mock exam", "past exam"]):
        return "往年题/样题", "B"
    if any(key in target for key in ["作业", "实验", "课程设计", "答辩", "报告要求", "homework", "lab"]):
        return "作业/实验要求", "A"
    if any(key in target for key in ["ppt", "pptx", "课件", "第1讲", "第2讲", "第3讲", "lecture"]):
        return "老师PPT/课件", "A"
    if any(key in target for key in ["复习", "总结", "笔记", "review", "notes"]):
        return "复习资料", "B"
    if any(key in target for key in ["github", "gitee", "bilibili", "mooc", "知乎", "博客", "小红书"]):
        return "网络资料", "E"
    return "其他资料", "C"


def weight_rank(level: str | None) -> int:
    return WEIGHT_ORDER.get((level or "C").upper(), WEIGHT_ORDER["C"])


def load_chunks(course_id: str, limit: int = 80) -> list[dict[str, Any]]:
    return db.query_all(
        """
        SELECT c.id, c.material_id, c.document_page_id, c.ordinal,
               c.page_number, c.slide_number, c.section_title,
               c.char_start, c.char_end, c.content_hash, c.text, c.token_count,
               m.filename, m.material_type, m.weight_level
        FROM Chunk c
        JOIN Material m ON m.id = c.material_id
        WHERE c.course_id = ?
        ORDER BY
            CASE COALESCE(m.weight_level, 'C')
                WHEN 'S' THEN 1 WHEN 'A' THEN 2 WHEN 'B' THEN 3
                WHEN 'C' THEN 4 WHEN 'D' THEN 5 WHEN 'E' THEN 6 ELSE 7
            END,
            c.page_number
        LIMIT ?
        """,
        (course_id, limit),
    )


def source_ref_from_chunk(chunk: dict[str, Any], snippet_limit: int = 150) -> dict[str, Any]:
    return {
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
        "char_start": chunk.get("char_start"),
        "char_end": chunk.get("char_end"),
        "snippet": compact_snippet(chunk.get("text") or "", snippet_limit),
    }


def find_source_refs(topic_name: str, chunks: list[dict[str, Any]], limit: int = 3) -> list[dict[str, Any]]:
    if not chunks:
        return []
    name = (topic_name or "").lower()
    tokens = [t.lower() for t in re.findall(r"[A-Za-z][A-Za-z0-9+#./-]{1,}|[\u4e00-\u9fff]{2,6}", topic_name or "")]

    scored: list[tuple[int, int, dict[str, Any]]] = []
    for idx, chunk in enumerate(chunks):
        text = (chunk.get("text") or "").lower()
        score = 0
        if name and name in text:
            score += 10
        score += sum(2 for token in tokens if token and token in text)
        score += max(0, 6 - weight_rank(chunk.get("weight_level")))
        scored.append((score, -idx, chunk))
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [source_ref_from_chunk(chunk) for score, _, chunk in scored[:limit] if score > 0] or [
        source_ref_from_chunk(chunk) for _, _, chunk in scored[:limit]
    ]


def importance_from_refs(refs: list[dict[str, Any]], frequency: int = 1) -> str:
    levels = [ref.get("weight") for ref in refs]
    best = min((weight_rank(level) for level in levels), default=WEIGHT_ORDER["C"])
    if best <= WEIGHT_ORDER["S"]:
        return "S"
    if best <= WEIGHT_ORDER["A"]:
        return "A"
    if best <= WEIGHT_ORDER["B"] or frequency >= 3:
        return "B"
    return "C"


def infer_question_types(refs: list[dict[str, Any]], text: str = "") -> list[str]:
    joined = f"{text} " + " ".join(ref.get("snippet", "") for ref in refs)
    types = []
    for label, patterns in QUESTION_TYPE_PATTERNS:
        if any(pattern in joined for pattern in patterns) and label not in types:
            types.append(label)
    if not types:
        types = ["名词解释", "简答题"]
    if any(ref.get("weight") in {"S", "A"} for ref in refs) and "综合题" not in types:
        types.append("综合题")
    return types[:4]


def extract_topic_candidates(chunks: list[dict[str, Any]]) -> Counter[str]:
    counter: Counter[str] = Counter()
    for chunk in chunks:
        text = chunk.get("text") or ""
        weighted = max(1, 7 - weight_rank(chunk.get("weight_level")))
        lowered = text.lower()
        for term in KNOWN_TOPIC_TERMS:
            if term.lower() in lowered:
                boost = 5 if re.search(r"[\u4e00-\u9fff]", term) else 2
                counter[term] += weighted + boost
        for term in re.findall(r"[A-Za-z][A-Za-z0-9+#./-]{2,}", text):
            if is_noise_topic(term):
                continue
            counter[term] += weighted
        for term in re.findall(r"[\u4e00-\u9fff]{2,8}", text):
            if term in STOP_TERMS or len(term) < 2:
                continue
            if any(stop in term for stop in STOP_TERMS):
                continue
            if any(marker in term for marker in ["的", "了", "对", "和", "与"]) and term not in KNOWN_TOPIC_TERMS:
                continue
            if len(term) > 6 and term not in KNOWN_TOPIC_TERMS:
                continue
            if is_noise_topic(term):
                continue
            counter[term] += weighted
    return counter


def local_topics_from_chunks(course_id: str, limit: int = 8) -> list[dict[str, Any]]:
    chunks = load_chunks(course_id)
    if not chunks:
        return []
    candidates = extract_topic_candidates(chunks)
    if not candidates:
        candidates["核心概念"] = 1

    topics: list[dict[str, Any]] = []
    seen: set[str] = set()
    candidate_items = sorted(
        candidates.items(),
        key=lambda item: (0 if item[0].lower() in KNOWN_TOPIC_LOOKUP else 1, -item[1], item[0]),
    )
    for name, frequency in candidate_items[: limit * 4]:
        normalized = name.strip()
        if not normalized or normalized.lower() in seen or is_noise_topic(normalized):
            continue
        seen.add(normalized.lower())
        refs = find_source_refs(normalized, chunks, limit=3)
        question_types = infer_question_types(refs, normalized)
        first_ref = refs[0] if refs else {}
        importance = importance_from_refs(refs, frequency)
        summary = f"{normalized} 是本课程资料中反复出现的复习点，优先依据 {first_ref.get('material', '已上传资料')} 梳理定义、作用和应用场景。"
        topics.append(
            {
                "name": normalized,
                "category": "核心考点" if importance in {"S", "A"} else "基础知识",
                "importance": importance,
                "summary": summary,
                "exam_answer_short": f"{normalized}：先写清定义，再说明关键作用，最后结合课程资料中的应用流程作答。",
                "exam_answer_full": (
                    f"{normalized} 是当前资料中的{importance}级考点。考试作答时应包含：基本定义、"
                    "关键特征、与课程案例或工具流程的关系，并标明依据的老师资料。"
                ),
                "source_refs": refs,
                "possible_question_types": question_types,
                "common_mistakes": ["只背关键词但没有解释作用", "没有联系老师资料或实验流程", "综合题中漏写前后步骤"],
                "mastery_score": 0.0,
            }
        )
        if len(topics) >= limit:
            break
    return topics


def insert_topics(course_id: str, topics: list[dict[str, Any]]) -> list[dict[str, Any]]:
    inserted: list[dict[str, Any]] = []
    with db.transaction() as conn:
        conn.execute("DELETE FROM ConceptEvidence WHERE course_id = ?", (course_id,))
        conn.execute("DELETE FROM ConceptRelation WHERE course_id = ?", (course_id,))
        conn.execute("DELETE FROM ConceptNode WHERE course_id = ?", (course_id,))
        conn.execute(
            "DELETE FROM ReviewItem WHERE course_id = ? AND (topic_id IS NOT NULL OR item_type = 'topic')",
            (course_id,),
        )
        conn.execute("DELETE FROM Topic WHERE course_id = ?", (course_id,))

        for topic in topics:
            name = topic.get("name") or topic.get("topic") or "未命名知识点"
            if is_noise_topic(str(name)):
                continue
            topic_id = db.generate_id()
            normalized = {
                "id": topic_id,
                "name": name,
                "category": topic.get("category") or "核心考点",
                "importance": (topic.get("importance") or "B").upper(),
                "summary": topic.get("summary") or "",
                "exam_answer_short": topic.get("exam_answer_short") or topic.get("short_answer") or "",
                "exam_answer_full": topic.get("exam_answer_full") or topic.get("answer") or topic.get("summary") or "",
                "mastery_score": float(topic.get("mastery_score") or 0),
                "source_refs": topic.get("source_refs") or [],
                "possible_question_types": topic.get("possible_question_types") or ["简答"],
                "common_mistakes": topic.get("common_mistakes") or [],
            }
            conn.execute(
                """
                INSERT INTO Topic (
                    id, course_id, name, category, importance, summary, exam_answer_short,
                    exam_answer_full, mastery_score, source_refs_json,
                    possible_question_types_json, common_mistakes_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    topic_id,
                    course_id,
                    normalized["name"],
                    normalized["category"],
                    normalized["importance"],
                    normalized["summary"],
                    normalized["exam_answer_short"],
                    normalized["exam_answer_full"],
                    normalized["mastery_score"],
                    json_dumps(normalized["source_refs"]),
                    json_dumps(normalized["possible_question_types"]),
                    json_dumps(normalized["common_mistakes"]),
                ),
            )
            inserted.append(normalized)
    if inserted:
        from . import concept_graph

        concept_graph.sync_concept_graph(course_id)
    return inserted


def parse_topic_row(row: dict[str, Any]) -> dict[str, Any]:
    item = dict(row)
    item["source_refs"] = safe_json_load(item.get("source_refs_json"), [])
    item["possible_question_types"] = safe_json_load(item.get("possible_question_types_json"), [])
    item["common_mistakes"] = safe_json_load(item.get("common_mistakes_json"), [])
    item["mastery_score"] = float(item.get("mastery_score") or 0)
    return item


def parse_question_row(row: dict[str, Any]) -> dict[str, Any]:
    item = dict(row)
    item["q_type"] = item.get("type")
    item["scoring_points"] = safe_json_load(item.get("scoring_points_json"), [])
    item["common_mistakes"] = safe_json_load(item.get("common_mistakes_json"), [])
    item["source_refs"] = safe_json_load(item.get("source_refs_json"), [])
    item["topic_ids"] = safe_json_load(item.get("topic_ids_json"), [])
    return item


def topic_sort_key(topic: dict[str, Any]) -> tuple[int, str]:
    return (weight_rank(topic.get("importance")), topic.get("name") or "")


class CourseProfileAgent:
    def __init__(self, llm: LLMProvider):
        self.llm = llm

    def generate(self, course_id: str) -> dict[str, Any]:
        local = self._local_profile(course_id)
        materials = db.query_all("SELECT filename, material_type, weight_level, parsed_text FROM Material WHERE course_id = ?", (course_id,))
        if not materials:
            db.execute("UPDATE Course SET profile_json = ? WHERE id = ?", (json_dumps(local), course_id))
            return local

        context_text = ""
        for material in materials:
            text_preview = material["parsed_text"][:1800] if material.get("parsed_text") else ""
            context_text += (
                f"Document: {material['filename']}\n"
                f"Type: {material.get('material_type') or '未分类'} / Weight: {material.get('weight_level') or 'C'}\n"
                f"{text_preview}\n\n"
            )

        prompt = f"""你是高校课程复习规划专家。请根据上传资料生成课程画像。
必须体现：老师资料优先、考试通知最高权重、往年题次之、网络资料仅辅助。

资料片段：
{context_text}

请输出 strict JSON，包含：
{{
  "course_name": "课程名称",
  "exam_type": "开卷/闭卷/未知",
  "question_types": ["填空", "简答", "综合"],
  "core_topics": ["考点1", "考点2"],
  "teacher_preference": ["流程题", "应用分析"],
  "material_summary": {{"ppt_count": 0, "pdf_count": 0, "docx_count": 0, "past_exam_count": 0}},
  "risk_notes": ["风险提示"]
}}
"""
        parsed, result = self.llm.chat_json([{"role": "user", "content": prompt}], fallback=local, timeout=25)
        if not isinstance(parsed, dict):
            parsed = local
        profile = {**local, **parsed}
        profile["material_summary"] = {**local.get("material_summary", {}), **profile.get("material_summary", {})}
        profile.setdefault("risk_notes", local.get("risk_notes", []))
        profile["llm_used"] = result.used_remote_model

        db.execute("UPDATE Course SET profile_json = ? WHERE id = ?", (json_dumps(profile), course_id))
        return profile

    def _local_profile(self, course_id: str) -> dict[str, Any]:
        course = db.query_one("SELECT * FROM Course WHERE id = ?", (course_id,)) or {}
        materials = db.query_all("SELECT filename, file_type, material_type, weight_level, parsed_text FROM Material WHERE course_id = ?", (course_id,))
        text = "\n".join(material.get("parsed_text") or "" for material in materials)
        topic_names = [topic["name"] for topic in local_topics_from_chunks(course_id, limit=6)]

        summary = {
            "ppt_count": sum(1 for m in materials if (m.get("file_type") or "").lower() in {".ppt", ".pptx"}),
            "pdf_count": sum(1 for m in materials if (m.get("file_type") or "").lower() == ".pdf"),
            "docx_count": sum(1 for m in materials if (m.get("file_type") or "").lower() == ".docx"),
            "past_exam_count": sum(1 for m in materials if (m.get("material_type") or "").startswith("往年")),
            "notice_count": sum(1 for m in materials if (m.get("weight_level") or "") == "S"),
            "teacher_material_count": sum(1 for m in materials if (m.get("weight_level") or "") in {"S", "A"}),
        }
        question_types = [label for label, patterns in QUESTION_TYPE_PATTERNS if any(pattern in text for pattern in patterns)]
        if not question_types:
            question_types = ["名词解释", "简答", "综合题"]

        risk_notes = []
        if summary["notice_count"] == 0:
            risk_notes.append("未发现考试通知/考试范围，考点预测可信度中等。")
        if summary["past_exam_count"] == 0:
            risk_notes.append("未发现往年题，考试风格只能根据课件和作业推断。")
        if not materials:
            risk_notes.append("尚未上传课程资料，无法形成可靠课程画像。")
        if not risk_notes:
            risk_notes.append("老师资料覆盖较好，可优先围绕 S/A 级资料冲刺。")

        exam_type = course.get("exam_type") or ""
        if not exam_type:
            if "开卷" in text:
                exam_type = "开卷考试"
            elif "闭卷" in text:
                exam_type = "闭卷考试"
            else:
                exam_type = "未明确"

        return {
            "course_name": course.get("name") or "未知课程",
            "university": course.get("university") or "",
            "school_or_major": course.get("school") or course.get("major") or "",
            "teacher": course.get("teacher") or "",
            "exam_type": exam_type,
            "exam_date": course.get("exam_date") or "",
            "remaining_time": course.get("remaining_time") or "1天",
            "target_score": course.get("target_score") or "80+",
            "student_level": course.get("student_level") or "完全没学",
            "question_types": question_types,
            "core_topics": topic_names or ["核心概念"],
            "teacher_preference": ["流程题", "概念辨析", "综合应用"],
            "material_summary": summary,
            "risk_notes": risk_notes,
            "llm_used": False,
        }


class KnowledgeMapAgent:
    def __init__(self, llm: LLMProvider):
        self.llm = llm

    def generate(self, course_id: str) -> list[dict[str, Any]]:
        chunks = load_chunks(course_id)
        if not chunks:
            return []

        fallback = local_topics_from_chunks(course_id)
        context_text = "\n\n".join(
            f"[{chunk.get('weight_level') or 'C'}级 {chunk.get('filename')} p.{chunk.get('page_number')}] {compact_snippet(chunk.get('text') or '', 650)}"
            for chunk in chunks[:24]
        )

        prompt = f"""你是课程知识结构分析专家。请从资料片段中抽取适合考试复习的知识点。
必须输出证据来源，重要性只能是 S/A/B/C/D。S=考试通知明确要求，A=老师课件/作业高频，B=往年题或复习资料，C=了解即可。

资料：
{context_text}

输出 strict JSON 数组，每个对象包含：
{{
  "name": "知识点名称",
  "category": "所属模块",
  "importance": "A",
  "summary": "简短解释",
  "exam_answer_short": "考试压缩答案",
  "exam_answer_full": "展开答案模板",
  "possible_question_types": ["填空", "简答"],
  "common_mistakes": ["易错点"],
  "source_refs": [{{"material": "资料名", "page": 1, "weight": "A", "snippet": "证据摘录"}}]
}}
"""
        parsed, result = self.llm.chat_json([{"role": "user", "content": prompt}], fallback=fallback, timeout=12)
        if isinstance(parsed, dict):
            parsed = parsed.get("topics", fallback)
        if not isinstance(parsed, list) or not parsed:
            parsed = fallback

        normalized: list[dict[str, Any]] = []
        for topic in parsed[:10]:
            if not isinstance(topic, dict):
                continue
            name = topic.get("name") or topic.get("topic")
            if not name:
                continue
            if is_noise_topic(str(name)):
                continue
            refs = topic.get("source_refs") or find_source_refs(str(name), chunks)
            topic["source_refs"] = refs
            topic["importance"] = (topic.get("importance") or importance_from_refs(refs)).upper()
            topic["possible_question_types"] = topic.get("possible_question_types") or infer_question_types(refs, str(name))
            topic["common_mistakes"] = topic.get("common_mistakes") or ["没有写出定义", "没有联系课程资料", "综合题缺少步骤"]
            topic["exam_answer_short"] = topic.get("exam_answer_short") or f"{name}：写清定义、作用和课程应用。"
            topic["exam_answer_full"] = topic.get("exam_answer_full") or topic.get("summary") or topic["exam_answer_short"]
            normalized.append(topic)

        if not normalized:
            normalized = fallback

        return insert_topics(course_id, normalized)


class CrammingPlanAgent:
    def __init__(self, llm: LLMProvider):
        self.llm = llm

    def generate(self, course_id: str, remaining_time: str, target_score: str, student_level: str) -> str:
        course = db.query_one("SELECT profile_json FROM Course WHERE id = ?", (course_id,))
        profile = course["profile_json"] if course and course.get("profile_json") else "{}"
        topics = [parse_topic_row(row) for row in db.query_all("SELECT * FROM Topic WHERE course_id = ? ORDER BY importance", (course_id,))]

        prompt = f"""你是考试冲刺复习规划专家。
课程画像：{profile}
学生情况：剩余时间={remaining_time}, 目标分数={target_score}, 当前基础={student_level}
核心考点：{json_dumps([{"name": t["name"], "importance": t["importance"], "source_refs": t["source_refs"][:2]} for t in topics[:8]])}

生成 Markdown 格式的具体复习计划。必须体现有限时间最大化拿分，包含：
1. 总体策略
2. 分时段安排
3. S/A 级必看内容
4. 可以放弃或只浏览的内容
5. 最后冲刺清单
"""
        result = self.llm.chat([{"role": "user", "content": prompt}], timeout=30)
        if result.used_remote_model and result.text.strip():
            return result.text
        return self._local_plan(course_id, remaining_time, target_score, student_level)

    def _local_plan(self, course_id: str, remaining_time: str, target_score: str, student_level: str) -> str:
        course = db.query_one("SELECT name FROM Course WHERE id = ?", (course_id,)) or {"name": "本课程"}
        topics = [parse_topic_row(row) for row in db.query_all("SELECT * FROM Topic WHERE course_id = ? ORDER BY importance", (course_id,))]
        priority = [t for t in topics if t["importance"] in {"S", "A"}] or topics[:5]
        secondary = [t for t in topics if t["importance"] == "B"][:4]

        if "2" in (remaining_time or "") and "小时" in (remaining_time or ""):
            schedule = [
                "前 20 分钟：只看考试通知、范围和 A 级考点标题，明确题型和分值。",
                "中间 70 分钟：背诵 S/A 级考点的定义、作用、流程三段式答案。",
                "后 30 分钟：做 3 道简答/综合题，错的立即加入错题本。",
            ]
        elif "1天" in (remaining_time or "") or "1 天" in (remaining_time or ""):
            schedule = [
                "上午：扫一遍 S/A 级资料，建立考点清单和开卷定位关键词。",
                "下午：围绕 A 级考点做简答题和流程题，形成可背诵答案模板。",
                "晚上：只复盘错题、高频关键词和综合题步骤，生成考前打印包。",
            ]
        elif "3" in (remaining_time or ""):
            schedule = [
                "第 1 天：完成资料分级、课程画像和 A 级考点理解。",
                "第 2 天：按题型训练，集中练简答、分析和综合题。",
                "第 3 天：模拟卷 + 错题回炉 + 考前包打印。",
            ]
        else:
            schedule = [
                "前 40% 时间：按 S/A/B 级建立完整知识地图。",
                "中间 40% 时间：按题型训练并持续更新掌握度。",
                "最后 20% 时间：错题强化、开卷定位训练和考前包打印。",
            ]

        lines = [
            f"# {course.get('name') or '本课程'}冲刺计划",
            "",
            f"目标：{remaining_time or '1天'}内冲刺 {target_score or '80+'}；当前基础：{student_level or '完全没学'}。",
            "",
            "## 总体策略",
            "不要平均阅读所有资料。优先看 S/A 级老师资料和考试通知，用题型训练检验是否能输出答案。",
            "",
            "## 时间安排",
        ]
        lines.extend(f"- {item}" for item in schedule)
        lines.extend(["", "## 必看考点"])
        lines.extend(f"- [{t['importance']}] {t['name']}：{t['exam_answer_short']}" for t in priority[:6])
        if secondary:
            lines.extend(["", "## 应看但不纠缠"])
            lines.extend(f"- [{t['importance']}] {t['name']}" for t in secondary)
        lines.extend(
            [
                "",
                "## 建议放弃或只浏览",
                "- 没有老师资料支撑、没有出现在作业/往年题中的边缘概念。",
                "- 纯网络资料只用于补基础，不作为考试答案主要依据。",
                "",
                "## 最后 2 小时清单",
                "- 背 S/A 级考点压缩答案。",
                "- 重做 Teach-back 低于 7 分的题。",
                "- 打印考前包，标出开卷定位关键词和页码。",
            ]
        )
        return "\n".join(lines)


class PracticeAgent:
    def __init__(self, llm: LLMProvider):
        self.llm = llm

    def generate(self, course_id: str) -> list[dict[str, Any]]:
        topics = [parse_topic_row(row) for row in db.query_all("SELECT * FROM Topic WHERE course_id = ? ORDER BY importance LIMIT 8", (course_id,))]
        if not topics and load_chunks(course_id):
            topics = KnowledgeMapAgent(self.llm).generate(course_id)

        topic_context = json_dumps(
            [
                {
                    "id": topic["id"],
                    "name": topic["name"],
                    "importance": topic["importance"],
                    "source_refs": topic["source_refs"][:2],
                    "answer": topic.get("exam_answer_short"),
                }
                for topic in topics[:6]
            ]
        )
        fallback = self._local_questions(course_id, topics)
        prompt = f"""根据以下核心知识点生成考试训练题。
必须按题型训练，答案必须包含资料来源和评分点。
知识点：{topic_context}

输出 strict JSON 数组，每个对象包含：
{{
  "type": "简答题",
  "difficulty": "medium",
  "question_text": "题目内容",
  "answer_full": "完整答案，含资料出处",
  "answer_short": "背诵版答案",
  "scoring_points": ["得分点1", "得分点2"],
  "common_mistakes": ["易错点"],
  "topic_ids": ["topic_id"],
  "source_refs": [{{"material": "资料名", "page": 1, "weight": "A"}}]
}}
"""
        parsed, _ = self.llm.chat_json([{"role": "user", "content": prompt}], fallback=fallback, timeout=30)
        if isinstance(parsed, dict):
            parsed = parsed.get("questions", fallback)
        if not isinstance(parsed, list) or not parsed:
            parsed = fallback
        return self._insert_questions(course_id, parsed)

    def _local_questions(self, course_id: str, topics: list[dict[str, Any]]) -> list[dict[str, Any]]:
        questions: list[dict[str, Any]] = []
        selected = topics[:4]
        for topic in selected[:3]:
            refs = topic.get("source_refs", [])
            source_text = "；".join(f"{ref.get('weight')}级 {ref.get('material')} p.{ref.get('page')}" for ref in refs[:2]) or "已上传资料"
            questions.append(
                {
                    "type": "简答题",
                    "difficulty": "medium" if topic.get("importance") in {"A", "B"} else "hard",
                    "question_text": f"简述 {topic['name']} 的定义、作用以及在本课程中的应用。",
                    "answer_full": (
                        f"{topic['name']} 是本课程的{topic.get('importance', 'B')}级考点。答题时先写定义，"
                        f"再说明作用，最后结合课程中的应用流程或案例。主要依据：{source_text}。"
                    ),
                    "answer_short": topic.get("exam_answer_short") or f"{topic['name']}：定义 + 作用 + 应用。",
                    "scoring_points": ["写出定义", "说明作用", "联系课程资料或实验流程", "表述清晰"],
                    "common_mistakes": topic.get("common_mistakes") or ["只写关键词", "没有联系资料"],
                    "topic_ids": [topic["id"]],
                    "source_refs": refs,
                }
            )
        if len(selected) >= 2:
            names = "、".join(topic["name"] for topic in selected[:3])
            refs = []
            for topic in selected[:3]:
                refs.extend(topic.get("source_refs", [])[:1])
            questions.append(
                {
                    "type": "综合题",
                    "difficulty": "hard",
                    "question_text": f"结合 {names}，设计一段完整的课程应用/答题流程。",
                    "answer_full": "综合题应按“背景目标 -> 核心概念 -> 操作/论证步骤 -> 结果与注意事项”的结构展开，并逐项引用老师资料。",
                    "answer_short": "背景目标 + 核心概念 + 步骤流程 + 注意事项。",
                    "scoring_points": ["结构完整", "覆盖关键概念", "步骤顺序正确", "有资料依据"],
                    "common_mistakes": ["流程顺序混乱", "只堆概念不写应用", "没有标明依据"],
                    "topic_ids": [topic["id"] for topic in selected[:3]],
                    "source_refs": refs,
                }
            )
        return questions

    def _insert_questions(self, course_id: str, questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
        db.execute("UPDATE Question SET is_active = 0 WHERE course_id = ?", (course_id,))
        inserted: list[dict[str, Any]] = []
        for question in questions:
            q_id = db.generate_id()
            normalized = {
                "id": q_id,
                "type": question.get("type") or question.get("q_type") or "简答题",
                "difficulty": question.get("difficulty") or "medium",
                "question_text": question.get("question_text") or question.get("question") or "",
                "answer_full": question.get("answer_full") or question.get("answer") or "",
                "answer_short": question.get("answer_short") or question.get("short_answer") or "",
                "scoring_points": question.get("scoring_points") or ["写出核心概念", "联系课程资料"],
                "common_mistakes": question.get("common_mistakes") or [],
                "source_refs": question.get("source_refs") or [],
                "topic_ids": question.get("topic_ids") or [],
            }
            db.execute(
                """
                INSERT INTO Question (
                    id, course_id, type, difficulty, question_text, answer_full, answer_short,
                    scoring_points_json, common_mistakes_json, source_refs_json, topic_ids_json,
                    is_active
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                """,
                (
                    q_id,
                    course_id,
                    normalized["type"],
                    normalized["difficulty"],
                    normalized["question_text"],
                    normalized["answer_full"],
                    normalized["answer_short"],
                    json_dumps(normalized["scoring_points"]),
                    json_dumps(normalized["common_mistakes"]),
                    json_dumps(normalized["source_refs"]),
                    json_dumps(normalized["topic_ids"]),
                ),
            )
            inserted.append(normalized)
        return inserted


class TeachBackAgent:
    def __init__(self, llm: LLMProvider):
        self.llm = llm

    def evaluate(self, course_id: str, question_id: str, user_answer: str) -> dict[str, Any]:
        q = db.query_one("SELECT * FROM Question WHERE id = ?", (question_id,))
        if not q:
            return {"error": "Question not found"}

        scoring_points = safe_json_load(q.get("scoring_points_json"), [])
        prompt = f"""你是大学课程阅卷老师。
题目：{q['question_text']}
标准答案：{q['answer_full']}
评分点：{json_dumps(scoring_points)}
学生答案：{user_answer}

请输出 strict JSON：
{{
  "score": 8.5,
  "feedback": "整体不错，但缺乏一些细节。",
  "missing_points": ["未提及xx"],
  "optimized_answer": "考试优化版答案"
}}
"""
        parsed, result = self.llm.chat_json([{"role": "user", "content": prompt}], fallback={}, timeout=20)
        if not result.used_remote_model or not isinstance(parsed, dict) or "score" not in parsed:
            parsed = self._local_evaluate(q, user_answer, scoring_points)

        score = float(parsed.get("score", 0) or 0)
        missing = parsed.get("missing_points", [])
        db.execute(
            """
            INSERT INTO UserAnswer (id, question_id, course_id, user_answer, score, feedback, missing_points_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (db.generate_id(), question_id, course_id, user_answer, score, parsed.get("feedback", ""), json_dumps(missing)),
        )

        if score < 7.0:
            db.execute(
                """
                INSERT INTO Mistake (id, course_id, question_id, mistake_type, user_answer, correct_answer, score)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    db.generate_id(),
                    course_id,
                    question_id,
                    "采分点缺失" if missing else "分数过低",
                    user_answer,
                    q["answer_full"],
                    score,
                ),
            )

        self._update_progress(course_id, q, score)
        parsed["score"] = score
        return parsed

    def _local_evaluate(self, q: dict[str, Any], user_answer: str, scoring_points: list[str]) -> dict[str, Any]:
        answer = (user_answer or "").strip()
        if not answer:
            return {"score": 0, "feedback": "答案为空，无法得分。", "missing_points": scoring_points, "optimized_answer": q["answer_full"]}

        answer_lower = answer.lower()
        missing = []
        matched = 0
        for point in scoring_points:
            terms = [term.lower() for term in re.findall(r"[A-Za-z][A-Za-z0-9+#./-]{1,}|[\u4e00-\u9fff]{2,6}", point)]
            if terms and any(term in answer_lower for term in terms):
                matched += 1
            else:
                missing.append(point)

        coverage = matched / max(1, len(scoring_points))
        source_refs = safe_json_load(q.get("source_refs_json"), [])
        source_text = " ".join(ref.get("snippet", "") for ref in source_refs if isinstance(ref, dict))
        reference_text = f"{q.get('question_text') or ''} {q.get('answer_full') or ''} {q.get('answer_short') or ''} {source_text}"
        reference_terms = []
        exam_terms = ["定义", "作用", "流程", "应用", "空间", "索引", "分析", "存储", "数据库", "扩展", "关系数据库"]
        for term in KNOWN_TOPIC_TERMS + exam_terms:
            if term.lower() in reference_text.lower() and term.lower() not in {t.lower() for t in reference_terms}:
                reference_terms.append(term)
        for term in re.findall(r"[A-Za-z][A-Za-z0-9+#./-]{2,}", reference_text):
            if term.lower() not in {t.lower() for t in reference_terms}:
                reference_terms.append(term)
        reference_terms = reference_terms[:12]
        semantic_hits = sum(1 for term in reference_terms if term.lower() in answer_lower)
        semantic_coverage = semantic_hits / max(1, len(reference_terms))

        length_bonus = 1.0 if len(answer) >= 40 else 0.0
        point_score = 4.0 + coverage * 5.0 + length_bonus
        semantic_score = 3.5 + semantic_coverage * 5.0 + length_bonus
        score = min(10.0, round(max(point_score, semantic_score), 1))
        if semantic_hits >= 4 and len(answer) >= 35:
            score = max(score, 7.5)
        if semantic_coverage >= 0.45:
            missing = [point for point in missing if point not in {"写出定义", "说明作用", "表述清晰"}]
        if score >= 8:
            feedback = "能覆盖主要采分点，建议补充资料出处和更清晰的考试表述。"
        elif score >= 6:
            feedback = "有基本理解，但采分点不完整，需要补充缺失关键词和课程资料依据。"
        else:
            feedback = "当前答案还不能稳定拿分，建议先背压缩答案，再重新 Teach-back。"
        return {
            "score": score,
            "feedback": feedback,
            "missing_points": missing,
            "optimized_answer": q["answer_full"],
        }

    def _update_progress(self, course_id: str, q: dict[str, Any], score: float) -> None:
        today = datetime.date.today().isoformat()
        is_correct = 1 if score >= 7.0 else 0
        db.execute(
            """
            INSERT INTO StudyProgress (id, course_id, study_date, questions_answered, correct_answers)
            VALUES (?, ?, ?, 1, ?)
            ON CONFLICT(course_id, study_date) DO UPDATE SET
            questions_answered = questions_answered + 1,
            correct_answers = correct_answers + ?
            """,
            (db.generate_id(), course_id, today, is_correct, is_correct),
        )

        topic_ids = safe_json_load(q.get("topic_ids_json"), [])
        for topic_id in topic_ids:
            row = db.query_one("SELECT mastery_score FROM Topic WHERE id = ? AND course_id = ?", (topic_id, course_id))
            if not row:
                continue
            old = float(row.get("mastery_score") or 0)
            target = min(5.0, score / 2.0)
            new_score = round(old * 0.65 + target * 0.35, 2)
            db.execute("UPDATE Topic SET mastery_score = ? WHERE id = ?", (new_score, topic_id))


class SourceQAAgent:
    def __init__(self, llm: LLMProvider):
        self.llm = llm

    def ask(self, course_id: str, question: str) -> dict[str, Any]:
        question = (question or "").strip()
        if not question:
            return {"error": "问题不能为空。"}

        course = db.query_one("SELECT * FROM Course WHERE id = ?", (course_id,)) or {}
        retrieval_pack = retrieval_engine.search_course(course_id, question, limit=6)
        chunks = retrieval_pack.get("chunks") or self._rank_chunks(course_id, question, limit=6)
        topics = self._related_topics(course_id, question, limit=5)
        resources = db.query_all(
            "SELECT id, title, platform, url, summary, score, risk_level, watch_priority, matched_topics_json FROM Resource WHERE course_id = ? ORDER BY score DESC LIMIT 6",
            (course_id,),
        )
        verified_citations = retrieval_pack.get("citations") or [
            source_ref_from_chunk(chunk, snippet_limit=180) for chunk in chunks[:4]
        ]
        fallback = self._local_answer(course, question, chunks, topics, resources, verified_citations)
        fallback["retrieval_run_id"] = retrieval_pack.get("retrieval_run_id")
        fallback["candidate_count"] = retrieval_pack.get("candidate_count", len(chunks))
        fallback["verified_citations"] = verified_citations
        fallback["citations"] = verified_citations
        fallback["unsupported_claims"] = citation_utils.unsupported_claims_for_answer(
            fallback.get("answer_markdown") or "",
            verified_citations,
        )
        if verified_citations and not fallback["unsupported_claims"]:
            fallback["confidence"] = "高" if any(ref.get("weight") in {"S", "A", "B"} for ref in verified_citations) else "中"
        fallback["mode"] = "fast_grounded"
        return fallback

    def _rank_chunks(self, course_id: str, question: str, limit: int = 6) -> list[dict[str, Any]]:
        chunks = load_chunks(course_id, limit=120)
        tokens = self._tokens(question)
        scored: list[tuple[float, int, dict[str, Any]]] = []
        for idx, chunk in enumerate(chunks):
            text = f"{chunk.get('filename') or ''} {chunk.get('material_type') or ''} {chunk.get('text') or ''}".lower()
            score = max(0, 7 - weight_rank(chunk.get("weight_level")))
            for token in tokens:
                if token and token.lower() in text:
                    score += 6 if re.search(r"[\u4e00-\u9fff]", token) else 3
            if score > 0:
                scored.append((score, -idx, chunk))
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [chunk for _, _, chunk in scored[:limit]]

    def _related_topics(self, course_id: str, question: str, limit: int = 5) -> list[dict[str, Any]]:
        topics = [parse_topic_row(row) for row in db.query_all("SELECT * FROM Topic WHERE course_id = ?", (course_id,))]
        tokens = self._tokens(question)
        scored = []
        for topic in topics:
            text = f"{topic.get('name') or ''} {topic.get('summary') or ''} {topic.get('exam_answer_short') or ''}".lower()
            score = max(0, 7 - weight_rank(topic.get("importance")))
            score += sum(5 for token in tokens if token and token.lower() in text)
            if score > 0:
                scored.append((score, topic))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [topic for _, topic in scored[:limit]]

    @staticmethod
    def _tokens(text: str) -> list[str]:
        tokens = re.findall(r"[A-Za-z][A-Za-z0-9+#./-]{1,}|[\u4e00-\u9fff]{2,8}", text or "")
        return [token for token in tokens if token not in STOP_TERMS and not is_noise_topic(token)][:16]

    def _local_answer(
        self,
        course: dict[str, Any],
        question: str,
        chunks: list[dict[str, Any]],
        topics: list[dict[str, Any]],
        resources: list[dict[str, Any]],
        verified_citations: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        citations = verified_citations or [source_ref_from_chunk(chunk, snippet_limit=180) for chunk in chunks[:4]]
        topic_names = [topic.get("name") for topic in topics if topic.get("name")]
        lines = [
            f"### 回答：{question}",
            "",
        ]
        if topic_names:
            lines.append("这个问题最相关的考点是：" + "、".join(topic_names[:4]) + "。")
        if citations:
            top = citations[0]
            lines.append(
                f"根据已上传资料，优先查看 **{top.get('material')} p.{top.get('page')}**。"
                "答题时建议按“定义 -> 作用 -> 课程资料中的例子/流程 -> 易错点”组织。"
            )
            lines.append("")
            lines.append("可引用的证据片段：")
            for ref in citations[:3]:
                location = f"p.{ref.get('page') or ref.get('page_number') or 1}"
                if ref.get("slide"):
                    location = f"slide {ref.get('slide')}"
                status = ref.get("verifier_status") or "source"
                lines.append(
                    f"- [{ref.get('weight')}] {ref.get('material')} {location} "
                    f"({status})：{compact_snippet(ref.get('snippet') or ref.get('quote') or '', 90)}"
                )
        elif resources:
            lines.append("当前上传资料证据不足，只能参考网络研究结果。网络资料应作为补理解，不能压过老师资料。")
        else:
            lines.append("当前没有足够资料回答。请先上传老师 PPT、作业、考试范围或往年题。")

        next_actions = []
        if citations:
            next_actions.append({"type": "open-book", "title": "把相关页码加入开卷索引"})
            next_actions.append({"type": "practice", "title": "围绕这个考点生成训练题"})
        else:
            next_actions.append({"type": "materials", "title": "先上传课程资料"})
        return {
            "question": question,
            "answer_markdown": "\n".join(lines),
            "confidence": "中" if citations else "低",
            "related_topics": topic_names[:5],
            "citations": citations,
            "next_actions": next_actions,
            "llm_used": False,
        }


class StudyArtifactAgent:
    TYPE_LABELS = {
        "study_guide": "结构化笔记",
        "flashcards": "速记卡",
        "quiz": "考点自测",
        "mind_map": "考点关系图",
        "audio_script": "讲解稿（可选）",
        "resource_digest": "网络资源摘要",
    }

    def __init__(self, llm: LLMProvider):
        self.llm = llm

    def list_artifacts(self, course_id: str) -> list[dict[str, Any]]:
        rows = db.query_all(
            "SELECT * FROM StudyArtifact WHERE course_id = ? ORDER BY created_at DESC LIMIT 60",
            (course_id,),
        )
        for row in rows:
            row["source_refs"] = safe_json_load(row.get("source_refs_json"), [])
            row["metadata"] = safe_json_load(row.get("metadata_json"), {})
            row["artifact_label"] = self.TYPE_LABELS.get(row.get("artifact_type"), row.get("artifact_type") or "学习产物")
        return rows

    def generate(self, course_id: str, artifact_type: str) -> dict[str, Any]:
        artifact_type = artifact_type or "study_guide"
        course = db.query_one("SELECT * FROM Course WHERE id = ?", (course_id,)) or {}
        topics = [parse_topic_row(row) for row in db.query_all("SELECT * FROM Topic WHERE course_id = ? ORDER BY importance LIMIT 12", (course_id,))]
        chunks = load_chunks(course_id, limit=16)
        questions = [parse_question_row(row) for row in db.query_all("SELECT * FROM Question WHERE course_id = ? AND is_active = 1 ORDER BY created_at LIMIT 12", (course_id,))]
        resources = db.query_all("SELECT * FROM Resource WHERE course_id = ? ORDER BY score DESC LIMIT 8", (course_id,))
        fallback = self._local_artifact(course, artifact_type, topics, chunks, questions, resources)
        return self._save(
            course_id,
            artifact_type,
            fallback["title"],
            fallback["content_markdown"],
            fallback["source_refs"],
            {"llm_used": False, "mode": "fast_local"},
        )

    def import_resource(self, course_id: str, resource_id: str) -> dict[str, Any]:
        resource = db.query_one("SELECT * FROM Resource WHERE id = ? AND course_id = ?", (resource_id, course_id))
        if not resource:
            return {"error": "Resource not found"}
        course = db.query_one("SELECT * FROM Course WHERE id = ?", (course_id,)) or {}
        matched_topics = safe_json_load(resource.get("matched_topics_json"), [])
        title = f"网络资源摘要：{resource.get('title') or '未命名资源'}"
        markdown = "\n".join(
            [
                f"# {title}",
                "",
                f"- 平台：{resource.get('platform') or '开放网页'}",
                f"- 链接：{resource.get('url') or ''}",
                f"- 课程：{course.get('name') or '当前课程'}",
                f"- 推荐优先级：{resource.get('watch_priority') or '备查'}；风险等级：{resource.get('risk_level') or 'E'}；评分：{resource.get('score') or 0}",
                "",
                "## 为什么值得看",
                resource.get("reason") or "作为网络补充资料使用，不能替代老师资料。",
                "",
                "## 摘要",
                resource.get("summary") or "该平台未提供稳定摘要，建议打开后先看目录、评论区和发布时间。",
                "",
                "## 和本课程的关系",
                "命中考点：" + ("、".join(matched_topics) if matched_topics else "暂未命中具体考点，需要人工判断。"),
                "",
                "## 使用建议",
                resource.get("recommendation") or resource.get("use_case") or "只看与知识地图匹配的部分，确认有用后再回到老师资料刷题。",
            ]
        ).strip() + "\n"
        material_id = db.generate_id()
        safe_title = compact_snippet(resource.get("title") or "网络资源", 60)
        with db.transaction() as conn:
            artifact = self._save(
                course_id,
                "resource_digest",
                title,
                markdown,
                [],
                {"resource_id": resource_id, "url": resource.get("url"), "platform": resource.get("platform")},
                conn=conn,
            )
            conn.execute(
                """
                INSERT INTO Material (id, course_id, filename, file_type, material_type, weight_level, path, parsed_text, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    material_id,
                    course_id,
                    f"网络资源摘要 - {safe_title}.md",
                    ".md",
                    "网络资源摘要",
                    "E",
                    resource.get("url") or "",
                    markdown,
                    "imported",
                ),
            )
            for idx, chunk in enumerate(re.split(r"\n{2,}", markdown)):
                text = chunk.strip()
                if not text:
                    continue
                chunk_id = db.generate_id()
                conn.execute(
                    """
                    INSERT INTO Chunk (
                        id, material_id, course_id, ordinal, page_number, section_title,
                        char_start, char_end, content_hash, text, token_count, status
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        chunk_id,
                        material_id,
                        course_id,
                        idx + 1,
                        idx + 1,
                        "网络资源摘要",
                        0,
                        len(text),
                        hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest(),
                        text,
                        max(1, len(text) // 2),
                        "ready",
                    ),
                )
                retrieval_engine.insert_chunk_fts(
                    {
                        "id": chunk_id,
                        "course_id": course_id,
                        "material_id": material_id,
                        "content_hash": hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest(),
                        "section_title": "网络资源摘要",
                        "text": text,
                    },
                    filename=f"网络资源摘要 - {safe_title}.md",
                    conn=conn,
                )
                retrieval_engine.insert_chunk_embedding(
                    {
                        "id": chunk_id,
                        "course_id": course_id,
                        "material_id": material_id,
                        "content_hash": hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest(),
                        "section_title": "网络资源摘要",
                        "text": text,
                    },
                    conn=conn,
                    force_local=True,
                )
        artifact["material_id"] = material_id
        return artifact

    def _local_artifact(
        self,
        course: dict[str, Any],
        artifact_type: str,
        topics: list[dict[str, Any]],
        chunks: list[dict[str, Any]],
        questions: list[dict[str, Any]],
        resources: list[dict[str, Any]],
    ) -> dict[str, Any]:
        label = self.TYPE_LABELS.get(artifact_type, "学习产物")
        title = f"{course.get('name') or '课程'} · {label}"
        source_refs = [source_ref_from_chunk(chunk) for chunk in chunks[:4]]
        if artifact_type == "flashcards":
            lines = [f"# {title}", ""]
            for idx, topic in enumerate(topics[:10], start=1):
                lines.extend(
                    [
                        f"## 卡片 {idx}：{topic.get('name')}",
                        f"- 正面：请解释 {topic.get('name')} 的定义、作用和考试答法。",
                        f"- 背面：{topic.get('exam_answer_short') or topic.get('summary') or '先写定义，再写作用，再联系课程资料。'}",
                        f"- 来源：{self._refs_text(topic.get('source_refs') or source_refs)}",
                        "",
                    ]
                )
        elif artifact_type == "quiz":
            lines = [f"# {title}", ""]
            quiz_items = questions[:8]
            if not quiz_items:
                quiz_items = [
                    {"type": "简答题", "question_text": f"简述 {topic.get('name')} 的定义和作用。", "answer_short": topic.get("exam_answer_short")}
                    for topic in topics[:8]
                ]
            for idx, question in enumerate(quiz_items, start=1):
                lines.extend(
                    [
                        f"## Q{idx}. [{question.get('type') or '简答题'}] {question.get('question_text')}",
                        f"- 答案：{question.get('answer_short') or question.get('answer_full') or '定义 + 作用 + 课程资料例子。'}",
                        "",
                    ]
                )
        elif artifact_type == "mind_map":
            lines = [f"# {title}", "", f"- {course.get('name') or '本课程'}"]
            grouped = {}
            for topic in topics[:14]:
                grouped.setdefault(topic.get("category") or "核心考点", []).append(topic)
            for category, items in grouped.items():
                lines.append(f"  - {category}")
                for topic in items[:6]:
                    lines.append(f"    - [{topic.get('importance') or 'B'}] {topic.get('name')}：{compact_snippet(topic.get('summary') or '', 60)}")
            lines.append("")
        elif artifact_type == "audio_script":
            lines = [
                f"# {title}",
                "",
                "A：这门课先别平均复习，先抓老师资料里反复出现的高权重考点。",
                "B：我最应该先看哪几个？",
                "A：" + ("、".join(topic.get("name") for topic in topics[:5] if topic.get("name")) or "先上传资料并生成知识地图") + "。",
                "B：考试时怎么输出？",
                "A：每个考点按定义、作用、流程或例子、资料出处四段说清楚。开卷考试还要记关键词和页码。",
                "",
                "## 重点提示",
            ]
            lines.extend(f"- [{topic.get('importance')}] {topic.get('name')}：{topic.get('exam_answer_short') or topic.get('summary')}" for topic in topics[:8])
        else:
            lines = [f"# {title}", "", "## 必背结构"]
            if topics:
                for topic in topics[:10]:
                    lines.extend(
                        [
                            f"### [{topic.get('importance') or 'B'}] {topic.get('name')}",
                            f"- 摘要：{topic.get('summary') or ''}",
                            f"- 考试答法：{topic.get('exam_answer_short') or '定义 -> 作用 -> 课程资料例子'}",
                            f"- 易错点：{'；'.join((topic.get('common_mistakes') or [])[:3])}",
                            f"- 来源：{self._refs_text(topic.get('source_refs') or source_refs)}",
                            "",
                        ]
                    )
            else:
                lines.append("还没有知识地图。请先上传资料并提取核心知识点。")
            if resources:
                lines.extend(["", "## 网络补课资源"])
                for resource in resources[:5]:
                    lines.append(f"- {resource.get('platform')}：{resource.get('title')}。{resource.get('summary') or ''}")
        return {"title": title, "content_markdown": "\n".join(lines).strip() + "\n", "source_refs": source_refs}

    @staticmethod
    def _refs_text(refs: list[dict[str, Any]]) -> str:
        if not refs:
            return "暂无来源"
        return "；".join(f"{ref.get('weight') or 'C'}级 {ref.get('material') or '资料'} p.{ref.get('page') or 1}" for ref in refs[:3])

    def _save(
        self,
        course_id: str,
        artifact_type: str,
        title: str,
        markdown: str,
        source_refs: list[dict[str, Any]],
        metadata: dict[str, Any] | None = None,
        conn=None,
    ) -> dict[str, Any]:
        artifact_id = db.generate_id()
        executor = conn.execute if conn is not None else db.execute
        executor(
            """
            INSERT INTO StudyArtifact (id, course_id, artifact_type, title, content_markdown, source_refs_json, metadata_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                artifact_id,
                course_id,
                artifact_type,
                title,
                markdown,
                json_dumps(source_refs or []),
                json_dumps(metadata or {}),
            ),
        )
        return {
            "id": artifact_id,
            "course_id": course_id,
            "artifact_type": artifact_type,
            "artifact_label": self.TYPE_LABELS.get(artifact_type, artifact_type),
            "title": title,
            "content_markdown": markdown,
            "source_refs": source_refs or [],
            "metadata": metadata or {},
        }


class ExamPackAgent:
    def __init__(self, llm: LLMProvider):
        self.llm = llm

    def generate(self, course_id: str) -> dict[str, Any]:
        course = db.query_one("SELECT * FROM Course WHERE id = ?", (course_id,))
        topics = [parse_topic_row(row) for row in db.query_all("SELECT * FROM Topic WHERE course_id = ? ORDER BY importance", (course_id,))]
        questions = db.query_all("SELECT * FROM Question WHERE course_id = ? AND is_active = 1 ORDER BY created_at", (course_id,))
        materials = db.query_all("SELECT filename, material_type, weight_level FROM Material WHERE course_id = ?", (course_id,))
        mistakes = db.query_all("SELECT * FROM Mistake WHERE course_id = ? ORDER BY created_at DESC LIMIT 10", (course_id,))
        resources = db.query_all("SELECT * FROM Resource WHERE course_id = ? ORDER BY score DESC, created_at DESC LIMIT 8", (course_id,))
        artifacts = db.query_all(
            "SELECT * FROM StudyArtifact WHERE course_id = ? ORDER BY created_at DESC LIMIT 8",
            (course_id,),
        )

        title = course.get("name") if course else "未知课程"
        priority = [topic for topic in topics if topic["importance"] in {"S", "A"}] or topics[:5]
        md: list[str] = [
            f"# 考前冲刺包：{title}",
            "",
            f"- 目标分数：{(course or {}).get('target_score') or '80+'}",
            f"- 剩余时间：{(course or {}).get('remaining_time') or '1天'}",
            f"- 考试类型：{(course or {}).get('exam_type') or '未明确'}",
            "",
            "## 1. 最高优先级结论",
        ]
        if priority:
            md.append("本课程最应该优先掌握：" + "、".join(topic["name"] for topic in priority[:6]) + "。")
        else:
            md.append("尚未生成知识地图，请先上传资料并提取核心知识点。")

        md.extend(["", "## 2. 资料权重表"])
        for material in sorted(materials, key=lambda m: weight_rank(m.get("weight_level"))):
            level = material.get("weight_level") or "C"
            md.append(f"- [{level}] {material.get('filename')}：{material.get('material_type') or WEIGHT_LABELS.get(level, '资料')}")

        md.extend(["", "## 3. A级/高优先级考点速查"])
        for topic in priority[:8]:
            md.append(f"### [{topic['importance']}] {topic['name']}")
            md.append(f"- 核心摘要：{topic['summary']}")
            md.append(f"- 背诵版：{topic['exam_answer_short']}")
            if topic["source_refs"]:
                md.append("- 依据：" + "；".join(f"{ref.get('weight')}级 {ref.get('material')} p.{ref.get('page')}" for ref in topic["source_refs"][:3]))
            if topic["common_mistakes"]:
                md.append("- 易错点：" + "；".join(topic["common_mistakes"][:3]))
            md.append("")

        md.extend(["## 4. 题型训练与答案模板"])
        for idx, question in enumerate(questions[:10], start=1):
            refs = safe_json_load(question.get("source_refs_json"), [])
            md.append(f"**Q{idx}. [{question.get('type')}] {question.get('question_text')}**")
            md.append(f"- 答案骨架：{question.get('answer_short')}")
            if refs:
                md.append("- 开卷定位：" + "；".join(f"{ref.get('material')} p.{ref.get('page')}" for ref in refs[:3]))
            md.append("")

        md.extend(["## 5. 开卷考试快速索引"])
        for topic in priority[:8]:
            refs = topic["source_refs"][:2]
            if not refs:
                continue
            keywords = " / ".join([topic["name"]] + topic["possible_question_types"][:2])
            locations = "；".join(f"{ref.get('material')} p.{ref.get('page')}" for ref in refs)
            md.append(f"- {keywords}：{locations}")

        md.extend(["", "## 6. 错题清单"])
        if mistakes:
            for mistake in mistakes:
                md.append(f"- 得分 {mistake.get('score')}：{compact_snippet(mistake.get('user_answer') or '', 80)}")
        else:
            md.append("- 暂无错题。建议至少完成一轮 Teach-back 后再打印最终版。")

        md.extend(["", "## 7. 最后 2 小时冲刺"])
        md.extend(
            [
                "- 只看 S/A 级资料和本包中的高优先级考点。",
                "- 每个考点按“定义、作用、流程/应用、资料出处”四段背诵。",
                "- 对 Teach-back 低于 7 分的题重新作答。",
                "- 开卷考试先熟悉定位关键词和页码，不临场翻整本资料。",
            ]
        )
        if resources:
            md.extend(["", "## 8. 网络补课资源"])
            for resource in resources:
                matched = safe_json_load(resource.get("matched_topics_json"), [])
                detail = resource.get("recommendation") or resource.get("summary") or "打开后只看命中考点部分。"
                md.append(
                    f"- [{resource.get('watch_priority') or '备查'} / 风险{resource.get('risk_level') or 'E'}] "
                    f"{resource.get('platform')}：{resource.get('title')} ({resource.get('url')})"
                )
                if matched:
                    md.append(f"  - 命中考点：{'、'.join(matched[:4])}")
                md.append(f"  - 用法：{detail}")

        if artifacts:
            md.extend(["", "## 9. 已生成学习产物"])
            for artifact in artifacts[:6]:
                label = StudyArtifactAgent.TYPE_LABELS.get(artifact.get("artifact_type"), artifact.get("artifact_type") or "学习产物")
                preview = compact_snippet((artifact.get("content_markdown") or "").replace("#", ""), 180)
                md.append(f"- {label}：{artifact.get('title')}")
                if preview:
                    md.append(f"  - 摘要：{preview}")

        markdown = "\n".join(md).strip() + "\n"
        pack_id = db.generate_id()
        content_html = html.escape(markdown).replace("\n", "<br>")
        db.execute(
            """
            INSERT INTO ExamPack (id, course_id, title, content_markdown, content_html)
            VALUES (?, ?, ?, ?, ?)
            """,
            (pack_id, course_id, f"{title} Exam Pack", markdown, content_html),
        )
        return {"id": pack_id, "markdown": markdown, "pack_markdown": markdown, "html": content_html}


class ResourceDiscoveryAgent:
    def __init__(self, llm: LLMProvider):
        self.llm = llm

    def discover(self, course_id: str) -> list[dict[str, Any]]:
        course = db.query_one("SELECT * FROM Course WHERE id = ?", (course_id,))
        if not course:
            return []

        topics = [
            parse_topic_row(row)
            for row in db.query_all("SELECT * FROM Topic WHERE course_id = ? ORDER BY created_at LIMIT 10", (course_id,))
        ]
        topic_names = [topic.get("name") or "" for topic in topics if topic.get("name")]
        settings = {
            "timeout": float(getattr(self.llm, "online_source_timeout", 25) or 25),
            "limit": int(getattr(self.llm, "per_source_limit", 10) or 10),
        }
        queries = self._build_queries(course, topic_names)
        started = time.time()
        candidates: list[dict[str, Any]] = []

        jobs = [
            ("Bilibili", self._search_bilibili, queries["video"]),
            ("GitHub", self._search_github, queries["repository"]),
            ("小红书笔记", self._search_bing_site, queries["xiaohongshu"]),
            ("知乎", self._search_bing_site, queries["zhihu"]),
            ("CSDN", self._search_bing_site, queries["csdn"]),
            ("MOOC/公开课", self._search_bing_site, queries["mooc"]),
            ("开放网页", self._search_bing_site, queries["web"]),
        ]

        executor = ThreadPoolExecutor(max_workers=min(6, len(jobs)))
        future_map = {
            executor.submit(fn, query, settings["limit"], settings["timeout"]): (platform, query)
            for platform, fn, query in jobs
        }
        try:
            try:
                for future in as_completed(future_map, timeout=max(12, settings["timeout"] + 6)):
                    platform, query = future_map[future]
                    try:
                        for item in future.result():
                            item.setdefault("platform", platform)
                            item.setdefault("query", query)
                            candidates.append(item)
                    except Exception as exc:
                        candidates.append(self._fallback_link(platform, query, f"在线源超时或不可用：{exc}"))
            except TimeoutError:
                for future, (platform, query) in future_map.items():
                    if not future.done():
                        future.cancel()
                        candidates.append(self._fallback_link(platform, query, "在线源超过总等待时间，保留精准检索入口。"))
        finally:
            executor.shutdown(wait=False, cancel_futures=True)

        if not candidates:
            candidates = [self._fallback_link("开放网页", queries["web"], "在线源暂不可用，保留可手动打开的精准检索入口。")]

        ranked = self._rank_and_enrich(candidates, course, topics, settings, elapsed=time.time() - started)
        db.execute("DELETE FROM Resource WHERE course_id = ?", (course_id,))
        for item in ranked:
            resource_id = db.generate_id()
            item["id"] = resource_id
            db.execute(
                """
                INSERT INTO Resource (
                    id, course_id, title, platform, url, use_case, reason, score,
                    risk_level, summary, matched_topics_json, watch_priority,
                    source_type, query, recommendation, thumbnail, published_at, raw_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    resource_id,
                    course_id,
                    item.get("title"),
                    item.get("platform"),
                    item.get("url"),
                    item.get("use_case"),
                    item.get("reason"),
                    item.get("score", 0),
                    item.get("risk_level"),
                    item.get("summary"),
                    json_dumps(item.get("matched_topics") or []),
                    item.get("watch_priority"),
                    item.get("source_type"),
                    item.get("query"),
                    item.get("recommendation"),
                    item.get("thumbnail"),
                    item.get("published_at"),
                    json_dumps(item.get("raw") or {}),
                ),
            )
        return ranked

    def brief(self, course_id: str) -> dict[str, Any]:
        course = db.query_one("SELECT * FROM Course WHERE id = ?", (course_id,)) or {}
        topics = [
            parse_topic_row(row)
            for row in db.query_all("SELECT * FROM Topic WHERE course_id = ? ORDER BY importance, created_at LIMIT 12", (course_id,))
        ]
        resources = db.query_all(
            "SELECT * FROM Resource WHERE course_id = ? ORDER BY score DESC, created_at DESC",
            (course_id,),
        )
        for resource in resources:
            resource["matched_topics"] = safe_json_load(resource.get("matched_topics_json"), [])
            resource["raw"] = safe_json_load(resource.get("raw_json"), {})

        priority_order = {"必看": 0, "选看": 1, "备查": 2}
        buckets = {
            label: [self._brief_resource(resource) for resource in resources if (resource.get("watch_priority") or "备查") == label][:6]
            for label in ["必看", "选看", "备查"]
        }
        covered_topics = []
        for topic in topics:
            name = topic.get("name") or ""
            if not name:
                continue
            matched = [
                resource for resource in resources
                if name in (resource.get("matched_topics") or [])
            ]
            covered_topics.append(
                {
                    "topic": name,
                    "importance": topic.get("importance") or "B",
                    "resource_count": len(matched),
                    "best_resource": self._brief_resource(matched[0]) if matched else None,
                    "status": "已覆盖" if matched else "待补资源",
                }
            )

        must_watch = buckets["必看"]
        selectable = buckets["选看"]
        fallback = buckets["备查"]
        next_actions = []
        if not resources:
            next_actions.append({"type": "resources", "title": "先执行一次在线研究"})
        elif must_watch:
            next_actions.append({"type": "resource", "title": f"先看：{must_watch[0]['title']}", "resource_id": must_watch[0]["id"]})
        elif selectable:
            next_actions.append({"type": "resource", "title": f"选看：{selectable[0]['title']}", "resource_id": selectable[0]["id"]})
        if any(item["status"] == "待补资源" for item in covered_topics[:6]):
            next_actions.append({"type": "resources", "title": "围绕未覆盖考点重新研究"})
        if resources:
            next_actions.append({"type": "studio", "title": "把有用外部资料消化成学习产物"})

        meta = {}
        for resource in resources:
            raw = safe_json_load(resource.get("raw_json"), {})
            if raw.get("research_meta"):
                meta = raw["research_meta"]
                break

        resources_sorted = sorted(
            resources,
            key=lambda item: (priority_order.get(item.get("watch_priority") or "备查", 2), -(float(item.get("score") or 0))),
        )
        return {
            "course_name": course.get("name") or "当前课程",
            "resource_count": len(resources),
            "must_watch_count": len(buckets["必看"]),
            "optional_count": len(buckets["选看"]),
            "archive_count": len(buckets["备查"]),
            "buckets": buckets,
            "coverage": covered_topics[:8],
            "top_resources": [self._brief_resource(resource) for resource in resources_sorted[:5]],
            "research_meta": meta,
            "next_actions": next_actions[:4],
            "positioning": "网络资料用于补基础、找同课线索和扩展练习；考试答案仍优先依据 S/A/B 级课程资料。",
        }

    @staticmethod
    def _brief_resource(resource: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": resource.get("id") or "",
            "title": resource.get("title") or "未命名资源",
            "platform": resource.get("platform") or "开放网页",
            "url": resource.get("url") or "",
            "score": float(resource.get("score") or 0),
            "watch_priority": resource.get("watch_priority") or "备查",
            "risk_level": resource.get("risk_level") or "E",
            "source_type": resource.get("source_type") or "web",
            "matched_topics": safe_json_load(resource.get("matched_topics_json"), resource.get("matched_topics") or []),
            "recommendation": resource.get("recommendation") or "",
        }

    @staticmethod
    def _build_queries(course: dict[str, Any], topic_names: list[str]) -> dict[str, str]:
        course_name = course.get("name") or "课程"
        university = course.get("university") or ""
        major = course.get("major") or course.get("school") or ""
        topic_focus = " ".join(topic_names[:3]) or course_name
        exact_topics = " ".join(f'"{name}"' for name in topic_names[:3] if name)
        exact_course = f'"{course_name}"'
        school_course = " ".join(part for part in [university, major, course_name] if part).strip() or course_name
        return {
            "video": f"{course_name} {topic_focus} 复习 教程",
            "repository": f"{school_course} {topic_focus} 复习 课程资料",
            "xiaohongshu": f"site:xiaohongshu.com {university} {exact_course} {exact_topics} 复习 笔记",
            "zhihu": f"site:zhihu.com {exact_course} {exact_topics} 复习 笔记",
            "csdn": f"site:csdn.net {exact_course} {exact_topics} 复习 笔记",
            "mooc": f"(site:icourse163.org OR site:xuetangx.com OR site:mooc1.chaoxing.com) {exact_course} {exact_topics} 公开课 教程",
            "web": f"(site:github.com OR site:gitee.com OR site:edu.cn) {university} {exact_course} {exact_topics} 期末 复习 资料",
        }

    def _search_bilibili(self, query: str, limit: int, timeout: float) -> list[dict[str, Any]]:
        url = "https://api.bilibili.com/x/web-interface/search/type?" + urllib.parse.urlencode(
            {"search_type": "video", "keyword": query, "page": 1, "order": "totalrank"}
        )
        try:
            data = self._fetch_json(url, timeout)
            results = data.get("data", {}).get("result", []) if isinstance(data, dict) else []
        except Exception:
            return self._search_bilibili_html(query, limit, timeout)
        items = []
        for result in results[:limit]:
            title = self._clean_text(result.get("title") or "")
            bvid = result.get("bvid")
            arcurl = result.get("arcurl") or (f"https://www.bilibili.com/video/{bvid}" if bvid else "")
            if not title or not arcurl:
                continue
            items.append(
                {
                    "title": title,
                    "platform": "Bilibili",
                    "url": arcurl,
                    "summary": self._clean_text(result.get("description") or ""),
                    "source_type": "video",
                    "thumbnail": result.get("pic") or "",
                    "raw": {
                        "author": result.get("author"),
                        "duration": result.get("duration"),
                        "play": result.get("play"),
                        "favorites": result.get("favorites"),
                    },
                }
            )
        return items or [self._fallback_link("Bilibili", query, "B 站搜索接口暂无结构化结果。")]

    def _search_bilibili_html(self, query: str, limit: int, timeout: float) -> list[dict[str, Any]]:
        url = "https://search.bilibili.com/all?" + urllib.parse.urlencode({"keyword": query})
        text = self._fetch_text(url, timeout)
        items = []
        pattern = re.compile(
            r'bvid:"(?P<bvid>BV[^"]+)".{0,600}?title:"(?P<title>(?:\\.|[^"])*)".{0,600}?tag:"(?P<tag>(?:\\.|[^"])*)".{0,500}?duration:"(?P<duration>(?:\\.|[^"])*)"',
            flags=re.S,
        )
        for match in pattern.finditer(text):
            title = self._clean_text(self._decode_js_string(match.group("title")))
            bvid = match.group("bvid")
            if not title or any(item.get("url", "").endswith(bvid) for item in items):
                continue
            items.append(
                {
                    "title": title,
                    "platform": "Bilibili",
                    "url": f"https://www.bilibili.com/video/{bvid}",
                    "summary": self._clean_text(self._decode_js_string(match.group("tag"))),
                    "source_type": "video",
                    "raw": {"duration": self._decode_js_string(match.group("duration"))},
                }
            )
            if len(items) >= limit:
                break
        return items or [self._fallback_link("Bilibili", query, "B 站页面暂无可解析视频结果。")]

    def _search_github(self, query: str, limit: int, timeout: float) -> list[dict[str, Any]]:
        url = "https://api.github.com/search/repositories?" + urllib.parse.urlencode(
            {"q": query, "sort": "stars", "order": "desc", "per_page": min(limit, 20)}
        )
        items = self._github_items_from_query(query, limit, timeout)
        if not items:
            english_query = self._english_query(query)
            if english_query != query:
                items = self._github_items_from_query(english_query, limit, timeout)
        return items or [self._fallback_link("GitHub", query, "GitHub 暂无结构化结果。")]

    def _github_items_from_query(self, query: str, limit: int, timeout: float) -> list[dict[str, Any]]:
        url = "https://api.github.com/search/repositories?" + urllib.parse.urlencode(
            {"q": query, "sort": "stars", "order": "desc", "per_page": min(limit, 20)}
        )
        data = self._fetch_json(url, timeout)
        items = []
        for result in (data.get("items") or [])[:limit]:
            title = result.get("full_name") or result.get("name") or ""
            repo_url = result.get("html_url") or ""
            if not title or not repo_url:
                continue
            items.append(
                {
                    "title": title,
                    "platform": "GitHub",
                    "url": repo_url,
                    "summary": result.get("description") or "",
                    "source_type": "repository",
                    "published_at": result.get("updated_at") or "",
                    "raw": {
                        "stars": result.get("stargazers_count"),
                        "language": result.get("language"),
                        "owner": (result.get("owner") or {}).get("login"),
                    },
                }
            )
        return items

    def _search_bing_site(self, query: str, limit: int, timeout: float) -> list[dict[str, Any]]:
        url = "https://www.bing.com/search?" + urllib.parse.urlencode({"q": query, "count": min(limit, 20)})
        text = self._fetch_text(url, timeout)
        blocks = re.findall(r'<li class="b_algo".*?</li>', text, flags=re.I | re.S)
        items = []
        site_filters = [site.lower() for site in re.findall(r"site:([^\s)]+)", query, flags=re.I)]
        for block in blocks[:limit]:
            match = re.search(r'<h2[^>]*>.*?<a [^>]*href="([^"]+)"[^>]*>(.*?)</a>', block, flags=re.I | re.S)
            if not match:
                continue
            href = html.unescape(match.group(1))
            host = urllib.parse.urlparse(href).netloc.lower()
            if site_filters and not any(site in host for site in site_filters):
                continue
            title = self._clean_text(match.group(2))
            snippet_match = re.search(r'<p.*?>(.*?)</p>', block, flags=re.I | re.S)
            summary = self._clean_text(snippet_match.group(1) if snippet_match else "")
            if title and href:
                items.append(
                    {
                        "title": title,
                        "platform": self._platform_from_url(href),
                        "url": href,
                        "summary": summary,
                        "source_type": self._source_type_from_url(href),
                    }
                )
        return items or [self._fallback_link(self._platform_from_query(query), query, "站点搜索暂未返回结构化结果。")]

    def _rank_and_enrich(
        self,
        candidates: list[dict[str, Any]],
        course: dict[str, Any],
        topics: list[dict[str, Any]],
        settings: dict[str, Any],
        *,
        elapsed: float,
    ) -> list[dict[str, Any]]:
        seen: set[str] = set()
        ranked: list[dict[str, Any]] = []
        topic_names = [topic.get("name") or "" for topic in topics if topic.get("name")]
        course_terms = [course.get("name") or "", course.get("university") or "", course.get("major") or "", course.get("school") or ""]
        remaining = str(course.get("remaining_time") or "")
        student_level = str(course.get("student_level") or "")

        for item in candidates:
            url = item.get("url") or ""
            norm_url = self._normalize_url(url)
            if not norm_url or norm_url in seen:
                continue
            seen.add(norm_url)
            text = f"{item.get('title') or ''} {item.get('summary') or ''}".lower()
            matched_topics = [name for name in topic_names if name and name.lower() in text]
            score = 10.0
            for term in course_terms:
                if term and term.lower() in text:
                    score += 14
            score += min(32, len(matched_topics) * 8)
            score += self._platform_score(item.get("platform") or "", item.get("source_type") or "", student_level)
            if re.search(r"期末|考试|复习|笔记|真题|答案|实验|作业|课程资料", text):
                score += 10
            if re.search(r"官方|大学|课程|公开课|mooc", text):
                score += 5
            if item.get("raw", {}).get("stars"):
                score += min(8, float(item["raw"]["stars"]) / 100)
            is_fallback = bool((item.get("raw") or {}).get("fallback")) or item.get("source_type") == "search"
            if is_fallback:
                score = min(score - 24, 30)

            item["score"] = round(score, 1)
            item["matched_topics"] = matched_topics[:5]
            item["risk_level"] = "E" if is_fallback else self._risk_level(item, course_terms, matched_topics)
            item["watch_priority"] = "备查" if is_fallback else self._watch_priority(score, item)
            item["use_case"] = self._use_case(item, remaining, student_level)
            item["reason"] = self._reason(item, course, matched_topics)
            item["recommendation"] = self._recommendation(item, remaining, student_level)
            item["summary"] = compact_snippet(item.get("summary") or "暂无摘要，建议打开后先看目录、评论区和发布时间。", 180)
            item["query"] = item.get("query") or ""
            research_meta = {
                "online_source_timeout": settings["timeout"],
                "per_source_limit": settings["limit"],
                "elapsed_seconds": round(elapsed, 1),
            }
            item["research_meta"] = research_meta
            raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
            raw["research_meta"] = research_meta
            item["raw"] = raw
            ranked.append(item)

        ranked.sort(key=lambda item: (item.get("score", 0), item.get("watch_priority") == "必看"), reverse=True)
        return ranked[: min(36, max(12, settings["limit"] * 4))]

    @staticmethod
    def _platform_score(platform: str, source_type: str, student_level: str) -> float:
        score = 0.0
        if "Bilibili" in platform or source_type == "video":
            score += 10 if "完全没学" in student_level or "听过课" in student_level else 6
        if "GitHub" in platform:
            score += 8
        if "小红书" in platform:
            score += 6
        if "MOOC" in platform or "公开课" in platform:
            score += 8
        if source_type == "article":
            score += 4
        return score

    @staticmethod
    def _risk_level(item: dict[str, Any], course_terms: list[str], matched_topics: list[str]) -> str:
        text = f"{item.get('title') or ''} {item.get('summary') or ''}".lower()
        if any(term and term.lower() in text for term in course_terms[:2]) and matched_topics:
            return "C"
        if matched_topics or item.get("platform") in {"Bilibili", "GitHub", "MOOC/公开课"}:
            return "D"
        return "E"

    @staticmethod
    def _watch_priority(score: float, item: dict[str, Any]) -> str:
        if score >= 42:
            return "必看"
        if score >= 28:
            return "选看"
        return "备查"

    @staticmethod
    def _use_case(item: dict[str, Any], remaining: str, student_level: str) -> str:
        platform = item.get("platform") or ""
        source_type = item.get("source_type") or ""
        if "Bilibili" in platform or source_type == "video":
            return "补基础概念和操作流程，适合先看目录再倍速跳重点。"
        if "小红书" in platform:
            return "看学长学姐笔记、考试提醒和资料线索，只做辅助判断。"
        if "GitHub" in platform:
            return "查课程资料、实验代码、复习仓库，可导入为低权重补充资料。"
        if "MOOC" in platform:
            return "系统补课，用来理解概念，不直接替代老师资料。"
        if "1天" in remaining or "小时" in remaining:
            return "只查不会的关键词，不展开泛读。"
        return "补充理解和寻找同课资料线索。"

    @staticmethod
    def _reason(item: dict[str, Any], course: dict[str, Any], matched_topics: list[str]) -> str:
        parts = []
        if matched_topics:
            parts.append("命中考点：" + "、".join(matched_topics[:3]))
        if course.get("name") and course["name"] in f"{item.get('title') or ''} {item.get('summary') or ''}":
            parts.append(f"标题/摘要包含课程名「{course['name']}」")
        if item.get("platform"):
            parts.append(f"来源类型为 {item['platform']}")
        parts.append("网络资料默认低于老师资料，建议用于补理解和找线索。")
        return "；".join(parts)

    @staticmethod
    def _recommendation(item: dict[str, Any], remaining: str, student_level: str) -> str:
        if item.get("watch_priority") == "必看":
            return "先打开，重点看目录、评论和与当前知识地图匹配的部分。"
        if "小时" in remaining or "1天" in remaining:
            return "临考只看命中考点段落，不建议完整看完。"
        if "完全没学" in student_level and (item.get("source_type") == "video"):
            return "先用 1.5x 速度看前 20 分钟建立框架，再回到老师资料刷题。"
        return "作为补充资料处理，确认有用后再加入知识库。"

    def _fetch_json(self, url: str, timeout: float) -> dict[str, Any]:
        text = self._fetch_text(url, timeout, accept="application/json")
        return json.loads(text)

    @staticmethod
    def _fetch_text(url: str, timeout: float, accept: str = "text/html") -> str:
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 KeyBoyResearch/1.0",
                "Accept": accept,
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.7",
            },
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read().decode("utf-8", errors="ignore")

    @staticmethod
    def _fallback_link(platform: str, query: str, reason: str) -> dict[str, Any]:
        plain_query = re.sub(r"\bsite:[^\s)]+", "", query, flags=re.I)
        plain_query = re.sub(r"\bOR\b|[()\"]", " ", plain_query, flags=re.I)
        plain_query = re.sub(r"\s+", " ", plain_query).strip() or query
        if "Bilibili" in platform:
            url = "https://search.bilibili.com/all?" + urllib.parse.urlencode({"keyword": plain_query})
            source_type = "video"
        elif "GitHub" in platform:
            url = "https://github.com/search?" + urllib.parse.urlencode({"q": plain_query, "type": "repositories"})
            source_type = "repository"
        elif "小红书" in platform:
            url = "https://www.xiaohongshu.com/search_result?" + urllib.parse.urlencode({"keyword": plain_query})
            source_type = "note"
        elif "知乎" in platform:
            url = "https://www.zhihu.com/search?" + urllib.parse.urlencode({"type": "content", "q": plain_query})
            source_type = "article"
        elif "CSDN" in platform:
            url = "https://so.csdn.net/so/search?" + urllib.parse.urlencode({"q": plain_query})
            source_type = "article"
        elif "MOOC" in platform or "公开课" in platform:
            url = "https://www.icourse163.org/search.htm?" + urllib.parse.urlencode({"search": plain_query})
            source_type = "course"
        else:
            url = "https://www.bing.com/search?" + urllib.parse.urlencode({"q": plain_query})
            source_type = "search"
        return {
            "title": f"{platform} 精准检索：{plain_query}",
            "platform": platform,
            "url": url,
            "summary": reason,
            "source_type": source_type,
            "risk_level": "E",
            "watch_priority": "备查",
            "raw": {"fallback": True},
        }

    @staticmethod
    def _clean_text(value: str) -> str:
        text = re.sub(r"<.*?>", "", value or "")
        text = html.unescape(text)
        return re.sub(r"\s+", " ", text).strip()

    @staticmethod
    def _decode_js_string(value: str) -> str:
        if not value:
            return ""
        try:
            return json.loads(f'"{value}"')
        except json.JSONDecodeError:
            return value.replace("\\u002F", "/").replace("\\/", "/")

    @staticmethod
    def _english_query(query: str) -> str:
        mapping = {
            "软件工程": "software engineering",
            "测试用例": "test cases",
            "单元测试": "unit testing",
            "白盒测试": "white box testing",
            "黑盒测试": "black box testing",
            "条件覆盖": "condition coverage",
            "判定覆盖": "decision coverage",
            "等价类划分": "equivalence partitioning",
            "边界值分析": "boundary value analysis",
        }
        terms = []
        for chinese, english in mapping.items():
            if chinese in query:
                terms.append(english)
        if "JUnit" in query:
            terms.append("JUnit")
        if "Java" in query:
            terms.append("Java")
        return " ".join(dict.fromkeys(terms)) or query

    @staticmethod
    def _normalize_url(url: str) -> str:
        if not url:
            return ""
        parsed = urllib.parse.urlparse(url)
        if not parsed.scheme or not parsed.netloc:
            return url.strip()
        return urllib.parse.urlunparse((parsed.scheme, parsed.netloc, parsed.path.rstrip("/"), "", "", ""))

    @staticmethod
    def _platform_from_url(url: str) -> str:
        host = urllib.parse.urlparse(url).netloc.lower()
        if "bilibili" in host:
            return "Bilibili"
        if "xiaohongshu" in host or "xhslink" in host:
            return "小红书笔记"
        if "zhihu" in host:
            return "知乎"
        if "csdn" in host:
            return "CSDN"
        if "github" in host:
            return "GitHub"
        if "icourse163" in host or "xuetangx" in host or "mooc" in host:
            return "MOOC/公开课"
        return "开放网页"

    @staticmethod
    def _source_type_from_url(url: str) -> str:
        host = urllib.parse.urlparse(url).netloc.lower()
        if "bilibili" in host:
            return "video"
        if "github" in host:
            return "repository"
        if "xiaohongshu" in host:
            return "note"
        return "article"

    @staticmethod
    def _platform_from_query(query: str) -> str:
        if "xiaohongshu" in query:
            return "小红书笔记"
        if "MOOC" in query or "公开课" in query:
            return "MOOC/公开课"
        if "zhihu" in query or "知乎" in query:
            return "知乎"
        if "csdn" in query or "CSDN" in query:
            return "CSDN"
        return "开放网页"


class ExamStyleAgent:
    def __init__(self, llm: LLMProvider):
        self.llm = llm

    def clone_style(self, course_id: str) -> dict[str, Any]:
        materials = db.query_all(
            "SELECT filename, parsed_text FROM Material WHERE course_id = ? AND (filename LIKE '%往年%' OR filename LIKE '%真题%' OR filename LIKE '%模拟%' OR filename LIKE '%试卷%')",
            (course_id,),
        )
        topics = db.query_all("SELECT name FROM Topic WHERE course_id = ? ORDER BY importance LIMIT 5", (course_id,))
        fallback = {
            "question_type_distribution": {"简答": 4, "综合": 2},
            "style": ["概念辨析", "流程应用", "综合分析"],
            "difficulty": "中等",
            "high_frequency_topics": [topic["name"] for topic in topics],
            "prediction_confidence": "低" if not materials else "中等",
            "reason": "当前基于已上传往年题/样题和高优先级考点推断，仅作为练习方向。",
        }
        context_text = "\n".join(material["parsed_text"][:1500] for material in materials if material.get("parsed_text"))
        if not context_text:
            return fallback
        prompt = f"""分析以下往年题资料，总结考试风格，不能说必考，只能给高优先级练习方向：
{context_text}

输出 strict JSON:
{{
  "question_type_distribution": {{"简答": 5, "综合": 2}},
  "style": ["工具流程", "应用分析"],
  "difficulty": "中等偏应用",
  "high_frequency_topics": ["考点"],
  "prediction_confidence": "中等",
  "reason": "原因"
}}"""
        parsed, result = self.llm.chat_json([{"role": "user", "content": prompt}], fallback=fallback, timeout=25)
        return parsed if isinstance(parsed, dict) and result.used_remote_model else fallback


class ExamStrategyAgent:
    def generate(self, course_id: str) -> dict[str, Any]:
        course = db.query_one("SELECT * FROM Course WHERE id = ?", (course_id,)) or {}
        topics = [parse_topic_row(row) for row in db.query_all("SELECT * FROM Topic WHERE course_id = ?", (course_id,))]
        questions = [parse_question_row(row) for row in db.query_all("SELECT * FROM Question WHERE course_id = ? AND is_active = 1", (course_id,))]
        materials = db.query_all("SELECT filename, material_type, weight_level FROM Material WHERE course_id = ?", (course_id,))
        mistakes = db.query_all("SELECT * FROM Mistake WHERE course_id = ?", (course_id,))

        topics.sort(key=topic_sort_key)
        material_summary = self._material_summary(materials)
        question_distribution = Counter(q.get("type") or "未分类" for q in questions)
        topic_groups = {
            level: [
                {
                    "id": topic["id"],
                    "name": topic["name"],
                    "summary": topic["summary"],
                    "mastery_score": topic["mastery_score"],
                    "source_refs": topic["source_refs"][:2],
                    "possible_question_types": topic["possible_question_types"][:3],
                }
                for topic in topics
                if topic.get("importance") == level
            ]
            for level in ["S", "A", "B", "C", "D"]
        }
        high_priority = topic_groups["S"] + topic_groups["A"] or topic_groups["B"][:5]
        weak_topics = [
            topic for topic in topics
            if topic.get("importance") in {"S", "A", "B"} and float(topic.get("mastery_score") or 0) < 3
        ]

        coverage_notes = []
        if not material_summary["has_notice"]:
            coverage_notes.append("缺考试通知/考试范围：题型和重点判断可信度会下降。")
        if not material_summary["has_past_exam"]:
            coverage_notes.append("缺往年题/样题：只能根据老师资料推断出题风格。")
        if material_summary["teacher_materials"] == 0:
            coverage_notes.append("缺 S/A 级老师资料：需要先上传 PPT、作业或考试范围。")
        if not coverage_notes:
            coverage_notes.append("S/A/B 级资料结构较完整，可以直接进入题型训练。")

        confidence = "高" if material_summary["has_notice"] and material_summary["teacher_materials"] > 0 else "中"
        if not materials or (not material_summary["has_notice"] and not material_summary["has_past_exam"]):
            confidence = "低"

        strategy = {
            "course_name": course.get("name") or "未知课程",
            "exam_type": course.get("exam_type") or "未明确",
            "target_score": course.get("target_score") or "80+",
            "remaining_time": course.get("remaining_time") or "1天",
            "confidence": confidence,
            "material_summary": material_summary,
            "topic_groups": topic_groups,
            "question_type_distribution": dict(question_distribution) or {"简答题": 3, "综合题": 1},
            "style": self._style_from_inputs(material_summary, questions, topics),
            "highest_priority_topics": high_priority[:8],
            "weak_topics": [
                {"id": topic["id"], "name": topic["name"], "importance": topic["importance"], "mastery_score": topic["mastery_score"]}
                for topic in weak_topics[:8]
            ],
            "score_ladder": self._score_ladder(high_priority, weak_topics),
            "next_actions": self._next_actions(material_summary, topics, questions, mistakes),
            "risk_notes": coverage_notes,
        }
        return strategy

    @staticmethod
    def _material_summary(materials: list[dict[str, Any]]) -> dict[str, Any]:
        by_weight = Counter((m.get("weight_level") or "C") for m in materials)
        return {
            "total": len(materials),
            "by_weight": dict(by_weight),
            "has_notice": any((m.get("weight_level") or "") == "S" for m in materials),
            "has_past_exam": any((m.get("material_type") or "").startswith("往年") for m in materials),
            "teacher_materials": sum(1 for m in materials if (m.get("weight_level") or "") in {"S", "A"}),
            "materials": sorted(materials, key=lambda m: weight_rank(m.get("weight_level"))),
        }

    @staticmethod
    def _style_from_inputs(material_summary: dict[str, Any], questions: list[dict[str, Any]], topics: list[dict[str, Any]]) -> dict[str, Any]:
        qtypes = Counter(q.get("type") or "简答题" for q in questions)
        possible = Counter()
        for topic in topics:
            for qtype in topic.get("possible_question_types", []):
                possible[qtype] += 1
        style = ["概念辨析", "简答输出"]
        if any("综合" in key for key in list(qtypes) + list(possible)):
            style.append("综合应用")
        if material_summary["has_past_exam"]:
            style.append("往年题风格参考")
        if material_summary["has_notice"]:
            style.append("考试范围驱动")
        return {
            "labels": style,
            "difficulty": "中等偏应用" if "综合应用" in style else "中等",
            "reason": "根据题库题型、知识点可能题型和资料权重推断，仅作为复习策略，不承诺预测命中。",
        }

    @staticmethod
    def _score_ladder(high_priority: list[dict[str, Any]], weak_topics: list[dict[str, Any]]) -> dict[str, list[str]]:
        must = [topic["name"] for topic in high_priority[:4]]
        weak = [topic["name"] for topic in weak_topics[:4]]
        return {
            "pass": must[:3] or ["先上传资料并生成知识地图"],
            "80+": (must + weak)[:5] or ["完成 A/B 级考点简答题训练"],
            "90+": (must + weak)[:6] + ["综合题模板", "错题二刷"],
        }

    @staticmethod
    def _next_actions(
        material_summary: dict[str, Any],
        topics: list[dict[str, Any]],
        questions: list[dict[str, Any]],
        mistakes: list[dict[str, Any]],
    ) -> list[dict[str, str]]:
        actions = []
        if material_summary["total"] == 0:
            actions.append({"type": "materials", "title": "先上传老师 PPT、考试通知或往年题"})
        if material_summary["total"] > 0 and not topics:
            actions.append({"type": "knowledge-map", "title": "生成知识地图和考点优先级"})
        if topics and not questions:
            actions.append({"type": "practice", "title": "按 S/A/B 级考点生成题型训练"})
        if mistakes:
            actions.append({"type": "mistake", "title": "重做低于 7 分的 Teach-back 错题"})
        actions.append({"type": "open-book", "title": "生成开卷定位索引"})
        actions.append({"type": "exam-pack", "title": "导出考前打印包"})
        return actions[:5]


class OpenBookIndexAgent:
    def generate(self, course_id: str) -> dict[str, Any]:
        course = db.query_one("SELECT * FROM Course WHERE id = ?", (course_id,)) or {}
        topics = [parse_topic_row(row) for row in db.query_all("SELECT * FROM Topic WHERE course_id = ?", (course_id,))]
        topics.sort(key=topic_sort_key)
        rows = []
        for topic in topics[:18]:
            refs = topic.get("source_refs", [])[:4]
            if not refs:
                continue
            keywords = self._keywords_for_topic(topic)
            rows.append(
                {
                    "topic_id": topic["id"],
                    "topic": topic["name"],
                    "importance": topic.get("importance") or "B",
                    "keywords": keywords,
                    "locations": [
                        {
                            "material": ref.get("material"),
                            "page": ref.get("page"),
                            "weight": ref.get("weight"),
                            "snippet": ref.get("snippet"),
                        }
                        for ref in refs
                    ],
                    "likely_questions": self._likely_questions(topic),
                    "answer_frame": self._answer_frame(topic),
                    "target_seconds": 45 if topic.get("importance") in {"S", "A"} else 75,
                }
            )
        return {
            "course_name": course.get("name") or "未知课程",
            "exam_type": course.get("exam_type") or "未明确",
            "rows": rows,
            "tips": [
                "先用题目关键词定位资料，再补充答案模板，不要从第一页开始翻。",
                "S/A 级资料优先；网络资料只能用于补理解，不能压过老师资料。",
                "每个高优先级考点至少记住 2 个检索词和 1 个页码位置。",
            ],
        }

    @staticmethod
    def _keywords_for_topic(topic: dict[str, Any]) -> list[str]:
        terms = [topic.get("name") or ""]
        for ref in topic.get("source_refs", []):
            snippet = ref.get("snippet") or ""
            for term in KNOWN_TOPIC_TERMS:
                if term.lower() in snippet.lower() and term not in terms:
                    terms.append(term)
        for qtype in topic.get("possible_question_types", []):
            if qtype not in terms:
                terms.append(qtype)
        return [term for term in terms if term][:6]

    @staticmethod
    def _likely_questions(topic: dict[str, Any]) -> list[str]:
        name = topic.get("name") or "该知识点"
        qtypes = topic.get("possible_question_types") or ["简答题"]
        questions = []
        if any("名词" in q for q in qtypes):
            questions.append(f"{name} 是什么？")
        if any("简答" in q for q in qtypes):
            questions.append(f"简述 {name} 的作用和应用场景。")
        if any("综合" in q or "分析" in q for q in qtypes):
            questions.append(f"结合课程资料分析 {name} 在综合流程中的作用。")
        return questions or [f"说明 {name} 的定义、作用和资料依据。"]

    @staticmethod
    def _answer_frame(topic: dict[str, Any]) -> str:
        name = topic.get("name") or "该知识点"
        return f"{name}：定义 -> 关键作用 -> 课程资料/实验流程 -> 易错点。"


class AdaptiveLearningAgent:
    def get_loop(self, course_id: str) -> dict[str, Any]:
        course = db.query_one("SELECT * FROM Course WHERE id = ?", (course_id,))
        if not course:
            return {"error": "Course not found"}

        topics = [
            parse_topic_row(row)
            for row in db.query_all("SELECT * FROM Topic WHERE course_id = ?", (course_id,))
        ]
        topics = [topic for topic in topics if not is_noise_topic(str(topic.get("name") or ""))]
        questions = [
            parse_question_row(row)
            for row in db.query_all("SELECT * FROM Question WHERE course_id = ? AND is_active = 1 ORDER BY created_at DESC LIMIT 80", (course_id,))
        ]
        mistakes = db.query_all(
            "SELECT * FROM Mistake WHERE course_id = ? ORDER BY created_at DESC LIMIT 60",
            (course_id,),
        )
        materials_count = db.query_one("SELECT COUNT(*) as c FROM Material WHERE course_id = ?", (course_id,))["c"]

        self._ensure_review_items(course_id, topics, questions, mistakes)

        now = self._now_iso()
        due_items = [
            self._parse_review_item(row)
            for row in db.query_all(
                """
                SELECT * FROM ReviewItem
                WHERE course_id = ?
                  AND COALESCE(status, 'scheduled') != 'archived'
                  AND (due_at IS NULL OR due_at <= ?)
                ORDER BY priority DESC, due_at ASC, created_at ASC
                LIMIT 12
                """,
                (course_id, now),
            )
        ]
        weak_topics = self._weak_topics(topics)
        review_stats = self._review_stats(course_id, now)
        hours_left = self._remaining_hours(course)
        mode = self._mode_from_hours(hours_left)

        return {
            "course_id": course_id,
            "course_name": course.get("name") or "未知课程",
            "mode": mode,
            "hours_left": hours_left,
            "today_goal": self._today_goal(materials_count, topics, questions, due_items, weak_topics, mode),
            "review_stats": review_stats,
            "due_items": due_items,
            "weak_topics": [
                {
                    "id": topic.get("id"),
                    "name": topic.get("name"),
                    "importance": topic.get("importance") or "B",
                    "mastery_score": float(topic.get("mastery_score") or 0),
                    "reason": self._weak_reason(topic),
                    "source_refs": (topic.get("source_refs") or [])[:2],
                }
                for topic in weak_topics[:8]
            ],
            "diagnostic": self._diagnostics(weak_topics or topics, questions),
            "protocol": self._protocol(mode, due_items, weak_topics),
            "next_actions": self._next_actions(materials_count, topics, questions, due_items, weak_topics),
            "mastery_forecast": self._mastery_forecast(topics, due_items, weak_topics),
        }

    def submit_review(self, item_id: str, score: float | int | str, user_answer: str = "") -> dict[str, Any]:
        item = db.query_one("SELECT * FROM ReviewItem WHERE id = ?", (item_id,))
        if not item:
            return {"error": "Review item not found"}

        normalized_score = max(0.0, min(5.0, float(score or 0)))
        old_interval = max(0.5, float(item.get("interval_days") or 1))
        old_ease = max(1.3, float(item.get("ease") or 2.3))
        old_priority = float(item.get("priority") or 0)

        if normalized_score >= 4.5:
            new_ease = min(3.0, old_ease + 0.1)
            new_interval = max(2.0, old_interval * new_ease)
            new_priority = max(1.0, old_priority - 2.2)
            status = "mastered" if new_interval >= 14 else "scheduled"
        elif normalized_score >= 3.2:
            new_ease = max(1.4, old_ease - 0.02)
            new_interval = max(1.0, old_interval * 1.45)
            new_priority = max(2.0, old_priority - 0.9)
            status = "scheduled"
        else:
            new_ease = max(1.3, old_ease - 0.18)
            new_interval = 0.5 if normalized_score < 2 else 1.0
            new_priority = min(10.0, old_priority + 1.4)
            status = "scheduled"

        due_at = (datetime.datetime.now() + datetime.timedelta(days=new_interval)).replace(microsecond=0).isoformat()
        metadata = safe_json_load(item.get("metadata_json"), {})
        attempts = metadata.get("attempts", [])
        attempts.append(
            {
                "score": normalized_score,
                "user_answer": compact_snippet(user_answer, 240),
                "submitted_at": self._now_iso(),
            }
        )
        metadata["attempts"] = attempts[-10:]
        metadata["last_score"] = normalized_score

        db.execute(
            """
            UPDATE ReviewItem
            SET priority = ?, status = ?, due_at = ?, interval_days = ?, ease = ?,
                metadata_json = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (new_priority, status, due_at, new_interval, new_ease, json_dumps(metadata), item_id),
        )
        self._update_topic_mastery(item, normalized_score)
        self._record_progress(item["course_id"], normalized_score)

        updated = db.query_one("SELECT * FROM ReviewItem WHERE id = ?", (item_id,))
        return {
            "status": "ok",
            "score": normalized_score,
            "next_due_at": due_at,
            "item": self._parse_review_item(updated) if updated else {},
        }

    def _ensure_review_items(
        self,
        course_id: str,
        topics: list[dict[str, Any]],
        questions: list[dict[str, Any]],
        mistakes: list[dict[str, Any]],
    ) -> None:
        existing = db.query_all(
            "SELECT item_type, topic_id, question_id, title FROM ReviewItem WHERE course_id = ?",
            (course_id,),
        )
        existing_topic_keys = {
            row.get("topic_id") or row.get("title") or ""
            for row in existing
            if row.get("item_type") == "topic"
        }
        existing_question_ids = {
            row.get("question_id") or ""
            for row in existing
            if row.get("item_type") == "question"
        }
        existing_mistake_question_ids = {
            row.get("question_id") or ""
            for row in existing
            if row.get("item_type") == "mistake"
        }
        topic_lookup = {topic.get("id"): topic for topic in topics if topic.get("id")}
        now = self._now_iso()

        for topic in sorted(topics, key=topic_sort_key)[:14]:
            topic_id = topic.get("id") or ""
            key = topic_id or topic.get("name") or ""
            if key in existing_topic_keys:
                continue
            priority = self._topic_priority(topic)
            due_at = now if float(topic.get("mastery_score") or 0) < 3.2 else self._future_iso(1)
            self._insert_review_item(
                course_id=course_id,
                topic_id=topic_id,
                question_id=None,
                item_type="topic",
                title=topic.get("name") or "核心考点",
                prompt=f"不看资料，用 90 秒讲清「{topic.get('name') or '该考点'}」的定义、作用、考试问法和一个易错点。",
                answer=topic.get("exam_answer_full") or topic.get("exam_answer_short") or topic.get("summary") or "",
                priority=priority,
                due_at=due_at,
                source_refs=(topic.get("source_refs") or [])[:3],
                metadata={"importance": topic.get("importance") or "B", "seed": "topic"},
            )

        for question in questions[:24]:
            question_id = question.get("id") or ""
            topic_id = self._first_topic_id(question, topic_lookup)
            if question_id in existing_question_ids:
                continue
            topic = topic_lookup.get(topic_id or "")
            priority = self._question_priority(question, topic)
            self._insert_review_item(
                course_id=course_id,
                topic_id=topic_id,
                question_id=question_id,
                item_type="question",
                title=question.get("type") or question.get("q_type") or "自测题",
                prompt=question.get("question_text") or "回答这道自测题。",
                answer=question.get("answer_full") or question.get("answer_short") or "",
                priority=priority,
                due_at=now,
                source_refs=(question.get("source_refs") or [])[:3],
                metadata={"difficulty": question.get("difficulty") or "中等", "seed": "question"},
            )

        for mistake in mistakes[:30]:
            question_id = mistake.get("question_id") or ""
            if not question_id:
                continue
            question = db.query_one("SELECT * FROM Question WHERE id = ?", (question_id,))
            parsed_question = parse_question_row(question) if question else {}
            topic_id = self._first_topic_id(parsed_question, topic_lookup)
            title = f"错题回炉：{compact_snippet(parsed_question.get('question_text') or mistake.get('correct_answer') or '低分题', 48)}"
            if question_id in existing_mistake_question_ids:
                continue
            self._insert_review_item(
                course_id=course_id,
                topic_id=topic_id,
                question_id=question_id,
                item_type="mistake",
                title=title,
                prompt=parsed_question.get("question_text") or "重做这道错题，并补齐缺失采分点。",
                answer=mistake.get("correct_answer") or parsed_question.get("answer_full") or "",
                priority=9.6,
                due_at=now,
                source_refs=(parsed_question.get("source_refs") or [])[:3],
                metadata={"mistake_type": mistake.get("mistake_type") or "错题", "seed": "mistake"},
            )

    def _insert_review_item(
        self,
        *,
        course_id: str,
        topic_id: str | None,
        question_id: str | None,
        item_type: str,
        title: str,
        prompt: str,
        answer: str,
        priority: float,
        due_at: str,
        source_refs: list[dict[str, Any]],
        metadata: dict[str, Any],
    ) -> None:
        db.execute(
            """
            INSERT INTO ReviewItem (
                id, course_id, topic_id, question_id, item_type, title, prompt, answer,
                priority, status, due_at, interval_days, ease, source_refs_json, metadata_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                db.generate_id(),
                course_id,
                topic_id or None,
                question_id or None,
                item_type,
                title,
                prompt,
                answer,
                priority,
                "scheduled",
                due_at,
                1,
                2.3,
                json_dumps(source_refs),
                json_dumps(metadata),
            ),
        )

    def _review_stats(self, course_id: str, now: str) -> dict[str, int]:
        total = db.query_one("SELECT COUNT(*) as c FROM ReviewItem WHERE course_id = ?", (course_id,))["c"]
        due = db.query_one(
            """
            SELECT COUNT(*) as c FROM ReviewItem
            WHERE course_id = ? AND COALESCE(status, 'scheduled') != 'archived'
              AND (due_at IS NULL OR due_at <= ?)
            """,
            (course_id, now),
        )["c"]
        mastered = db.query_one(
            "SELECT COUNT(*) as c FROM ReviewItem WHERE course_id = ? AND status = 'mastered'",
            (course_id,),
        )["c"]
        future = max(0, total - due - mastered)
        return {"total": total, "due": due, "future": future, "mastered": mastered}

    @staticmethod
    def _parse_review_item(row: dict[str, Any] | None) -> dict[str, Any]:
        if not row:
            return {}
        item = dict(row)
        item["source_refs"] = safe_json_load(item.get("source_refs_json"), [])
        item["metadata"] = safe_json_load(item.get("metadata_json"), {})
        item["priority"] = float(item.get("priority") or 0)
        item["interval_days"] = float(item.get("interval_days") or 1)
        item["ease"] = float(item.get("ease") or 2.3)
        return item

    @staticmethod
    def _now_iso() -> str:
        return datetime.datetime.now().replace(microsecond=0).isoformat()

    @staticmethod
    def _future_iso(days: float) -> str:
        return (datetime.datetime.now() + datetime.timedelta(days=days)).replace(microsecond=0).isoformat()

    @staticmethod
    def _first_topic_id(question: dict[str, Any], topic_lookup: dict[str, dict[str, Any]]) -> str | None:
        for topic_id in question.get("topic_ids") or []:
            if topic_id in topic_lookup:
                return topic_id
        return None

    @staticmethod
    def _topic_priority(topic: dict[str, Any]) -> float:
        importance_score = {"S": 9.2, "A": 8.0, "B": 6.2, "C": 4.4}.get((topic.get("importance") or "B").upper(), 4.0)
        mastery = float(topic.get("mastery_score") or 0)
        source_bonus = min(1.0, len(topic.get("source_refs") or []) * 0.25)
        return round(min(10.0, importance_score + max(0, 3.5 - mastery) * 0.55 + source_bonus), 2)

    def _question_priority(self, question: dict[str, Any], topic: dict[str, Any] | None) -> float:
        difficulty_score = {"困难": 1.5, "较难": 1.2, "中等": 0.8, "简单": 0.3}.get(question.get("difficulty") or "中等", 0.8)
        topic_score = self._topic_priority(topic) if topic else 6.0
        return round(min(10.0, topic_score + difficulty_score), 2)

    @staticmethod
    def _weak_topics(topics: list[dict[str, Any]]) -> list[dict[str, Any]]:
        candidates = [
            topic for topic in topics
            if (topic.get("importance") or "B").upper() in {"S", "A", "B"}
            and float(topic.get("mastery_score") or 0) < 3.5
        ]
        return sorted(candidates, key=lambda topic: (topic_sort_key(topic)[0], float(topic.get("mastery_score") or 0), topic.get("name") or ""))

    @staticmethod
    def _weak_reason(topic: dict[str, Any]) -> str:
        importance = (topic.get("importance") or "B").upper()
        mastery = float(topic.get("mastery_score") or 0)
        if importance in {"S", "A"} and mastery < 2:
            return "高权重且掌握度很低，优先回炉。"
        if mastery < 3:
            return "还没达到考前可输出水平。"
        return "接近掌握，但需要再做一次间隔复习。"

    @staticmethod
    def _diagnostics(topics: list[dict[str, Any]], questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
        diagnostics: list[dict[str, Any]] = []
        for topic in topics[:5]:
            name = topic.get("name") or "核心考点"
            diagnostics.append(
                {
                    "topic_id": topic.get("id"),
                    "topic": name,
                    "importance": topic.get("importance") or "B",
                    "prompt": f"闭卷口述：{name} 的定义、作用、考试问法和易错点分别是什么？",
                    "expected": topic.get("exam_answer_short") or topic.get("summary") or "",
                    "source_refs": (topic.get("source_refs") or [])[:2],
                }
            )
        if not diagnostics and questions:
            for question in questions[:4]:
                diagnostics.append(
                    {
                        "topic_id": None,
                        "topic": question.get("type") or "自测题",
                        "importance": question.get("difficulty") or "中等",
                        "prompt": question.get("question_text") or "",
                        "expected": question.get("answer_short") or question.get("answer_full") or "",
                        "source_refs": (question.get("source_refs") or [])[:2],
                    }
                )
        return diagnostics

    @staticmethod
    def _protocol(mode: str, due_items: list[dict[str, Any]], weak_topics: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if mode == "rescue":
            return [
                {"label": "15min", "title": "只看到期错题和 S/A 薄弱点", "detail": "不扩展新资料，先保住能直接得分的答案骨架。"},
                {"label": "25min", "title": "口述高权重考点", "detail": "每个考点用 90 秒说出定义、作用、出处和易错点。"},
                {"label": "10min", "title": "生成考前包", "detail": "把已经掌握的内容压成最后打印材料。"},
            ]
        if due_items or weak_topics:
            return [
                {"label": "20min", "title": "清空到期队列", "detail": f"先处理 {min(len(due_items), 6)} 个到期项。"},
                {"label": "30min", "title": "补弱点", "detail": "围绕掌握度低于 3.5 的 S/A/B 考点做自测。"},
                {"label": "10min", "title": "更新证据", "detail": "对答不出的点回到资料来源或开卷索引。"},
            ]
        return [
            {"label": "25min", "title": "保持复习节奏", "detail": "没有紧急到期项，继续生成题库或学习产物。"},
            {"label": "15min", "title": "抽查最高权重点", "detail": "随机口述 3 个 S/A 考点，确认没有遗忘。"},
        ]

    @staticmethod
    def _next_actions(
        materials_count: int,
        topics: list[dict[str, Any]],
        questions: list[dict[str, Any]],
        due_items: list[dict[str, Any]],
        weak_topics: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        actions = []
        if materials_count == 0:
            actions.append({"title": "先上传老师资料", "type": "materials", "priority": 10})
        if materials_count > 0 and not topics:
            actions.append({"title": "生成知识地图，建立考点结构", "type": "knowledge-map", "priority": 9})
        if due_items:
            actions.append({"title": f"处理 {min(len(due_items), 6)} 个到期复习项", "type": "learning-loop", "priority": 8})
        if weak_topics:
            actions.append({"title": "围绕薄弱点生成/刷新题库", "type": "practice", "priority": 7})
        if topics and not questions:
            actions.append({"title": "生成第一批自测题", "type": "practice", "priority": 6})
        if topics:
            actions.append({"title": "把薄弱点做成考前资料", "type": "studio", "priority": 5})
        return sorted(actions, key=lambda item: item["priority"], reverse=True)[:5]

    @staticmethod
    def _today_goal(
        materials_count: int,
        topics: list[dict[str, Any]],
        questions: list[dict[str, Any]],
        due_items: list[dict[str, Any]],
        weak_topics: list[dict[str, Any]],
        mode: str,
    ) -> str:
        prefix = "极限模式：" if mode == "rescue" else "今日闭环："
        if materials_count == 0:
            return "先上传老师资料，否则后续判断没有依据。"
        if not topics:
            return "先生成知识地图，把资料变成可复习考点。"
        if due_items:
            return f"{prefix}完成 {min(len(due_items), 6)} 个到期复习项，并把低分项自动推迟到下一轮。"
        if weak_topics:
            names = "、".join(topic.get("name", "") for topic in weak_topics[:3] if topic.get("name"))
            return f"{prefix}补强 {names or '高权重薄弱点'}，直到能口述答案骨架。"
        if not questions:
            return "生成题库并做第一轮 Teach-back，系统会据此建立错题和复习队列。"
        return "维持间隔复习节奏，抽查最高权重考点并更新考前包。"

    @staticmethod
    def _mastery_forecast(
        topics: list[dict[str, Any]],
        due_items: list[dict[str, Any]],
        weak_topics: list[dict[str, Any]],
    ) -> dict[str, int]:
        if topics:
            current = int(sum(min(5.0, float(topic.get("mastery_score") or 0)) for topic in topics) / (len(topics) * 5) * 100)
        else:
            current = 0
        boost = min(18, len(due_items) * 2 + max(0, 5 - len(weak_topics)))
        return {
            "current": current,
            "after_today": min(100, current + boost),
            "risk": max(0, min(100, len(weak_topics) * 12 + len(due_items) * 3)),
        }

    @staticmethod
    def _mode_from_hours(hours_left: float | None) -> str:
        if hours_left is not None and hours_left <= 24:
            return "rescue"
        if hours_left is not None and hours_left <= 72:
            return "cram"
        return "normal"

    @staticmethod
    def _remaining_hours(course: dict[str, Any]) -> float | None:
        if course.get("exam_date"):
            try:
                exam_date = datetime.datetime.strptime(course["exam_date"], "%Y-%m-%d").date()
                return max(0.0, (exam_date - datetime.date.today()).days * 24.0)
            except ValueError:
                pass
        text = str(course.get("remaining_time") or "").strip().lower()
        if not text:
            return None
        if any(token in text for token in ["今天", "今晚", "now", "today"]):
            return 0.0
        if "明天" in text or "tomorrow" in text:
            return 24.0
        if "后天" in text:
            return 48.0
        match = re.search(r"(\d+(?:\.\d+)?)", text)
        if not match:
            return None
        amount = float(match.group(1))
        if any(unit in text for unit in ["分钟", "min"]):
            return amount / 60
        if any(unit in text for unit in ["小时", "hour", "hr"]):
            return amount
        if any(unit in text for unit in ["周", "星期", "week"]):
            return amount * 7 * 24
        if any(unit in text for unit in ["月", "month"]):
            return amount * 30 * 24
        if any(unit in text for unit in ["天", "日", "day"]):
            return amount * 24
        return None

    @staticmethod
    def _update_topic_mastery(item: dict[str, Any], score: float) -> None:
        topic_id = item.get("topic_id")
        if not topic_id:
            return
        row = db.query_one("SELECT mastery_score FROM Topic WHERE id = ?", (topic_id,))
        if not row:
            return
        old = float(row.get("mastery_score") or 0)
        new_score = round(min(5.0, max(0.0, old * 0.58 + score * 0.42)), 2)
        db.execute("UPDATE Topic SET mastery_score = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (new_score, topic_id))

    @staticmethod
    def _record_progress(course_id: str, score: float) -> None:
        today = datetime.date.today().isoformat()
        row = db.query_one("SELECT * FROM StudyProgress WHERE course_id = ? AND study_date = ?", (course_id, today))
        correct = 1 if score >= 3.2 else 0
        if row:
            db.execute(
                """
                UPDATE StudyProgress
                SET questions_answered = questions_answered + 1,
                    correct_answers = correct_answers + ?
                WHERE course_id = ? AND study_date = ?
                """,
                (correct, course_id, today),
            )
        else:
            db.execute(
                """
                INSERT INTO StudyProgress (id, course_id, study_date, questions_answered, correct_answers)
                VALUES (?, ?, ?, ?, ?)
                """,
                (db.generate_id(), course_id, today, 1, correct),
            )


class DashboardAgent:
    def get_dashboard(self, course_id: str) -> dict[str, Any]:
        course = db.query_one("SELECT name, exam_date, remaining_time FROM Course WHERE id = ?", (course_id,))
        if not course:
            return {"error": "Course not found"}

        today = datetime.date.today().isoformat()
        progress = db.query_one("SELECT questions_answered, correct_answers FROM StudyProgress WHERE course_id = ? AND study_date = ?", (course_id, today))
        answered_today = progress["questions_answered"] if progress else 0
        correct_today = progress["correct_answers"] if progress else 0

        topics = [parse_topic_row(row) for row in db.query_all("SELECT * FROM Topic WHERE course_id = ?", (course_id,))]
        meaningful_topics = [topic for topic in topics if not is_noise_topic(str(topic.get("name") or ""))]
        display_topics = meaningful_topics or local_topics_from_chunks(course_id, limit=8)
        material_count = db.query_one("SELECT COUNT(*) as c FROM Material WHERE course_id = ?", (course_id,))["c"]
        question_count = db.query_one("SELECT COUNT(*) as c FROM Question WHERE course_id = ? AND is_active = 1", (course_id,))["c"]
        mistake_count = db.query_one("SELECT COUNT(*) as c FROM Mistake WHERE course_id = ?", (course_id,))["c"]
        if topics:
            mastery_percent = int(sum(min(5.0, topic["mastery_score"]) for topic in topics) / (len(topics) * 5) * 100)
        else:
            mastery_percent = int((correct_today / answered_today * 100)) if answered_today > 0 else 0

        days_left: int | str = "未设置"
        if course.get("exam_date"):
            try:
                exam_d = datetime.datetime.strptime(course["exam_date"], "%Y-%m-%d").date()
                days_left = max(0, (exam_d - datetime.date.today()).days)
            except ValueError:
                pass
        elif course.get("remaining_time"):
            days_left = course["remaining_time"]

        weak_priority = [topic for topic in display_topics if topic["importance"] in {"S", "A"} and topic["mastery_score"] < 3]
        tasks = []
        if material_count == 0:
            tasks.append({"title": "上传老师 PPT、考试通知或往年题", "type": "materials", "action": "去上传"})
        if material_count > 0 and not meaningful_topics:
            action = "重新生成" if topics else "生成"
            tasks.append({"title": "提取/清洗知识地图并标注考点优先级", "type": "knowledge-map", "action": action})
        if weak_priority:
            tasks.append({"title": f"强化 {len(weak_priority)} 个高优先级薄弱点", "type": "practice", "action": "开始刷题"})
        if mistake_count > 0:
            tasks.append({"title": f"复习 {mistake_count} 道错题", "type": "mistake", "action": "开始重练"})
        if not tasks:
            tasks.append({"title": "生成考前打印包并做最后一轮 Teach-back", "type": "exam-pack", "action": "生成"})

        top_topics = display_topics[:8]
        weak_topics = [
            topic for topic in top_topics
            if topic.get("importance") in {"S", "A", "B"} and float(topic.get("mastery_score") or 0) < 3
        ]
        material_summary = self._material_summary(course_id)
        source_evidence = self._source_evidence(top_topics)
        resource_summary = self._resource_summary(course_id, top_topics)
        cram_windows = self._cram_windows(course, top_topics, questions=[], mistake_count=mistake_count)
        hours_left = self._remaining_hours(course)
        mode = self._mode_from_hours(hours_left)

        return {
            "course_name": course["name"],
            "days_until_exam": days_left,
            "remaining_time": course.get("remaining_time") or "",
            "today_answered": answered_today,
            "mastery_percent": mastery_percent,
            "material_count": material_count,
            "topic_count": len(topics),
            "question_count": question_count,
            "mistake_count": mistake_count,
            "weak_priority_count": len(weak_priority),
            "estimated_score": min(100, 50 + int(mastery_percent * 0.45) + min(10, question_count)),
            "tasks": tasks,
            "war_room": {
                "mode": mode,
                "headline": self._mode_headline(mode),
                "rationale": self._war_room_rationale(days_left, hours_left, material_summary, weak_topics, mistake_count),
                "primary_goal": self._primary_goal(mode, weak_topics, top_topics),
                "hours_left": hours_left,
                "material_summary": material_summary,
                "resource_summary": resource_summary,
                "top_topics": [
                    {
                        "id": topic.get("id", ""),
                        "name": topic.get("name", ""),
                        "importance": topic.get("importance", "B"),
                        "mastery_score": topic.get("mastery_score", 0),
                        "exam_answer_short": topic.get("exam_answer_short", ""),
                        "source_refs": topic.get("source_refs", [])[:2],
                    }
                    for topic in top_topics[:6]
                ],
                "source_evidence": source_evidence[:6],
                "cram_windows": cram_windows,
            },
        }

    def get_streak(self, course_id: str) -> list[dict[str, Any]]:
        return db.query_all("SELECT study_date as date, questions_answered as count FROM StudyProgress WHERE course_id = ? ORDER BY study_date DESC LIMIT 30", (course_id,))

    @staticmethod
    def _material_summary(course_id: str) -> dict[str, Any]:
        materials = db.query_all("SELECT filename, material_type, weight_level FROM Material WHERE course_id = ?", (course_id,))
        weights = Counter((material.get("weight_level") or "C") for material in materials)
        return {
            "total": len(materials),
            "weights": dict(weights),
            "has_teacher_core": any((material.get("weight_level") or "") in {"S", "A"} for material in materials),
            "has_notice": any((material.get("weight_level") or "") == "S" for material in materials),
            "has_past_exam": any((material.get("material_type") or "").startswith("往年") for material in materials),
        }

    @staticmethod
    def _source_evidence(topics: list[dict[str, Any]]) -> list[dict[str, Any]]:
        evidence = []
        seen = set()
        for topic in topics:
            for ref in topic.get("source_refs", [])[:2]:
                key = (topic.get("name"), ref.get("material"), ref.get("page"), ref.get("snippet"))
                if key in seen:
                    continue
                seen.add(key)
                evidence.append(
                    {
                        "topic": topic.get("name"),
                        "importance": topic.get("importance"),
                        "material": ref.get("material"),
                        "page": ref.get("page"),
                        "weight": ref.get("weight"),
                        "snippet": ref.get("snippet"),
                    }
                )
        return evidence

    @staticmethod
    def _resource_summary(course_id: str, topics: list[dict[str, Any]]) -> dict[str, Any]:
        resources = db.query_all(
            "SELECT id, title, platform, score, watch_priority, risk_level, matched_topics_json FROM Resource WHERE course_id = ? ORDER BY score DESC, created_at DESC LIMIT 24",
            (course_id,),
        )
        topic_names = [topic.get("name") for topic in topics if topic.get("name")]
        covered = set()
        for resource in resources:
            for topic in safe_json_load(resource.get("matched_topics_json"), []):
                covered.add(topic)
        must_watch = [resource for resource in resources if (resource.get("watch_priority") or "") == "必看"]
        optional = [resource for resource in resources if (resource.get("watch_priority") or "") == "选看"]
        top = resources[0] if resources else {}
        return {
            "total": len(resources),
            "must_watch": len(must_watch),
            "optional": len(optional),
            "covered_topic_count": sum(1 for name in topic_names if name in covered),
            "topic_count": len(topic_names),
            "top_resource": {
                "id": top.get("id") or "",
                "title": top.get("title") or "",
                "platform": top.get("platform") or "",
                "score": top.get("score") or 0,
                "watch_priority": top.get("watch_priority") or "",
                "risk_level": top.get("risk_level") or "",
            } if top else {},
        }

    @staticmethod
    def _remaining_hours(course: dict[str, Any]) -> float | None:
        if course.get("exam_date"):
            try:
                exam_date = datetime.datetime.strptime(course["exam_date"], "%Y-%m-%d").date()
                return max(0.0, (exam_date - datetime.date.today()).days * 24.0)
            except ValueError:
                pass
        text = str(course.get("remaining_time") or "").strip().lower()
        if not text:
            return None
        if any(token in text for token in ["今天", "今晚", "now", "today", "马上", "立刻"]):
            return 0.0
        if "明天" in text or "tomorrow" in text:
            return 24.0
        if "后天" in text:
            return 48.0
        match = re.search(r"(\d+(?:\.\d+)?)", text)
        if not match:
            return None
        amount = float(match.group(1))
        if any(unit in text for unit in ["分钟", "min"]):
            return amount / 60
        if any(unit in text for unit in ["小时", "hour", "hr", "h"]):
            return amount
        if any(unit in text for unit in ["周", "星期", "week", "w"]):
            return amount * 7 * 24
        if any(unit in text for unit in ["月", "month"]):
            return amount * 30 * 24
        if any(unit in text for unit in ["天", "日", "day", "d"]):
            return amount * 24
        return None

    @staticmethod
    def _mode_from_hours(hours_left: float | None) -> str:
        if hours_left is not None and hours_left <= 24:
            return "rescue"
        if hours_left is not None and hours_left <= 72:
            return "cram"
        return "normal"

    @staticmethod
    def _mode_headline(mode: str) -> str:
        if mode == "rescue":
            return "自动进入极限抢救"
        if mode == "cram":
            return "自动进入冲刺压缩"
        return "保持常规冲刺"

    @staticmethod
    def _war_room_rationale(days_left: int | str, hours_left: float | None, material_summary: dict[str, Any], weak_topics: list[dict[str, Any]], mistake_count: int) -> list[str]:
        if hours_left is None:
            notes = [f"剩余时间：{days_left}。"]
        elif hours_left < 24:
            notes = [f"剩余时间：约 {max(1, int(hours_left))} 小时。"]
        else:
            notes = [f"剩余时间：约 {int(hours_left // 24)} 天。"]
        if material_summary["total"] == 0:
            notes.append("还没有资料入库，第一步不是聊天，而是上传老师资料。")
        elif not material_summary["has_teacher_core"]:
            notes.append("缺少 S/A 级资料，预测可信度会下降，先补考试范围、PPT、作业。")
        if weak_topics:
            notes.append(f"有 {len(weak_topics)} 个高优先级薄弱点，需要优先刷题和 Teach-back。")
        if mistake_count:
            notes.append(f"已有 {mistake_count} 道错题，临考前必须回炉。")
        return notes

    @staticmethod
    def _primary_goal(mode: str, weak_topics: list[dict[str, Any]], top_topics: list[dict[str, Any]]) -> str:
        if mode == "rescue":
            names = "、".join(topic.get("name", "") for topic in (weak_topics or top_topics)[:2] if topic.get("name"))
            return f"不再扩展学习面，只保住 {names or '最高权重考点'} 的答案骨架、错题回炉和开卷定位。"
        if mode == "cram":
            names = "、".join(topic.get("name", "") for topic in (weak_topics or top_topics)[:3] if topic.get("name"))
            return f"先保住 {names or '最高频考点'} 的定义、作用、资料出处和开卷定位。"
        return "按 S/A/B 权重推进：资料定位 -> 知识地图 -> 题型训练 -> 错题回炉。"

    @staticmethod
    def _cram_windows(course: dict[str, Any], topics: list[dict[str, Any]], questions: list[dict[str, Any]], mistake_count: int) -> list[dict[str, Any]]:
        topic_names = [topic.get("name", "") for topic in topics[:6] if topic.get("name")] or ["先上传资料并生成知识地图"]
        first_three = "、".join(topic_names[:3])
        return [
            {
                "window": "24h",
                "title": "建立考试最小闭环",
                "goal": f"完成 {first_three} 的压缩答案和题型训练。",
                "actions": [
                    "生成考试策略，确认 S/A/B 权重。",
                    "每个高优先级考点写一版 4 句答案：定义、作用、流程、出处。",
                    "生成开卷索引，至少记住每个考点 2 个检索词。",
                ],
            },
            {
                "window": "6h",
                "title": "只练能直接涨分的输出",
                "goal": "不再扩展新资料，集中处理高权重薄弱点和错题。",
                "actions": [
                    f"重做错题 {mistake_count} 道；没有错题就生成 10 道核心题。",
                    "把每道题控制在 90 秒内说出答案骨架。",
                    "开卷课优先演练定位速度，不从第一页开始翻。",
                ],
            },
            {
                "window": "2h",
                "title": "打印与背诵最终包",
                "goal": "只看能上考场的材料，不再做泛学习。",
                "actions": [
                    "导出考前抢救包。",
                    "背最高优先级考点的关键词、页码、答案框架。",
                    "最后一遍 Teach-back：低于 7 分的题只背标准答案骨架。",
                ],
            },
        ]


class KeyBoyV2System:
    def __init__(self):
        self.llm = LLMProvider()
        self.profile_agent = CourseProfileAgent(self.llm)
        self.map_agent = KnowledgeMapAgent(self.llm)
        self.plan_agent = CrammingPlanAgent(self.llm)
        self.practice_agent = PracticeAgent(self.llm)
        self.teach_agent = TeachBackAgent(self.llm)
        self.qa_agent = SourceQAAgent(self.llm)
        self.artifact_agent = StudyArtifactAgent(self.llm)
        self.pack_agent = ExamPackAgent(self.llm)
        self.resource_agent = ResourceDiscoveryAgent(self.llm)
        self.style_agent = ExamStyleAgent(self.llm)
        self.strategy_agent = ExamStrategyAgent()
        self.open_book_agent = OpenBookIndexAgent()
        self.dashboard_agent = DashboardAgent()
        self.adaptive_agent = AdaptiveLearningAgent()
