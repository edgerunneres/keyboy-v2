# KeyBoy V2-1.1 Implementation Plan

## Scope

This folder is an isolated copy of `keyboy-v2`. The original mature V2 checkout must remain unchanged. V2-1.1 focuses on the first production-grade foundation for becoming a top exam-oriented NotebookLM alternative:

- trustworthy source-grounded question answering
- structured document ingestion
- verifiable citations
- retrieval run replay data
- UI evidence inspection
- transactional source indexing
- hybrid retrieval and retrieval evaluation

## Implemented In This Pass

### P0: Trusted Source QA Foundation

- `/api/courses/{id}/ask` now returns `retrieval_run_id`, `candidate_count`, `verified_citations`, and `unsupported_claims`.
- Citations include material, page/slide, section title, character range, verification status, confidence, and quote.
- Citation snippets are stored without synthetic ellipses so long chunks can still be verified against source text.
- Source QA remains backward compatible with the old `citations` response field.

### P1: Structured Ingestion Base

- Upload parsing now creates `DocumentPage` records with page/slide/section metadata.
- Chunks now carry ordinal, page/slide, section title, char span, content hash, token count, and status.
- `ChunkFTS` is populated for searchable chunks, with keyword fallback when FTS is unavailable.
- Upload and resource-import write paths store Material/Page/Chunk/FTS in one transaction.
- FTS insert failures now surface instead of being silently ignored.

### Data And Observability

- Added additive schema tables: `DocumentPage`, `RetrievalRun`, `Citation`, `AgentRun`, `JobEvent`.
- Existing copied SQLite databases are migrated on startup.
- Startup migration cleans orphaned ReviewItem/UserAnswer rows inherited from older copied databases.
- Retrieval runs and citations are persisted for future evaluation and debugging.

### UI

- The source QA panel now surfaces verified citations, unsupported claims, retrieval run IDs, candidate counts, and citation status labels.
- The source modal now behaves as a compact evidence viewer with location, verification, character range, and quote.
- The source QA page now includes a direct evidence search panel for keyword-to-page lookup before asking for a synthesized answer.
- Evidence search now surfaces retrieval mode, vector model, vector score, retrieval sources, and rank score.

## Implemented In Round 2

### P2: Strong RAG Kernel

- Added `ChunkEmbedding` storage with content-hash tracking and course cleanup.
- Added deterministic local `local-hash-v1` embeddings so vector retrieval works offline.
- Added optional OpenAI-compatible `/embeddings` support through the same local settings model.
- Search modes now support `hybrid`, `fts`, `keyword`, and `vector`.
- Hybrid retrieval merges FTS/BM25, keyword hits, vector cosine, source weight, exact-match boosts, and material diversity.
- Retrieval run result JSON now persists ranker metadata, vector metadata, source counts, result scores, and retrieval sources.
- `test_pipeline.py` now covers hybrid ranker metadata and vector-only search.
- Added `rag_eval.py` with fixed retrieval fixtures and top-1/top-5 checks.

## Next Milestones

### Milestone 1: Citation Coverage And Rerank Quality

- Add cross-encoder or LLM reranking for ambiguous multi-document courses.
- Add sentence-level citation coverage verification.
- Add larger retrieval eval fixtures across PPT/PDF/DOCX/TXT and Chinese exam questions.

### Milestone 2: Exam Knowledge Graph

- Persist concept nodes and concept relations.
- Track evidence coverage and confidence per concept.
- Let graph nodes trigger source QA, practice generation, open-book indexing, and exam-pack inclusion.

### Milestone 3: Active Recall Engine

- Calibrate Teach-back grading against human-scored examples.
- Add mistake taxonomy and remediation tasks.
- Use spaced repetition intervals that consider exam date and topic importance.
- Add mock-exam generation and score prediction.

### Milestone 4: Production Hardening

- Move expensive parsing and indexing into cancellable jobs.
- Add job events, leases, and retry policies.
- Add eval fixtures for citation support, retrieval hit rate, topic extraction, grading quality, and artifact usefulness.
- Add file size limits, API key protection, backup/restore, and deployment documentation.

## Acceptance Metrics

- Citation support rate: >= 90% on the QA eval set.
- Unsupported claim rate: <= 5%.
- Retrieval top-5 hit rate: >= 85%.
- Upload parse success: >= 95%.
- Ask latency P95: <= 8 seconds for small course spaces.
- Job failure rate: <= 2%.
