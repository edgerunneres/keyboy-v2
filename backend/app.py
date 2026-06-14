import argparse
import json
import mimetypes
import os
import shutil
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
from pathlib import Path
import cgi

from . import database as db
from . import ingest
from .agents import KeyBoyV2System

ROOT = Path(__file__).resolve().parents[1]
WEB_ROOT = ROOT / "web"
UPLOAD_DIR = ROOT / "data" / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

SYSTEM = KeyBoyV2System()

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

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS, PUT, DELETE")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        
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
            materials = db.query_all("SELECT id, filename, file_type, material_type, weight_level, status FROM Material WHERE course_id = ?", (course_id,))
            self._json(materials)
            return

        if path.startswith("/api/courses/") and path.endswith("/topics"):
            course_id = path.split("/")[3]
            topics = db.query_all("SELECT * FROM Topic WHERE course_id = ?", (course_id,))
            self._json(topics)
            return

        if path.startswith("/api/courses/") and path.endswith("/questions"):
            course_id = path.split("/")[3]
            questions = db.query_all("SELECT id, type, difficulty, question_text FROM Question WHERE course_id = ?", (course_id,))
            self._json(questions)
            return

        if path.startswith("/api/courses/") and path.endswith("/exam-pack"):
            course_id = path.split("/")[3]
            pack = db.query_one("SELECT * FROM ExamPack WHERE course_id = ? ORDER BY created_at DESC LIMIT 1", (course_id,))
            self._json(pack or {})
            return

        if path.startswith("/api/courses/") and path.endswith("/mistakes"):
            course_id = path.split("/")[3]
            mistakes = db.query_all("SELECT * FROM Mistake WHERE course_id = ? ORDER BY created_at DESC", (course_id,))
            self._json(mistakes)
            return

        if path.startswith("/api/courses/") and path.endswith("/resources"):
            course_id = path.split("/")[3]
            resources = db.query_all("SELECT * FROM Resource WHERE course_id = ? ORDER BY created_at DESC", (course_id,))
            self._json(resources)
            return

        if path.startswith("/api/courses/") and path.endswith("/dashboard"):
            course_id = path.split("/")[3]
            data = SYSTEM.dashboard_agent.get_dashboard(course_id)
            self._json(data)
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

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/api/settings":
            length = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(length))
            if "api_key" in data and data["api_key"]:
                os.environ["OPENAI_API_KEY"] = data["api_key"]
                SYSTEM.llm.api_key = data["api_key"]
            if "base_url" in data and data["base_url"]:
                os.environ["KEYBOY_LLM_BASE_URL"] = data["base_url"]
                SYSTEM.llm.base_url = data["base_url"]
            self._json({"status": "ok"})
            return

        if path == "/api/courses":
            length = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(length))
            c_id = db.generate_id()
            db.execute("""
                INSERT INTO Course (id, name, university, school, major, teacher, exam_type, exam_date, target_score, remaining_time, student_level)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (c_id, data.get("name"), data.get("university"), data.get("school"), data.get("major"), data.get("teacher"), data.get("exam_type"), data.get("exam_date"), data.get("target_score"), data.get("remaining_time"), data.get("student_level")))
            self._json({"id": c_id})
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
                    
                    text = ingest.parse_text(str(file_path))
                    m_id = db.generate_id()
                    db.execute("""
                        INSERT INTO Material (id, course_id, filename, file_type, path, parsed_text, status)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                    """, (m_id, course_id, filename, ext, str(file_path), text, "parsed"))
                    
                    chunks = ingest.chunk_text(text)
                    for i, c in enumerate(chunks):
                        db.execute("""
                            INSERT INTO Chunk (id, material_id, course_id, page_number, text)
                            VALUES (?, ?, ?, ?, ?)
                        """, (db.generate_id(), m_id, course_id, i+1, c))
                        
                    self._json({"id": m_id, "chunks": len(chunks)})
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
            course = db.query_one("SELECT remaining_time, target_score, student_level FROM Course WHERE id=?", (course_id,))
            plan = SYSTEM.plan_agent.generate(course_id, course["remaining_time"], course["target_score"], course["student_level"])
            self._json({"plan": plan})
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
    
    server = ThreadingHTTPServer((args.host, args.port), KeyBoyV2Handler)
    print(f"KeyBoy V2 running at http://{args.host}:{args.port}")
    server.serve_forever()

if __name__ == "__main__":
    main()
