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
    page_number INTEGER,
    slide_number INTEGER,
    section_title TEXT,
    text TEXT,
    embedding_id TEXT,
    token_count INTEGER,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(material_id) REFERENCES Material(id),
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

CREATE INDEX IF NOT EXISTS idx_job_status_created ON Job(status, created_at);
CREATE INDEX IF NOT EXISTS idx_job_course_status ON Job(course_id, status);
