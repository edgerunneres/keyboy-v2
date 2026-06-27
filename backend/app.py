import argparse
import datetime
import json
import mimetypes
import os
import shutil
import traceback
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, quote
from pathlib import Path
import cgi

from . import database as db
from . import concept_graph
from . import ingest
from . import retrieval
from .agents import KeyBoyV2System, classify_material, insert_topics, parse_topic_row, safe_json_load
from .jobs import JOBS

ROOT = Path(__file__).resolve().parents[1]
WEB_ROOT = ROOT / "web"
UPLOAD_DIR = ROOT / "data" / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

SYSTEM = KeyBoyV2System()


def _json_dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def _read_json(handler: BaseHTTPRequestHandler) -> dict:
    length = int(handler.headers.get("Content-Length", 0))
    if length <= 0:
        return {}
    return json.loads(handler.rfile.read(length) or b"{}")


def _store_parsed_document(course_id: str, material_id: str, filename: str, parsed: dict, conn) -> list[dict]:
    for page in parsed.get("pages") or []:
        page_id = db.generate_id()
        page["id"] = page_id
        conn.execute(
            """
            INSERT INTO DocumentPage (
                id, material_id, course_id, page_number, slide_number, section_title,
                text, char_start, char_end, metadata_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                page_id,
                material_id,
                course_id,
                page.get("page_number"),
                page.get("slide_number"),
                page.get("section_title") or "",
                page.get("text") or "",
                page.get("char_start"),
                page.get("char_end"),
                _json_dumps(page.get("metadata") or {}),
            ),
        )

    chunks = ingest.chunk_document(parsed)
    for chunk in chunks:
        chunk_id = db.generate_id()
        chunk["id"] = chunk_id
        chunk["course_id"] = course_id
        chunk["material_id"] = material_id
        conn.execute(
            """
            INSERT INTO Chunk (
                id, material_id, course_id, document_page_id, ordinal, page_number,
                slide_number, section_title, char_start, char_end, content_hash,
                text, token_count, status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                chunk_id,
                material_id,
                course_id,
                chunk.get("document_page_id"),
                chunk.get("ordinal"),
                chunk.get("page_number"),
                chunk.get("slide_number"),
                chunk.get("section_title") or "",
                chunk.get("char_start"),
                chunk.get("char_end"),
                chunk.get("content_hash"),
                chunk.get("text") or "",
                chunk.get("token_count"),
                "ready",
            ),
        )
        retrieval.insert_chunk_fts(chunk, filename=filename, conn=conn)
        retrieval.insert_chunk_embedding(chunk, conn=conn, force_local=True)
    return chunks


def _generate_study_plan(course_id: str, data: dict) -> dict:
    course = db.query_one("SELECT remaining_time, target_score, student_level FROM Course WHERE id=?", (course_id,))
    remaining_time = data.get("remaining_time") or data.get("time_left") or (course or {}).get("remaining_time") or "1天"
    target_score = data.get("target_score") or (course or {}).get("target_score") or "80+"
    student_level = data.get("student_level") or data.get("current_level") or (course or {}).get("student_level") or "完全没学"
    db.execute(
        "UPDATE Course SET remaining_time = ?, target_score = ?, student_level = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
        (remaining_time, target_score, student_level, course_id),
    )
    return {"plan": SYSTEM.plan_agent.generate(course_id, remaining_time, target_score, student_level)}


def _run_course_action(course_id: str, action: str, payload: dict, progress) -> object:
    if action == "generate-profile":
        progress(20, "分析课程资料")
        return SYSTEM.profile_agent.generate(course_id)
    if action == "generate-knowledge-map":
        progress(15, "更新课程画像")
        SYSTEM.profile_agent.generate(course_id)
        progress(55, "抽取知识地图")
        topics = SYSTEM.map_agent.generate(course_id)
        progress(85, "同步概念图谱")
        return topics
    if action == "generate-concept-graph":
        progress(45, "重建概念关系")
        return concept_graph.sync_concept_graph(course_id)
    if action == "generate-study-plan":
        progress(35, "压缩复习时间线")
        return _generate_study_plan(course_id, payload)
    if action == "generate-study-artifact":
        progress(35, "生成学习产物")
        return SYSTEM.artifact_agent.generate(course_id, payload.get("artifact_type") or "study_guide")
    if action == "generate-questions":
        progress(35, "生成题型训练")
        return SYSTEM.practice_agent.generate(course_id)
    if action == "generate-exam-pack":
        progress(35, "提炼考前资料包")
        return SYSTEM.pack_agent.generate(course_id)
    if action == "discover-resources":
        progress(20, "搜索公开资源")
        resources = SYSTEM.resource_agent.discover(course_id)
        progress(90, "生成研究摘要")
        return {"resources": resources, "brief": SYSTEM.resource_agent.brief(course_id)}
    if action == "generate-exam-strategy":
        progress(45, "生成考试策略")
        return SYSTEM.strategy_agent.generate(course_id)
    if action == "generate-open-book-index":
        progress(45, "生成开卷索引")
        return SYSTEM.open_book_agent.generate(course_id)
    raise ValueError(f"Unsupported course action: {action}")


def _start_course_job(course_id: str, action: str, payload: dict) -> dict:
    labels = {
        "generate-profile": "课程画像",
        "generate-knowledge-map": "知识地图",
        "generate-concept-graph": "概念图谱",
        "generate-study-plan": "突击计划",
        "generate-study-artifact": "学习产物",
        "generate-questions": "题库生成",
        "generate-exam-pack": "考前包",
        "discover-resources": "在线研究",
        "generate-exam-strategy": "考试策略",
        "generate-open-book-index": "开卷索引",
    }
    label = labels.get(action, action)
    return JOBS.start(
        course_id=course_id,
        kind=action,
        label=label,
        payload=payload,
    )


def _build_course_export_markdown(course_id: str) -> str:
    course = db.query_one("SELECT * FROM Course WHERE id = ?", (course_id,)) or {}
    materials = db.query_all("SELECT filename, material_type, weight_level FROM Material WHERE course_id = ? ORDER BY created_at", (course_id,))
    topics = [parse_topic_row(row) for row in db.query_all("SELECT * FROM Topic WHERE course_id = ? ORDER BY importance, created_at", (course_id,))]
    resources = db.query_all("SELECT title, platform, url, watch_priority, risk_level, score FROM Resource WHERE course_id = ? ORDER BY score DESC LIMIT 12", (course_id,))
    pack = db.query_one("SELECT title, content_markdown FROM ExamPack WHERE course_id = ? ORDER BY created_at DESC LIMIT 1", (course_id,))

    lines = [
        f"# {course.get('name') or 'KeyBoy 课程'}复习导出",
        "",
        "## 课程信息",
        f"- 学校：{course.get('university') or '未填写'}",
        f"- 考试类型：{course.get('exam_type') or '未明确'}",
        f"- 考试日期：{course.get('exam_date') or '未设置'}",
        f"- 剩余时间：{course.get('remaining_time') or '未设置'}",
        f"- 目标分数：{course.get('target_score') or '未设置'}",
        "",
        "## 已入库资料",
    ]
    if materials:
        lines.extend(f"- [{m.get('weight_level') or 'C'}] {m.get('filename')}：{m.get('material_type') or '资料'}" for m in materials)
    else:
        lines.append("- 暂无资料。")
    lines.extend(["", "## 核心考点"])
    if topics:
        for topic in topics[:18]:
            refs = topic.get("source_refs") or []
            source = refs[0] if refs else {}
            lines.extend(
                [
                    f"### [{topic.get('importance') or 'B'}] {topic.get('name')}",
                    topic.get("summary") or "",
                    f"- 答题骨架：{topic.get('exam_answer_short') or '定义 -> 作用 -> 课程资料例子'}",
                    f"- 来源：{source.get('weight', 'C')}级 {source.get('material', '资料')} p.{source.get('page', 1)}",
                    "",
                ]
            )
    else:
        lines.append("- 尚未生成知识地图。")
    lines.extend(["", "## 在线研究资源"])
    if resources:
        lines.extend(
            f"- {r.get('watch_priority') or '备查'} · {r.get('platform') or '网页'} · 风险{r.get('risk_level') or 'E'}：[{r.get('title')}]({r.get('url')})"
            for r in resources
        )
    else:
        lines.append("- 尚未执行在线研究。")
    if pack and pack.get("content_markdown"):
        lines.extend(["", "## 最新考前包", pack["content_markdown"]])
    return "\n".join(lines).strip() + "\n"


def _create_demo_course() -> dict:
    course_id = db.generate_id()
    exam_date = (datetime.date.today() + datetime.timedelta(days=3)).isoformat()
    db.execute(
        """
        INSERT INTO Course (id, name, university, school, major, teacher, exam_type, exam_date, target_score, remaining_time, student_level)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (course_id, "软件工程期末冲刺样例", "KeyBoy Demo University", "计算机学院", "软件工程", "示例老师", "开卷考试", exam_date, "90+", "3天", "听过课"),
    )
    materials = [
        (
            "考试通知-软件工程期末.txt",
            "考试范围：需求分析、UML 用例图、类图、时序图、软件测试、黑盒测试、白盒测试、测试用例。题型包括名词解释、简答题、综合题。开卷考试，重点考流程题和应用分析。",
        ),
        (
            "第3讲-需求分析与UML.txt",
            "需求分析需要识别参与者、业务场景、功能需求和非功能需求。UML 用例图用于表达用户目标，类图用于表达系统静态结构，时序图用于表达对象交互流程。",
        ),
        (
            "往年题-软件测试综合题.txt",
            "往年题：解释黑盒测试和白盒测试的区别。给定登录功能，请用等价类划分和边界值分析设计测试用例。综合题要求写出测试策略、测试数据和预期结果。",
        ),
    ]
    for filename, text in materials:
        material_id = db.generate_id()
        material_type, weight_level = classify_material(filename, text)
        db.execute(
            """
            INSERT INTO Material (id, course_id, filename, file_type, material_type, weight_level, path, parsed_text, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (material_id, course_id, filename, ".txt", material_type, weight_level, "demo://seed", text, "parsed"),
        )
        for idx, chunk in enumerate(ingest.chunk_text(text)):
            chunk_id = db.generate_id()
            db.execute(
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
                    filename,
                    0,
                    len(chunk),
                    ingest.content_hash(chunk),
                    chunk,
                    ingest.estimate_tokens(chunk),
                    "ready",
                ),
            )
            retrieval.insert_chunk_fts(
                {
                    "id": chunk_id,
                    "course_id": course_id,
                    "material_id": material_id,
                    "content_hash": ingest.content_hash(chunk),
                    "section_title": filename,
                    "text": chunk,
                },
                filename=filename,
            )
            retrieval.insert_chunk_embedding(
                {
                    "id": chunk_id,
                    "course_id": course_id,
                    "material_id": material_id,
                    "content_hash": ingest.content_hash(chunk),
                    "section_title": filename,
                    "text": chunk,
                },
                force_local=True,
            )

    demo_source = [
        {
            "material": "考试通知-软件工程期末.txt",
            "material_type": "考试通知/范围",
            "weight": "S",
            "page": 1,
            "snippet": "考试范围：需求分析、UML 用例图、类图、时序图、软件测试、黑盒测试、白盒测试、测试用例。",
        }
    ]
    topics = insert_topics(
        course_id,
        [
            {
                "name": "需求分析",
                "category": "需求工程",
                "importance": "S",
                "summary": "考试通知明确要求，是综合题和流程题的起点。",
                "exam_answer_short": "需求分析：识别参与者、业务场景、功能需求和非功能需求，并形成可验证的软件需求。",
                "exam_answer_full": "需求分析要先明确系统边界和参与者，再梳理业务场景、功能需求、非功能需求和约束，最后用 UML 或需求规格说明沉淀为可验证材料。",
                "source_refs": demo_source,
                "possible_question_types": ["简答题", "综合题"],
                "common_mistakes": ["只写功能点，不写参与者和业务场景", "忽略非功能需求"],
            },
            {
                "name": "UML 用例图",
                "category": "UML 建模",
                "importance": "A",
                "summary": "老师资料强调，用于表达用户目标和系统功能边界。",
                "exam_answer_short": "用例图：参与者 + 用例 + 系统边界 + include/extend 关系。",
                "exam_answer_full": "UML 用例图用于从用户目标角度描述系统功能，核心元素包括参与者、用例、系统边界以及 include/extend 等关系。",
                "source_refs": demo_source,
                "possible_question_types": ["简答题", "综合题"],
                "common_mistakes": ["把内部模块画成参与者", "漏画系统边界"],
            },
            {
                "name": "黑盒测试",
                "category": "软件测试",
                "importance": "B",
                "summary": "往年题高频，常结合等价类划分和边界值分析出测试用例设计题。",
                "exam_answer_short": "黑盒测试：不看内部代码，按输入输出规格设计测试，用等价类和边界值覆盖典型场景。",
                "exam_answer_full": "黑盒测试关注外部功能行为，不依赖代码结构。考试中常要求给定功能规格，用等价类划分、边界值分析等方法设计测试数据和预期结果。",
                "source_refs": demo_source,
                "possible_question_types": ["简答题", "综合题"],
                "common_mistakes": ["只列输入不写预期输出", "没有覆盖异常边界"],
            },
            {
                "name": "白盒测试",
                "category": "软件测试",
                "importance": "B",
                "summary": "与黑盒测试对比常考，重点在内部逻辑、路径和覆盖标准。",
                "exam_answer_short": "白盒测试：基于程序内部结构设计测试，关注语句、判定、条件和路径覆盖。",
                "exam_answer_full": "白盒测试依据代码内部逻辑设计测试用例，常用覆盖标准包括语句覆盖、判定覆盖、条件覆盖和路径覆盖。",
                "source_refs": demo_source,
                "possible_question_types": ["名词解释", "简答题"],
                "common_mistakes": ["把白盒测试写成只调试代码", "混淆判定覆盖和条件覆盖"],
            },
        ],
    )
    local_questions = SYSTEM.practice_agent._local_questions(course_id, topics)
    SYSTEM.practice_agent._insert_questions(course_id, local_questions)
    demo_resources = [
        ("Bilibili", "软件工程期末复习 UML 需求分析", "https://search.bilibili.com/all?keyword=软件工程%20UML%20需求分析%20复习", "选看", "D", ["需求分析", "UML 用例图"]),
        ("GitHub", "software-engineering-notes", "https://github.com/search?q=software+engineering+notes&type=repositories", "备查", "E", ["软件测试"]),
        ("MOOC/公开课", "软件工程公开课检索", "https://www.icourse163.org/search.htm?search=软件工程", "备查", "E", ["需求分析"]),
    ]
    for platform, title, url, priority, risk, matched in demo_resources:
        db.execute(
            """
            INSERT INTO Resource (id, course_id, title, platform, url, use_case, reason, score, risk_level, summary, matched_topics_json, watch_priority, source_type, query, recommendation, raw_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                db.generate_id(),
                course_id,
                title,
                platform,
                url,
                "样例资源，用于演示在线研究如何补基础。",
                "命中样例课程考点，作为网络补充资料。",
                36 if priority == "选看" else 24,
                risk,
                "演示级外部资源，不替代老师资料。",
                _json_dumps(matched),
                priority,
                "web",
                "demo",
                "先看命中考点部分，再回到老师资料。",
                _json_dumps({"demo": True}),
            ),
        )
    SYSTEM.pack_agent.generate(course_id)
    return {"id": course_id, "name": "软件工程期末冲刺样例"}

class KeyBoyV2Handler(BaseHTTPRequestHandler):
    server_version = "KeyBoyV2/1.0"

    def log_message(self, format: str, *args) -> None:
        pass

    def _json(self, payload, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def handle_one_request(self) -> None:
        try:
            super().handle_one_request()
        except Exception as exc:
            traceback.print_exc()
            try:
                self._json(
                    {
                        "error": str(exc) or exc.__class__.__name__,
                        "error_type": exc.__class__.__name__,
                    },
                    status=500,
                )
            except Exception:
                pass

    def _text(self, content: str, *, filename: str | None = None, content_type: str = "text/plain; charset=utf-8") -> None:
        body = content.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        if filename:
            encoded = quote(filename.encode("utf-8"))
            self.send_header("Content-Disposition", f"attachment; filename=\"keyboy-export.md\"; filename*=UTF-8''{encoded}")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS, PUT, DELETE")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if path.startswith("/api/jobs/"):
            job_id = path.split("/")[3]
            job = JOBS.get(job_id)
            self._json(job or {"error": "Job not found"}, status=200 if job else 404)
            return
        
        if path == "/api/courses":
            courses = db.query_all("SELECT * FROM Course ORDER BY created_at DESC")
            for c in courses:
                if c.get("profile_json"):
                    try:
                        c["profile"] = json.loads(c["profile_json"])
                    except:
                        c["profile"] = {}
            self._json(courses)
            return
            
        if path.startswith("/api/courses/") and path.endswith("/materials"):
            course_id = path.split("/")[3]
            materials = db.query_all(
                "SELECT id, filename, file_type, material_type, weight_level, status, created_at FROM Material WHERE course_id = ? ORDER BY created_at DESC",
                (course_id,),
            )
            self._json(materials)
            return

        if path.startswith("/api/courses/") and (path.endswith("/topics") or path.endswith("/knowledge-map")):
            course_id = path.split("/")[3]
            topics = db.query_all("SELECT * FROM Topic WHERE course_id = ?", (course_id,))
            self._json([parse_topic_row(topic) for topic in topics])
            return

        if path.startswith("/api/courses/") and path.endswith("/concept-graph"):
            course_id = path.split("/")[3]
            self._json(concept_graph.get_concept_graph(course_id))
            return

        if path.startswith("/api/courses/") and path.endswith("/questions"):
            course_id = path.split("/")[3]
            questions = db.query_all("SELECT * FROM Question WHERE course_id = ? AND is_active = 1 ORDER BY created_at", (course_id,))
            for question in questions:
                question["q_type"] = question.get("type")
                question["scoring_points"] = safe_json_load(question.get("scoring_points_json"), [])
                question["common_mistakes"] = safe_json_load(question.get("common_mistakes_json"), [])
                question["source_refs"] = safe_json_load(question.get("source_refs_json"), [])
                question["topic_ids"] = safe_json_load(question.get("topic_ids_json"), [])
            self._json(questions)
            return

        if path.startswith("/api/courses/") and path.endswith("/exam-pack"):
            course_id = path.split("/")[3]
            pack = db.query_one("SELECT * FROM ExamPack WHERE course_id = ? ORDER BY created_at DESC LIMIT 1", (course_id,))
            if pack:
                pack["markdown"] = pack.get("content_markdown") or ""
                pack["pack_markdown"] = pack["markdown"]
            self._json(pack or {})
            return

        if path.startswith("/api/courses/") and path.endswith("/mistakes"):
            course_id = path.split("/")[3]
            mistakes = db.query_all("SELECT * FROM Mistake WHERE course_id = ? ORDER BY created_at DESC", (course_id,))
            self._json(mistakes)
            return

        if path.startswith("/api/courses/") and path.endswith("/resources"):
            course_id = path.split("/")[3]
            resources = db.query_all("SELECT * FROM Resource WHERE course_id = ? ORDER BY score DESC, created_at DESC", (course_id,))
            for resource in resources:
                resource["matched_topics"] = safe_json_load(resource.get("matched_topics_json"), [])
                resource["raw"] = safe_json_load(resource.get("raw_json"), {})
            self._json(resources)
            return

        if path.startswith("/api/courses/") and path.endswith("/research-brief"):
            course_id = path.split("/")[3]
            self._json(SYSTEM.resource_agent.brief(course_id))
            return

        if path.startswith("/api/courses/") and path.endswith("/export-markdown"):
            course_id = path.split("/")[3]
            course = db.query_one("SELECT name FROM Course WHERE id = ?", (course_id,)) or {}
            safe_name = "".join(ch for ch in (course.get("name") or "keyboy-course") if ch.isalnum() or ch in "-_") or "keyboy-course"
            self._text(
                _build_course_export_markdown(course_id),
                filename=f"{safe_name}.md",
                content_type="text/markdown; charset=utf-8",
            )
            return

        if path.startswith("/api/courses/") and path.endswith("/share-summary"):
            course_id = path.split("/")[3]
            course = db.query_one("SELECT name, remaining_time, target_score FROM Course WHERE id = ?", (course_id,)) or {}
            topics = [parse_topic_row(row) for row in db.query_all("SELECT * FROM Topic WHERE course_id = ? ORDER BY importance, created_at LIMIT 5", (course_id,))]
            text = "\n".join(
                [
                    f"KeyBoy 复习进度：{course.get('name') or '课程'}",
                    f"剩余时间：{course.get('remaining_time') or '未设置'}；目标：{course.get('target_score') or '未设置'}",
                    "当前最高优先级考点：" + ("、".join(topic.get("name", "") for topic in topics if topic.get("name")) or "待生成"),
                    "网络资料和考前包已按老师资料优先原则整理。",
                ]
            )
            self._json({"share_text": text})
            return

        if path.startswith("/api/courses/") and path.endswith("/study-artifacts"):
            course_id = path.split("/")[3]
            self._json(SYSTEM.artifact_agent.list_artifacts(course_id))
            return

        if path.startswith("/api/courses/") and path.endswith("/exam-strategy"):
            course_id = path.split("/")[3]
            self._json(SYSTEM.strategy_agent.generate(course_id))
            return

        if path.startswith("/api/courses/") and path.endswith("/open-book-index"):
            course_id = path.split("/")[3]
            self._json(SYSTEM.open_book_agent.generate(course_id))
            return

        if path == "/api/settings":
            self._json(SYSTEM.llm.safe_settings())
            return

        if path.startswith("/api/courses/") and path.endswith("/dashboard"):
            course_id = path.split("/")[3]
            data = SYSTEM.dashboard_agent.get_dashboard(course_id)
            self._json(data)
            return

        if path.startswith("/api/courses/") and path.endswith("/learning-loop"):
            course_id = path.split("/")[3]
            data = SYSTEM.adaptive_agent.get_loop(course_id)
            self._json(data, status=404 if data.get("error") else 200)
            return

        if path.startswith("/api/courses/") and path.endswith("/streak"):
            course_id = path.split("/")[3]
            data = SYSTEM.dashboard_agent.get_streak(course_id)
            self._json(data)
            return

        # Serve static files
        target = (WEB_ROOT / path.lstrip("/")).resolve()
        if not str(target).startswith(str(WEB_ROOT)):
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        if target.is_dir():
            target = target / "index.html"
        if not target.exists():
            # SPA fallback
            target = WEB_ROOT / "index.html"
            if not target.exists():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
        
        content_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        body = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        parts = parsed.path.strip("/").split("/")
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "courses":
            course_id = parts[2]
            course = db.query_one("SELECT id, name FROM Course WHERE id = ?", (course_id,))
            if not course:
                self._json({"error": "Course not found"}, status=404)
                return
            active_jobs = JOBS.active_for_course(course_id)
            if active_jobs:
                self._json(
                    {
                        "error": "课程仍有后台任务执行中，请等待任务完成后再删除。",
                        "active_jobs": active_jobs,
                    },
                    status=409,
                )
                return

            result = db.delete_course(course_id)
            removed_files = 0
            file_errors = []
            upload_root = UPLOAD_DIR.resolve()
            for raw_path in result.get("material_paths", []):
                try:
                    target = Path(raw_path).expanduser().resolve()
                    if target.exists() and target.is_file() and upload_root in target.parents:
                        target.unlink()
                        removed_files += 1
                except OSError as exc:
                    file_errors.append(f"{raw_path}: {exc}")
            self._json(
                {
                    "status": "deleted",
                    "course_id": course_id,
                    "course_name": course.get("name") or "",
                    "removed_files": removed_files,
                    "file_errors": file_errors,
                    "deleted": result.get("deleted", {}),
                }
            )
            return
        self.send_error(404)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path

        if path == "/api/demo-course":
            self._json(_create_demo_course())
            return

        if path.startswith("/api/courses/") and path.endswith("/jobs"):
            course_id = path.split("/")[3]
            data = _read_json(self)
            action = data.get("action") or data.get("type") or ""
            payload = data.get("payload") or data
            try:
                job = _start_course_job(course_id, action, payload)
                self._json(job)
            except Exception as exc:
                self._json({"error": str(exc)}, status=400)
            return

        if path == "/api/settings/test":
            result = SYSTEM.llm.chat(
                [
                    {"role": "system", "content": "You are a connection test endpoint."},
                    {"role": "user", "content": "只回复 KeyBoy OK"},
                ],
                temperature=0,
                max_tokens=32,
            )
            self._json(
                {
                    "ok": result.used_remote_model,
                    "model": result.model,
                    "provider": result.provider,
                    "message": result.text,
                },
                status=200 if result.used_remote_model else 400,
            )
            return

        if path == "/api/settings":
            length = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(length) or b"{}")
            settings = SYSTEM.llm.configure(data, persist=False)
            self._json({"status": "ok", "settings": settings})
            return

        if path == "/api/courses":
            length = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(length))
            c_id = db.generate_id()
            db.execute("""
                INSERT INTO Course (id, name, university, school, major, teacher, exam_type, exam_date, target_score, remaining_time, student_level)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                c_id,
                data.get("name"),
                data.get("university"),
                data.get("school"),
                data.get("major"),
                data.get("teacher"),
                data.get("exam_type") or "未明确",
                data.get("exam_date"),
                data.get("target_score") or "80+",
                data.get("remaining_time") or "1天",
                data.get("student_level") or "完全没学",
            ))
            self._json({"id": c_id})
            return

        if path.startswith("/api/courses/") and path.endswith("/ask"):
            course_id = path.split("/")[3]
            length = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(length) or b"{}")
            self._json(SYSTEM.qa_agent.ask(course_id, data.get("question", "")))
            return

        if path.startswith("/api/courses/") and path.endswith("/search"):
            course_id = path.split("/")[3]
            data = _read_json(self)
            self._json(
                retrieval.search_course(
                    course_id,
                    data.get("query") or "",
                    limit=int(data.get("top_k") or 8),
                    mode=data.get("mode") or "hybrid",
                    filters=data.get("filters") if isinstance(data.get("filters"), dict) else None,
                )
            )
            return

        if path.startswith("/api/courses/") and path.endswith("/materials/upload"):
            course_id = path.split("/")[3]
            content_type = self.headers.get("Content-Type", "")
            if "multipart/form-data" in content_type:
                env = {"REQUEST_METHOD": "POST", "CONTENT_TYPE": self.headers["Content-Type"], "CONTENT_LENGTH": self.headers["Content-Length"]}
                form = cgi.FieldStorage(fp=self.rfile, headers=self.headers, environ=env)
                if "file" in form:
                    fileitem = form["file"]
                    filename = os.path.basename(fileitem.filename)
                    ext = os.path.splitext(filename)[1]
                    file_path = UPLOAD_DIR / f"{db.generate_id()}{ext}"
                    with open(file_path, "wb") as f:
                        f.write(fileitem.file.read())
                    
                    parsed = ingest.parse_document(str(file_path))
                    text = parsed.get("text") or ""
                    m_id = db.generate_id()
                    material_type, weight_level = classify_material(filename, text)
                    with db.transaction() as conn:
                        conn.execute("""
                            INSERT INTO Material (id, course_id, filename, file_type, material_type, weight_level, path, parsed_text, status)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """, (m_id, course_id, filename, ext, material_type, weight_level, str(file_path), text, "parsed"))

                        chunks = _store_parsed_document(course_id, m_id, filename, parsed, conn)

                    self._json(
                        {
                            "id": m_id,
                            "chunks": len(chunks),
                            "pages": len(parsed.get("pages") or []),
                            "material_type": material_type,
                            "weight_level": weight_level,
                            "ingest_mode": "structured_v2_1_1",
                        }
                    )
                    return
            self.send_error(400)
            return

        if path.startswith("/api/courses/") and path.endswith("/generate-profile"):
            course_id = path.split("/")[3]
            profile = SYSTEM.profile_agent.generate(course_id)
            self._json(profile)
            return
            
        if path.startswith("/api/courses/") and path.endswith("/generate-knowledge-map"):
            course_id = path.split("/")[3]
            topics = SYSTEM.map_agent.generate(course_id)
            self._json(topics)
            return

        if path.startswith("/api/courses/") and path.endswith("/generate-study-plan"):
            course_id = path.split("/")[3]
            length = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(length)) if length > 0 else {}
            self._json(_generate_study_plan(course_id, data))
            return

        if path.startswith("/api/courses/") and path.endswith("/generate-study-artifact"):
            course_id = path.split("/")[3]
            length = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(length) or b"{}")
            artifact = SYSTEM.artifact_agent.generate(course_id, data.get("artifact_type") or "study_guide")
            self._json(artifact)
            return

        if path.startswith("/api/courses/") and path.endswith("/generate-questions"):
            course_id = path.split("/")[3]
            qs = SYSTEM.practice_agent.generate(course_id)
            self._json(qs)
            return

        if path.startswith("/api/questions/") and path.endswith("/submit-answer"):
            q_id = path.split("/")[3]
            length = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(length))
            q = db.query_one("SELECT course_id FROM Question WHERE id=?", (q_id,))
            if q:
                res = SYSTEM.teach_agent.evaluate(q["course_id"], q_id, data.get("answer", ""))
                self._json(res)
                return
            self.send_error(404)
            return

        if path.startswith("/api/review-items/") and path.endswith("/submit"):
            item_id = path.split("/")[3]
            length = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(length) or b"{}")
            result = SYSTEM.adaptive_agent.submit_review(
                item_id,
                data.get("score", 0),
                data.get("user_answer", ""),
            )
            self._json(result, status=404 if result.get("error") else 200)
            return

        if path.startswith("/api/courses/") and path.endswith("/generate-exam-pack"):
            course_id = path.split("/")[3]
            pack = SYSTEM.pack_agent.generate(course_id)
            self._json(pack)
            return

        if path.startswith("/api/courses/") and path.endswith("/discover-resources"):
            course_id = path.split("/")[3]
            resources = SYSTEM.resource_agent.discover(course_id)
            self._json(resources)
            return

        parts = path.strip("/").split("/")
        if len(parts) == 6 and parts[0] == "api" and parts[1] == "courses" and parts[3] == "resources" and parts[5] == "import":
            course_id = parts[2]
            resource_id = parts[4]
            result = SYSTEM.artifact_agent.import_resource(course_id, resource_id)
            self._json(result, status=404 if result.get("error") else 200)
            return

        if path.startswith("/api/courses/") and path.endswith("/generate-exam-strategy"):
            course_id = path.split("/")[3]
            self._json(SYSTEM.strategy_agent.generate(course_id))
            return

        if path.startswith("/api/courses/") and path.endswith("/generate-open-book-index"):
            course_id = path.split("/")[3]
            self._json(SYSTEM.open_book_agent.generate(course_id))
            return

        if path.startswith("/api/courses/") and path.endswith("/clone-style"):
            course_id = path.split("/")[3]
            style = SYSTEM.style_agent.clone_style(course_id)
            self._json(style)
            return

        self.send_error(404)

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=8788, type=int)
    args = parser.parse_args()
    
    db.init_db()
    JOBS.configure(_run_course_action)
    recovered = JOBS.recover_pending()
    
    server = ThreadingHTTPServer((args.host, args.port), KeyBoyV2Handler)
    print(f"KeyBoy V2 running at http://{args.host}:{args.port}")
    if recovered:
        print(f"Recovered {recovered} persisted background job(s)")
    server.serve_forever()

if __name__ == "__main__":
    main()
