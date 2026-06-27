CREATE TABLE IF NOT EXISTS Course (
    id TEXT PRIMARY KEY,
    name TEXT,
    university TEXT,
    school TEXT,
    major TEXT,
    teacher TEXT,
    exam_type TEXT,
    exam_date TEXT,
    target_score TEXT,
    remaining_time TEXT,
    student_level TEXT,
    profile_json TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS Material (
    id TEXT PRIMARY KEY,
    course_id TEXT,
    filename TEXT,
    file_type TEXT,
    material_type TEXT,
    weight_level TEXT,
    path TEXT,
    parsed_text TEXT,
    status TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(course_id) REFERENCES Course(id)
);

CREATE TABLE IF NOT EXISTS Chunk (
    id TEXT PRIMARY KEY,
    material_id TEXT,
    course_id TEXT,
    document_page_id TEXT,
    ordinal INTEGER,
    page_number INTEGER,
    slide_number INTEGER,
    section_title TEXT,
    char_start INTEGER,
    char_end INTEGER,
    content_hash TEXT,
    parent_chunk_id TEXT,
    text TEXT,
    embedding_id TEXT,
    token_count INTEGER,
    status TEXT DEFAULT 'ready',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(material_id) REFERENCES Material(id),
    FOREIGN KEY(course_id) REFERENCES Course(id),
    FOREIGN KEY(document_page_id) REFERENCES DocumentPage(id)
);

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

CREATE TABLE IF NOT EXISTS Topic (
    id TEXT PRIMARY KEY,
    course_id TEXT,
    name TEXT,
    category TEXT,
    importance TEXT,
    summary TEXT,
    exam_answer_short TEXT,
    exam_answer_full TEXT,
    mastery_score REAL,
    source_refs_json TEXT,
    possible_question_types_json TEXT,
    common_mistakes_json TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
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

CREATE TABLE IF NOT EXISTS Question (
    id TEXT PRIMARY KEY,
    course_id TEXT,
    type TEXT,
    difficulty TEXT,
    question_text TEXT,
    answer_full TEXT,
    answer_short TEXT,
    scoring_points_json TEXT,
    common_mistakes_json TEXT,
    source_refs_json TEXT,
    topic_ids_json TEXT,
    is_active INTEGER DEFAULT 1,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(course_id) REFERENCES Course(id)
);

CREATE TABLE IF NOT EXISTS UserAnswer (
    id TEXT PRIMARY KEY,
    question_id TEXT,
    course_id TEXT,
    user_answer TEXT,
    score REAL,
    feedback TEXT,
    missing_points_json TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(question_id) REFERENCES Question(id),
    FOREIGN KEY(course_id) REFERENCES Course(id)
);

CREATE TABLE IF NOT EXISTS ExamPack (
    id TEXT PRIMARY KEY,
    course_id TEXT,
    title TEXT,
    content_markdown TEXT,
    content_html TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(course_id) REFERENCES Course(id)
);

CREATE TABLE IF NOT EXISTS StudyArtifact (
    id TEXT PRIMARY KEY,
    course_id TEXT NOT NULL,
    artifact_type TEXT,
    title TEXT,
    content_markdown TEXT,
    source_refs_json TEXT,
    metadata_json TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(course_id) REFERENCES Course(id)
);

CREATE TABLE IF NOT EXISTS Mistake (
    id TEXT PRIMARY KEY,
    course_id TEXT NOT NULL,
    question_id TEXT NOT NULL,
    mistake_type TEXT,
    user_answer TEXT,
    correct_answer TEXT,
    score REAL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(course_id) REFERENCES Course(id)
);

CREATE TABLE IF NOT EXISTS Resource (
    id TEXT PRIMARY KEY,
    course_id TEXT NOT NULL,
    title TEXT,
    platform TEXT,
    url TEXT,
    use_case TEXT,
    reason TEXT,
    score REAL DEFAULT 0,
    risk_level TEXT,
    summary TEXT,
    matched_topics_json TEXT,
    watch_priority TEXT,
    source_type TEXT,
    query TEXT,
    recommendation TEXT,
    thumbnail TEXT,
    published_at TEXT,
    raw_json TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(course_id) REFERENCES Course(id)
);

CREATE TABLE IF NOT EXISTS StudyProgress (
    id TEXT PRIMARY KEY,
    course_id TEXT NOT NULL,
    study_date TEXT NOT NULL,
    questions_answered INTEGER DEFAULT 0,
    correct_answers INTEGER DEFAULT 0,
    time_spent_seconds INTEGER DEFAULT 0,
    UNIQUE(course_id, study_date),
    FOREIGN KEY(course_id) REFERENCES Course(id)
);

CREATE TABLE IF NOT EXISTS ReviewItem (
    id TEXT PRIMARY KEY,
    course_id TEXT NOT NULL,
    topic_id TEXT,
    question_id TEXT,
    item_type TEXT,
    title TEXT,
    prompt TEXT,
    answer TEXT,
    priority REAL DEFAULT 0,
    status TEXT DEFAULT 'scheduled',
    due_at TEXT,
    interval_days REAL DEFAULT 1,
    ease REAL DEFAULT 2.3,
    source_refs_json TEXT,
    metadata_json TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(course_id) REFERENCES Course(id),
    FOREIGN KEY(topic_id) REFERENCES Topic(id),
    FOREIGN KEY(question_id) REFERENCES Question(id)
);

CREATE TABLE IF NOT EXISTS Job (
    id TEXT PRIMARY KEY,
    course_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    label TEXT,
    status TEXT NOT NULL DEFAULT 'queued',
    progress INTEGER DEFAULT 0,
    message TEXT,
    payload_json TEXT,
    result_json TEXT,
    error TEXT,
    traceback TEXT,
    attempts INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    started_at TIMESTAMP,
    completed_at TIMESTAMP,
    FOREIGN KEY(course_id) REFERENCES Course(id)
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

CREATE INDEX IF NOT EXISTS idx_job_status_created ON Job(status, created_at);
CREATE INDEX IF NOT EXISTS idx_job_course_status ON Job(course_id, status);
CREATE INDEX IF NOT EXISTS idx_document_page_course_material ON DocumentPage(course_id, material_id);
CREATE INDEX IF NOT EXISTS idx_chunk_course_material ON Chunk(course_id, material_id);
CREATE INDEX IF NOT EXISTS idx_chunk_embedding_course_model ON ChunkEmbedding(course_id, model);
CREATE INDEX IF NOT EXISTS idx_concept_node_course_importance ON ConceptNode(course_id, importance);
CREATE INDEX IF NOT EXISTS idx_concept_relation_course_source ON ConceptRelation(course_id, source_node_id);
CREATE INDEX IF NOT EXISTS idx_concept_evidence_course_node ON ConceptEvidence(course_id, concept_node_id);
CREATE INDEX IF NOT EXISTS idx_retrieval_run_course_created ON RetrievalRun(course_id, created_at);
CREATE INDEX IF NOT EXISTS idx_citation_retrieval ON Citation(retrieval_run_id);
