import sqlite3
import json
import uuid
import os
from contextlib import contextmanager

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
        _migrate_chunk_table(conn)
        _ensure_v2_1_1_tables(conn)
        _repair_orphaned_learning_rows(conn)
        _rebuild_chunk_fts(conn)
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

def _migrate_chunk_table(conn):
    cur = conn.cursor()
    cur.execute("PRAGMA table_info(Chunk)")
    columns = {row[1] for row in cur.fetchall()}
    additions = {
        "document_page_id": "TEXT",
        "ordinal": "INTEGER",
        "char_start": "INTEGER",
        "char_end": "INTEGER",
        "content_hash": "TEXT",
        "parent_chunk_id": "TEXT",
        "status": "TEXT DEFAULT 'ready'",
    }
    for name, definition in additions.items():
        if name not in columns:
            cur.execute(f"ALTER TABLE Chunk ADD COLUMN {name} {definition}")

def _ensure_v2_1_1_tables(conn):
    cur = conn.cursor()
    cur.executescript(
        """
        CREATE TABLE IF NOT EXISTS DocumentPage (
            id TEXT PRIMARY KEY,
            material_id TEXT NOT NULL,
            course_id TEXT NOT NULL,
            page_number INTEGER,
            slide_number INTEGER,
            section_title TEXT,
            text TEXT,
            char_start INTEGER,
            char_end INTEGER,
            metadata_json TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(material_id) REFERENCES Material(id),
            FOREIGN KEY(course_id) REFERENCES Course(id)
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS ChunkFTS USING fts5(
            chunk_id UNINDEXED,
            course_id UNINDEXED,
            material_id UNINDEXED,
            filename,
            section_title,
            text
        );
        CREATE TABLE IF NOT EXISTS ChunkEmbedding (
            id TEXT PRIMARY KEY,
            chunk_id TEXT NOT NULL,
            course_id TEXT NOT NULL,
            model TEXT NOT NULL,
            provider TEXT,
            dimension INTEGER,
            vector_json TEXT NOT NULL,
            content_hash TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(chunk_id, model, content_hash),
            FOREIGN KEY(chunk_id) REFERENCES Chunk(id),
            FOREIGN KEY(course_id) REFERENCES Course(id)
        );
        CREATE TABLE IF NOT EXISTS ConceptNode (
            id TEXT PRIMARY KEY,
            course_id TEXT NOT NULL,
            topic_id TEXT,
            name TEXT NOT NULL,
            category TEXT,
            importance TEXT,
            mastery_score REAL DEFAULT 0,
            evidence_count INTEGER DEFAULT 0,
            coverage_score REAL DEFAULT 0,
            confidence TEXT,
            status TEXT DEFAULT 'active',
            metadata_json TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(course_id, topic_id),
            FOREIGN KEY(course_id) REFERENCES Course(id),
            FOREIGN KEY(topic_id) REFERENCES Topic(id)
        );
        CREATE TABLE IF NOT EXISTS ConceptRelation (
            id TEXT PRIMARY KEY,
            course_id TEXT NOT NULL,
            source_node_id TEXT NOT NULL,
            target_node_id TEXT NOT NULL,
            relation_type TEXT,
            weight REAL DEFAULT 0,
            evidence_json TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(course_id) REFERENCES Course(id),
            FOREIGN KEY(source_node_id) REFERENCES ConceptNode(id),
            FOREIGN KEY(target_node_id) REFERENCES ConceptNode(id)
        );
        CREATE TABLE IF NOT EXISTS ConceptEvidence (
            id TEXT PRIMARY KEY,
            course_id TEXT NOT NULL,
            concept_node_id TEXT NOT NULL,
            chunk_id TEXT,
            material_id TEXT,
            material TEXT,
            page_number INTEGER,
            weight_level TEXT,
            quote TEXT,
            verifier_status TEXT,
            coverage_score REAL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(course_id) REFERENCES Course(id),
            FOREIGN KEY(concept_node_id) REFERENCES ConceptNode(id),
            FOREIGN KEY(chunk_id) REFERENCES Chunk(id),
            FOREIGN KEY(material_id) REFERENCES Material(id)
        );
        CREATE TABLE IF NOT EXISTS RetrievalRun (
            id TEXT PRIMARY KEY,
            course_id TEXT NOT NULL,
            query TEXT,
            mode TEXT,
            filters_json TEXT,
            candidate_count INTEGER DEFAULT 0,
            result_json TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(course_id) REFERENCES Course(id)
        );
        CREATE TABLE IF NOT EXISTS Citation (
            id TEXT PRIMARY KEY,
            retrieval_run_id TEXT,
            course_id TEXT NOT NULL,
            chunk_id TEXT,
            material_id TEXT,
            quote TEXT,
            char_start INTEGER,
            char_end INTEGER,
            verifier_status TEXT,
            confidence REAL DEFAULT 0,
            reason TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(retrieval_run_id) REFERENCES RetrievalRun(id),
            FOREIGN KEY(course_id) REFERENCES Course(id),
            FOREIGN KEY(chunk_id) REFERENCES Chunk(id),
            FOREIGN KEY(material_id) REFERENCES Material(id)
        );
        CREATE TABLE IF NOT EXISTS AgentRun (
            id TEXT PRIMARY KEY,
            course_id TEXT NOT NULL,
            action TEXT,
            agent_name TEXT,
            retrieval_run_id TEXT,
            input_json TEXT,
            output_json TEXT,
            status TEXT,
            error TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(course_id) REFERENCES Course(id),
            FOREIGN KEY(retrieval_run_id) REFERENCES RetrievalRun(id)
        );
        CREATE TABLE IF NOT EXISTS JobEvent (
            id TEXT PRIMARY KEY,
            job_id TEXT NOT NULL,
            level TEXT DEFAULT 'info',
            message TEXT,
            payload_json TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(job_id) REFERENCES Job(id)
        );
        CREATE INDEX IF NOT EXISTS idx_document_page_course_material ON DocumentPage(course_id, material_id);
        CREATE INDEX IF NOT EXISTS idx_chunk_course_material ON Chunk(course_id, material_id);
        CREATE INDEX IF NOT EXISTS idx_chunk_hash ON Chunk(content_hash);
        CREATE INDEX IF NOT EXISTS idx_chunk_embedding_course_model ON ChunkEmbedding(course_id, model);
        CREATE INDEX IF NOT EXISTS idx_concept_node_course_importance ON ConceptNode(course_id, importance);
        CREATE INDEX IF NOT EXISTS idx_concept_relation_course_source ON ConceptRelation(course_id, source_node_id);
        CREATE INDEX IF NOT EXISTS idx_concept_evidence_course_node ON ConceptEvidence(course_id, concept_node_id);
        CREATE INDEX IF NOT EXISTS idx_retrieval_run_course_created ON RetrievalRun(course_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_citation_retrieval ON Citation(retrieval_run_id);
        """
    )

def _rebuild_chunk_fts(conn):
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='ChunkFTS'")
    if not cur.fetchone()[0]:
        return
    cur.execute("SELECT COUNT(*) FROM ChunkFTS")
    if cur.fetchone()[0]:
        return
    cur.execute(
        """
        INSERT INTO ChunkFTS (chunk_id, course_id, material_id, filename, section_title, text)
        SELECT c.id, c.course_id, c.material_id, COALESCE(m.filename, ''), COALESCE(c.section_title, ''), COALESCE(c.text, '')
        FROM Chunk c
        LEFT JOIN Material m ON m.id = c.material_id
        WHERE COALESCE(c.text, '') != ''
        """
    )

def _repair_orphaned_learning_rows(conn):
    cur = conn.cursor()
    cur.execute(
        """
        DELETE FROM ReviewItem
        WHERE topic_id IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM Topic WHERE Topic.id = ReviewItem.topic_id)
        """
    )
    cur.execute(
        """
        DELETE FROM ReviewItem
        WHERE question_id IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM Question WHERE Question.id = ReviewItem.question_id)
        """
    )
    cur.execute(
        """
        DELETE FROM UserAnswer
        WHERE question_id IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM Question WHERE Question.id = UserAnswer.question_id)
        """
    )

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

def execute_many(query, rows):
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.executemany(query, rows)
        conn.commit()
        return cur.rowcount
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

@contextmanager
def transaction():
    conn = get_connection()
    try:
        conn.execute("BEGIN")
        yield conn
        conn.commit()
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
        deleted = {}
        conn.execute("BEGIN")
        try:
            cur = conn.execute(
                "DELETE FROM ChunkFTS WHERE course_id = ?",
                (course_id,),
            )
            deleted["ChunkFTS"] = cur.rowcount
        except sqlite3.OperationalError:
            deleted["ChunkFTS"] = 0
        cur = conn.execute(
            "DELETE FROM JobEvent WHERE job_id IN (SELECT id FROM Job WHERE course_id = ?)",
            (course_id,),
        )
        deleted["JobEvent"] = cur.rowcount
        cur = conn.execute("DELETE FROM ChunkEmbedding WHERE course_id = ?", (course_id,))
        deleted["ChunkEmbedding"] = cur.rowcount
        for table in ["ConceptEvidence", "ConceptRelation", "ConceptNode"]:
            cur = conn.execute(f"DELETE FROM {table} WHERE course_id = ?", (course_id,))
            deleted[table] = cur.rowcount
        tables = [
            "Citation",
            "AgentRun",
            "RetrievalRun",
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
            "DocumentPage",
            "Material",
            "Job",
        ]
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
