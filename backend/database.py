import sqlite3
import json
import uuid
import os

DB_PATH = os.path.join(os.path.dirname(__file__), "..", "data", "keyboy.db")

def get_connection():
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn

def init_db():
    conn = get_connection()
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        schema_path = os.path.join(os.path.dirname(__file__), "schema.sql")
        with open(schema_path, "r", encoding="utf-8") as f:
            conn.executescript(f.read())
        _migrate_resource_table(conn)
        _migrate_question_table(conn)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def _migrate_resource_table(conn):
    cur = conn.cursor()
    cur.execute("PRAGMA table_info(Resource)")
    columns = {row[1] for row in cur.fetchall()}
    additions = {
        "score": "REAL DEFAULT 0",
        "risk_level": "TEXT",
        "summary": "TEXT",
        "matched_topics_json": "TEXT",
        "watch_priority": "TEXT",
        "source_type": "TEXT",
        "query": "TEXT",
        "recommendation": "TEXT",
        "thumbnail": "TEXT",
        "published_at": "TEXT",
        "raw_json": "TEXT",
    }
    for name, definition in additions.items():
        if name not in columns:
            cur.execute(f"ALTER TABLE Resource ADD COLUMN {name} {definition}")

def _migrate_question_table(conn):
    cur = conn.cursor()
    cur.execute("PRAGMA table_info(Question)")
    columns = {row[1] for row in cur.fetchall()}
    if "is_active" not in columns:
        cur.execute("ALTER TABLE Question ADD COLUMN is_active INTEGER DEFAULT 1")

def execute(query, params=()):
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(query, params)
        conn.commit()
        return cur.lastrowid
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def query_one(query, params=()):
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(query, params)
        row = cur.fetchone()
        return dict(row) if row else None
    finally:
        conn.close()

def query_all(query, params=()):
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(query, params)
        rows = cur.fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()

def generate_id():
    return str(uuid.uuid4())

def delete_course(course_id):
    conn = get_connection()
    try:
        material_rows = conn.execute("SELECT path FROM Material WHERE course_id = ?", (course_id,)).fetchall()
        tables = [
            "Job",
            "ReviewItem",
            "StudyProgress",
            "Resource",
            "Mistake",
            "StudyArtifact",
            "ExamPack",
            "UserAnswer",
            "Question",
            "Topic",
            "Chunk",
            "Material",
        ]
        deleted = {}
        conn.execute("BEGIN")
        for table in tables:
            cur = conn.execute(f"DELETE FROM {table} WHERE course_id = ?", (course_id,))
            deleted[table] = cur.rowcount
        course_cur = conn.execute("DELETE FROM Course WHERE id = ?", (course_id,))
        deleted["Course"] = course_cur.rowcount
        conn.commit()
        return {
            "deleted": deleted,
            "material_paths": [row["path"] for row in material_rows if row["path"]],
        }
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
