from __future__ import annotations

import json
from typing import Any
from .llm import LLMProvider
from . import database as db

class CourseProfileAgent:
    def __init__(self, llm: LLMProvider):
        self.llm = llm

    def generate(self, course_id: str) -> dict[str, Any]:
        # Gather material context
        materials = db.query_all("SELECT filename, parsed_text FROM Material WHERE course_id = ?", (course_id,))
        if not materials:
            return {"error": "No materials found for this course."}
        
        context_text = ""
        for m in materials:
            text_preview = m["parsed_text"][:2000] if m["parsed_text"] else ""
            context_text += f"Document: {m['filename']}\n{text_preview}\n\n"

        prompt = f"""你是一个高校课程复习规划专家。请根据用户上传的课程资料片段，生成课程画像。
你必须优先依据老师资料、考试通知、作业和往年题。

资料片段：
{context_text}

请输出 strict JSON，包含以下字段：
{{
  "course_name": "课程推测名称",
  "exam_type": "推测考试类型（开卷/闭卷等）",
  "question_types": ["填空", "简答"],
  "core_topics": ["考点1", "考点2"],
  "teacher_preference": ["偏好1", "偏好2"],
  "risk_notes": ["复习风险提示1"]
}}
"""
        messages = [{"role": "user", "content": prompt}]
        fallback = {
            "course_name": "未知课程",
            "exam_type": "未知",
            "question_types": ["简答", "综合"],
            "core_topics": ["基础概念"],
            "teacher_preference": ["理论"],
            "risk_notes": ["资料可能不足，预测可信度低"]
        }
        parsed, result = self.llm.chat_json(messages, fallback=fallback)
        
        db.execute("UPDATE Course SET profile_json = ? WHERE id = ?", (json.dumps(parsed, ensure_ascii=False), course_id))
        return parsed

class KnowledgeMapAgent:
    def __init__(self, llm: LLMProvider):
        self.llm = llm

    def generate(self, course_id: str) -> list[dict[str, Any]]:
        chunks = db.query_all("SELECT text FROM Chunk WHERE course_id = ? LIMIT 10", (course_id,))
        context_text = "\n\n".join(c["text"] for c in chunks)
        
        prompt = f"""你是课程知识结构分析专家。请从资料片段中抽取适合考试复习的知识点。
资料：
{context_text}

输出 strict JSON 数组，每个对象包含：
{{
  "name": "知识点名称",
  "category": "所属模块",
  "importance": "A", // S/A/B/C/D
  "summary": "简短解释",
  "exam_answer_short": "考试标准答案（压缩版）"
}}
"""
        messages = [{"role": "user", "content": prompt}]
        fallback = [{"name": "基础概念", "category": "导论", "importance": "B", "summary": "缺乏资料", "exam_answer_short": "请补充资料"}]
        parsed, result = self.llm.chat_json(messages, fallback=fallback)
        
        if isinstance(parsed, dict) and "topics" in parsed:
            parsed = parsed["topics"]
        if not isinstance(parsed, list):
            parsed = fallback

        for t in parsed:
            topic_id = db.generate_id()
            db.execute("""
                INSERT INTO Topic (id, course_id, name, category, importance, summary, exam_answer_short)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (topic_id, course_id, t.get("name"), t.get("category"), t.get("importance"), t.get("summary"), t.get("exam_answer_short")))

        return parsed

class CrammingPlanAgent:
    def __init__(self, llm: LLMProvider):
        self.llm = llm

    def generate(self, course_id: str, remaining_time: str, target_score: str, student_level: str) -> str:
        course = db.query_one("SELECT profile_json FROM Course WHERE id = ?", (course_id,))
        profile = course["profile_json"] if course and course["profile_json"] else "{}"
        
        prompt = f"""你是考试冲刺复习规划专家。
课程画像：{profile}
学生情况：剩余时间={remaining_time}, 目标分数={target_score}, 当前基础={student_level}

生成 Markdown 格式的具体复习计划。包含：
1. 总体策略
2. 时间分配（上午/下午/晚上等）
3. 必看内容
4. 建议放弃的内容
5. 最后冲刺清单
"""
        messages = [{"role": "user", "content": prompt}]
        result = self.llm.chat(messages)
        return result.text

class PracticeAgent:
    def __init__(self, llm: LLMProvider):
        self.llm = llm

    def generate(self, course_id: str) -> list[dict[str, Any]]:
        topics = db.query_all("SELECT name, summary FROM Topic WHERE course_id = ? AND importance IN ('S', 'A', 'B') LIMIT 5", (course_id,))
        topic_context = json.dumps(topics, ensure_ascii=False)
        
        prompt = f"""根据以下核心知识点，生成3道考试题。
知识点：{topic_context}

输出 strict JSON 数组，每个对象包含：
{{
  "type": "简答题",
  "difficulty": "medium",
  "question_text": "题目内容",
  "answer_full": "完整答案（必须显示资料出处，如：根据老师PPT...）",
  "answer_short": "背诵版答案",
  "scoring_points": ["得分点1", "得分点2"]
}}
"""
        messages = [{"role": "user", "content": prompt}]
        fallback = []
        parsed, result = self.llm.chat_json(messages, fallback=fallback)
        
        if isinstance(parsed, dict) and "questions" in parsed:
            parsed = parsed["questions"]
        if not isinstance(parsed, list):
            parsed = fallback

        for q in parsed:
            q_id = db.generate_id()
            db.execute("""
                INSERT INTO Question (id, course_id, type, difficulty, question_text, answer_full, answer_short, scoring_points_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (q_id, course_id, q.get("type"), q.get("difficulty"), q.get("question_text"), q.get("answer_full"), q.get("answer_short"), json.dumps(q.get("scoring_points", []), ensure_ascii=False)))
            q["id"] = q_id
        return parsed

class TeachBackAgent:
    def __init__(self, llm: LLMProvider):
        self.llm = llm

    def evaluate(self, course_id: str, question_id: str, user_answer: str) -> dict[str, Any]:
        q = db.query_one("SELECT question_text, answer_full, scoring_points_json FROM Question WHERE id = ?", (question_id,))
        if not q:
            return {"error": "Question not found"}
            
        prompt = f"""你是大学课程阅卷老师。
题目：{q['question_text']}
标准答案：{q['answer_full']}
评分点：{q['scoring_points_json']}
学生答案：{user_answer}

请输出 strict JSON：
{{
  "score": 8.5,
  "feedback": "整体不错，但缺乏一些细节。注意补充证据出处。",
  "missing_points": ["未提及xx"]
}}
"""
        messages = [{"role": "user", "content": prompt}]
        fallback = {"score": 5.0, "feedback": "无法自动评分", "missing_points": []}
        parsed, result = self.llm.chat_json(messages, fallback=fallback)
        
        ans_id = db.generate_id()
        score = parsed.get("score", 0)
        missing = parsed.get("missing_points", [])
        
        db.execute("""
            INSERT INTO UserAnswer (id, question_id, course_id, user_answer, score, feedback, missing_points_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (ans_id, question_id, course_id, user_answer, score, parsed.get("feedback", ""), json.dumps(missing, ensure_ascii=False)))
        
        # Track mistake if score is low
        if score < 7.0:
            db.execute("""
                INSERT INTO Mistake (id, course_id, question_id, mistake_type, user_answer, correct_answer, score)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (db.generate_id(), course_id, question_id, "分数过低", user_answer, q['answer_full'], score))
            
        # Update progress
        import datetime
        today = datetime.date.today().isoformat()
        is_correct = 1 if score >= 7.0 else 0
        db.execute("""
            INSERT INTO StudyProgress (id, course_id, study_date, questions_answered, correct_answers)
            VALUES (?, ?, ?, 1, ?)
            ON CONFLICT(course_id, study_date) DO UPDATE SET
            questions_answered = questions_answered + 1,
            correct_answers = correct_answers + ?
        """, (db.generate_id(), course_id, today, is_correct, is_correct))
        
        return parsed

class ExamPackAgent:
    def __init__(self, llm: LLMProvider):
        self.llm = llm

    def generate(self, course_id: str) -> dict[str, Any]:
        course = db.query_one("SELECT * FROM Course WHERE id = ?", (course_id,))
        topics = db.query_all("SELECT name, importance, summary, exam_answer_short FROM Topic WHERE course_id = ? ORDER BY importance", (course_id,))
        questions = db.query_all("SELECT question_text, answer_short FROM Question WHERE course_id = ?", (course_id,))
        
        md = f"# 考前冲刺包：{course['name'] if course else '未知课程'}\n\n"
        md += "## 核心知识点 (A级/B级)\n\n"
        for t in topics:
            md += f"### [{t['importance']}] {t['name']}\n"
            md += f"- **核心摘要**：{t['summary']}\n"
            md += f"- **考试用语**：{t['exam_answer_short']}\n\n"
            
        md += "## 高频考题预测\n\n"
        for i, q in enumerate(questions):
            md += f"**Q{i+1}: {q['question_text']}**\n"
            md += f"> 简明答案：{q['answer_short']}\n\n"
            
        pack_id = db.generate_id()
        db.execute("""
            INSERT INTO ExamPack (id, course_id, title, content_markdown)
            VALUES (?, ?, ?, ?)
        """, (pack_id, course_id, f"{course['name'] if course else 'Course'} Exam Pack", md))
        
        return {"id": pack_id, "markdown": md}

class ResourceDiscoveryAgent:
    def discover(self, course_id: str) -> list[dict[str, Any]]:
        course = db.query_one("SELECT name FROM Course WHERE id = ?", (course_id,))
        if not course: return []
        
        cname = course['name']
        resources = [
            {
                "title": f"GitHub 开源仓库搜索: {cname}",
                "platform": "GitHub",
                "url": f"https://github.com/search?q={cname}&type=repositories",
                "use_case": "找开源代码和笔记",
                "reason": "通过直接搜索可以找到历届学长学姐可能公开的资料库"
            },
            {
                "title": f"B站 视频教程: {cname}",
                "platform": "Bilibili",
                "url": f"https://search.bilibili.com/all?keyword={cname}",
                "use_case": "补基础概念",
                "reason": "适合完全没听课的同学通过网课快速入门"
            }
        ]
        
        for r in resources:
            r_id = db.generate_id()
            db.execute("""
                INSERT INTO Resource (id, course_id, title, platform, url, use_case, reason)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (r_id, course_id, r['title'], r['platform'], r['url'], r['use_case'], r['reason']))
        
        return resources

class ExamStyleAgent:
    def __init__(self, llm: LLMProvider):
        self.llm = llm

    def clone_style(self, course_id: str) -> dict[str, Any]:
        materials = db.query_all("SELECT filename, parsed_text FROM Material WHERE course_id = ? AND (filename LIKE '%往年题%' OR filename LIKE '%模拟%')", (course_id,))
        context_text = "\n".join(m['parsed_text'][:1000] for m in materials if m['parsed_text'])
        
        prompt = f"""分析以下往年题资料，总结考试风格：
{context_text}

输出 strict JSON:
{{
  "question_type_distribution": {{"简答": 5, "综合": 2}},
  "style": ["工具流程", "理论"],
  "difficulty": "中等偏上"
}}"""
        messages = [{"role": "user", "content": prompt}]
        fallback = {"question_type_distribution": {"未知题型": 10}, "style": ["常规"], "difficulty": "中等"}
        parsed, res = self.llm.chat_json(messages, fallback=fallback)
        return parsed

class DashboardAgent:
    def get_dashboard(self, course_id: str) -> dict[str, Any]:
        course = db.query_one("SELECT name, exam_date FROM Course WHERE id = ?", (course_id,))
        if not course:
            return {"error": "Course not found"}
            
        # Progress stats
        import datetime
        today = datetime.date.today().isoformat()
        progress = db.query_one("SELECT questions_answered, correct_answers FROM StudyProgress WHERE course_id = ? AND study_date = ?", (course_id, today))
        
        answered_today = progress["questions_answered"] if progress else 0
        correct_today = progress["correct_answers"] if progress else 0
        mastery_percent = int((correct_today / answered_today * 100)) if answered_today > 0 else 0
        
        # Calculate days until exam
        days_left = -1
        if course.get("exam_date"):
            try:
                exam_d = datetime.datetime.strptime(course["exam_date"], "%Y-%m-%d").date()
                days_left = (exam_d - datetime.date.today()).days
            except:
                pass
                
        # Generate tasks
        tasks = []
        mistakes = db.query_all("SELECT COUNT(*) as c FROM Mistake WHERE course_id = ?", (course_id,))
        mistake_cnt = mistakes[0]["c"] if mistakes else 0
        if mistake_cnt > 0:
            tasks.append({"title": f"复习 {mistake_cnt} 道错题", "type": "mistake", "action": "开始重练"})
        
        tasks.append({"title": "刷 10 道高频预测题", "type": "practice", "action": "开始刷题"})
        
        return {
            "course_name": course["name"],
            "days_until_exam": days_left if days_left >= 0 else "未设置",
            "today_answered": answered_today,
            "mastery_percent": mastery_percent,
            "tasks": tasks
        }
        
    def get_streak(self, course_id: str) -> list[dict[str, Any]]:
        return db.query_all("SELECT study_date as date, questions_answered as count FROM StudyProgress WHERE course_id = ? ORDER BY study_date DESC LIMIT 30", (course_id,))

class KeyBoyV2System:
    def __init__(self):
        self.llm = LLMProvider()
        self.profile_agent = CourseProfileAgent(self.llm)
        self.map_agent = KnowledgeMapAgent(self.llm)
        self.plan_agent = CrammingPlanAgent(self.llm)
        self.practice_agent = PracticeAgent(self.llm)
        self.teach_agent = TeachBackAgent(self.llm)
        self.pack_agent = ExamPackAgent(self.llm)
        self.resource_agent = ResourceDiscoveryAgent()
        self.style_agent = ExamStyleAgent(self.llm)
        self.dashboard_agent = DashboardAgent()
