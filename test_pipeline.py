import urllib.request
import os
import json
import time

from backend.citations import compact_snippet, verify_quote

BASE_URL = os.getenv("KEYBOY_TEST_BASE_URL", "http://127.0.0.1:8789/api")

long_text = "PostGIS 是 PostgreSQL 的空间扩展，支持空间索引、空间分析和地理对象。" * 20
long_quote = compact_snippet(long_text, 180)
assert verify_quote(long_text, long_quote)["status"] in {"verified", "normalized_verified"}

def request(method, path, data=None, files=None):
    url = f"{BASE_URL}{path}"
    headers = {}
    
    if files:
        # Very hacky multipart for testing
        boundary = "----WebKitFormBoundary7MA4YWxkTrZu0gW"
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        body = []
        for key, fileinfo in files.items():
            filename, filedata = fileinfo
            body.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{key}\"; filename=\"{filename}\"\r\nContent-Type: text/plain\r\n\r\n{filedata}\r\n")
        body.append(f"--{boundary}--\r\n")
        body_bytes = "".join(body).encode("utf-8")
    elif data is not None:
        body_bytes = json.dumps(data).encode("utf-8")
        headers["Content-Type"] = "application/json"
    else:
        body_bytes = None
        
    req = urllib.request.Request(url, data=body_bytes, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req) as response:
            return response.status, json.loads(response.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()

print("1. Create Course")
status, data = request("POST", "/courses", data={
    "name": "Test Course", "university": "Test Uni", "target_score": "90+", "remaining_time": "3天"
})
assert status == 200, data
course_id = data["id"]
print(f"Course ID: {course_id}")

print("2. Upload Material")
file_content = "PostGIS 是 PostgreSQL 关系数据库的空间扩展，增加了对地理空间对象、空间索引和空间分析函数的支持。"
status, data = request("POST", f"/courses/{course_id}/materials/upload", files={"file": ("test.txt", file_content)})
assert status == 200, data
assert data.get("ingest_mode") == "structured_v2_1_1", data
assert data.get("pages", 0) >= 1, data
print(data)

print("3. Generate Profile")
status, data = request("POST", f"/courses/{course_id}/generate-profile")
print(data)

print("4. Generate Knowledge Map")
status, data = request("POST", f"/courses/{course_id}/generate-knowledge-map")
assert status == 200, data
assert isinstance(data, list), data
assert data, data
print(data)

print("4b. Fetch Concept Graph")
status, data = request("GET", f"/courses/{course_id}/concept-graph")
assert status == 200, data
assert isinstance(data, dict), data
assert isinstance(data.get("nodes"), list), data
assert isinstance(data.get("relations"), list), data
assert isinstance(data.get("summary"), dict), data
assert isinstance(data.get("weak_nodes"), list), data
assert isinstance(data.get("next_actions"), list), data
summary = data["summary"]
assert summary.get("node_count") == len(data["nodes"]), data
assert summary.get("node_count", 0) >= 1, data
assert summary.get("relation_count") == len(data["relations"]), data
assert "avg_coverage" in summary, data
assert "high_priority_count" in summary, data
assert data["next_actions"], data
concept_node = data["nodes"][0]
assert concept_node.get("id"), concept_node
assert concept_node.get("topic_id"), concept_node
assert concept_node.get("name"), concept_node
assert concept_node.get("coverage_level") in {"strong", "medium", "weak", "missing"}, concept_node
assert isinstance(concept_node.get("metadata"), dict), concept_node
assert isinstance(concept_node.get("evidence"), list), concept_node
assert concept_node.get("next_actions"), concept_node
if concept_node["evidence"]:
    evidence = concept_node["evidence"][0]
    assert evidence.get("material"), evidence
    assert evidence.get("page_number"), evidence
    assert evidence.get("quote"), evidence
    assert evidence.get("verifier_status"), evidence
concept_graph_counts = {
    "nodes": summary["node_count"],
    "relations": summary["relation_count"],
    "evidence": sum(len(node.get("evidence") or []) for node in data["nodes"]),
}
print(data)

print("5. Generate Study Plan")
status, data = request("POST", f"/courses/{course_id}/generate-study-plan", data={})
print(data)

print("6. Generate Practice Questions")
status, data = request("POST", f"/courses/{course_id}/generate-questions")
qs = data
print(qs)

print("6b. Generate Exam Strategy")
status, data = request("POST", f"/courses/{course_id}/generate-exam-strategy")
assert status == 200, data
assert "highest_priority_topics" in data, data
assert "next_actions" in data, data
print(data)

print("6c. Generate Open Book Index")
status, data = request("POST", f"/courses/{course_id}/generate-open-book-index")
assert status == 200, data
assert "rows" in data, data
print(data)

if qs and isinstance(qs, list) and len(qs) > 0:
    q_id = qs[0].get("id")
    if q_id:
        print("7. Submit Answer")
        status, data = request("POST", f"/questions/{q_id}/submit-answer", data={"answer": "是数据库的扩展"})
        print(data)

print("8. Generate Exam Pack")
status, data = request("POST", f"/courses/{course_id}/generate-exam-pack")
print(data)

print("9. Fetch Mistakes")
status, data = request("GET", f"/courses/{course_id}/mistakes")
print(data)

print("10. Discover Resources")
status, data = request("POST", f"/courses/{course_id}/discover-resources")
print(data)

print("11. Fetch Resources")
status, data = request("GET", f"/courses/{course_id}/resources")
print(data)
resources = data if isinstance(data, list) else []

print("12. Fetch Research Brief")
status, data = request("GET", f"/courses/{course_id}/research-brief")
assert status == 200, data
assert "resource_count" in data, data
assert "coverage" in data, data
print(data)

print("13. Ask Course Sources")
status, data = request("POST", f"/courses/{course_id}/ask", data={"question": "PostGIS 考试应该怎么答？"})
assert status == 200, data
assert "answer_markdown" in data, data
assert "retrieval_run_id" in data, data
assert "verified_citations" in data, data
assert "unsupported_claims" in data, data
assert data["verified_citations"], data
first_citation = data["verified_citations"][0]
assert first_citation.get("verifier_status") in {"verified", "normalized_verified"}, first_citation
assert first_citation.get("material"), first_citation
assert first_citation.get("page") or first_citation.get("page_number"), first_citation
print(data)

print("13b. Search Course Evidence")
status, data = request("POST", f"/courses/{course_id}/search", data={"query": "PostGIS 空间索引", "top_k": 5})
assert status == 200, data
assert data.get("retrieval_run_id"), data
assert data.get("candidate_count", 0) >= 1, data
assert data.get("retrieval_meta", {}).get("ranker") == "hybrid-bm25-keyword-vector-v1", data
assert data.get("retrieval_meta", {}).get("vector", {}).get("model"), data
assert data.get("citations"), data
assert data["citations"][0].get("verifier_status") in {"verified", "normalized_verified"}, data["citations"][0]
assert data.get("chunks", [])[0].get("vector_score") is not None, data
assert "vector" in data.get("chunks", [])[0].get("_retrieval_sources", []), data
print(data)

print("13c. Vector-only Evidence Search")
status, data = request("POST", f"/courses/{course_id}/search", data={"query": "地理空间对象分析", "top_k": 5, "mode": "vector"})
assert status == 200, data
assert data.get("mode") == "vector", data
assert data.get("citations"), data
assert data.get("chunks", [])[0].get("vector_score", 0) > 0, data
print(data)

print("14. Generate Study Artifact")
status, data = request("POST", f"/courses/{course_id}/generate-study-artifact", data={"artifact_type": "study_guide"})
assert status == 200, data
assert "content_markdown" in data, data
print(data)

print("15. Fetch Study Artifacts")
status, data = request("GET", f"/courses/{course_id}/study-artifacts")
assert status == 200, data
assert isinstance(data, list), data
print(data)

if resources and resources[0].get("id"):
    print("16. Import First Resource")
    status, data = request("POST", f"/courses/{course_id}/resources/{resources[0]['id']}/import")
    assert status == 200, data
    assert "material_id" in data, data
    print(data)

print("17. Run Persisted Background Job")
status, data = request("POST", f"/courses/{course_id}/jobs", data={"action": "generate-open-book-index", "payload": {}})
assert status == 200, data
job_id = data["id"]
for _ in range(50):
    status, job = request("GET", f"/jobs/{job_id}")
    assert status == 200, job
    if job["status"] in {"succeeded", "failed"}:
        break
    time.sleep(0.2)
assert job["status"] == "succeeded", job
assert job["attempts"] >= 1, job
print({"id": job_id, "status": job["status"], "attempts": job["attempts"]})

print("18. Delete Test Course")
status, data = request("DELETE", f"/courses/{course_id}")
assert status == 200, data
assert data["status"] == "deleted", data
assert data["course_id"] == course_id, data
assert isinstance(data.get("removed_files"), int), data
assert data.get("file_errors") == [], data
deleted = data.get("deleted")
assert isinstance(deleted, dict), data
assert deleted.get("Course") == 1, data
assert deleted.get("Material", 0) >= 1, data
assert deleted.get("DocumentPage", 0) >= 1, data
assert deleted.get("Chunk", 0) >= 1, data
assert "ChunkFTS" in deleted, data
assert "ChunkEmbedding" in deleted, data
assert deleted.get("ConceptNode", 0) >= concept_graph_counts["nodes"], data
assert deleted.get("ConceptRelation", 0) >= concept_graph_counts["relations"], data
assert deleted.get("ConceptEvidence", 0) >= concept_graph_counts["evidence"], data
print(data)

print("All tests passed!")
