import json
import os
import time
import urllib.error
import urllib.request


BASE_URL = os.getenv("KEYBOY_TEST_BASE_URL", "http://127.0.0.1:8789/api")


def request(method, path, data=None, files=None):
    url = f"{BASE_URL}{path}"
    headers = {}
    if files:
        boundary = "----KeyBoyRagEvalBoundary"
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        body = []
        for key, fileinfo in files.items():
            filename, filedata = fileinfo
            body.append(
                f"--{boundary}\r\n"
                f"Content-Disposition: form-data; name=\"{key}\"; filename=\"{filename}\"\r\n"
                "Content-Type: text/plain\r\n\r\n"
                f"{filedata}\r\n"
            )
        body.append(f"--{boundary}--\r\n")
        payload = "".join(body).encode("utf-8")
    elif data is not None:
        headers["Content-Type"] = "application/json"
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
    else:
        payload = None
    req = urllib.request.Request(url, data=payload, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


FIXTURES = {
    "postgis.txt": "PostGIS 是 PostgreSQL 的空间扩展，支持地理空间对象、空间索引、空间分析函数和地理数据查询。",
    "uml.txt": "UML 用例图用于表达用户目标、参与者和系统边界，类图表达静态结构，时序图表达对象交互流程。",
    "testing.txt": "黑盒测试常用等价类划分和边界值分析设计测试用例；白盒测试关注语句覆盖、判定覆盖和条件覆盖。",
}

QUERIES = [
    ("地理空间对象分析", "postgis.txt"),
    ("用例图表达用户目标", "uml.txt"),
    ("等价类边界值设计测试用例", "testing.txt"),
]


def main():
    status, data = request("POST", "/courses", data={"name": "RAG Eval Course", "university": "KeyBoy Eval"})
    assert status == 200, data
    course_id = data["id"]
    try:
        for filename, text in FIXTURES.items():
            status, upload = request("POST", f"/courses/{course_id}/materials/upload", files={"file": (filename, text)})
            assert status == 200, upload
            assert upload.get("ingest_mode") == "structured_v2_1_1", upload

        rows = []
        for query, expected in QUERIES:
            status, result = request("POST", f"/courses/{course_id}/search", data={"query": query, "top_k": 5})
            assert status == 200, result
            chunks = result.get("chunks") or []
            top_material = chunks[0].get("filename") if chunks else ""
            top5 = {chunk.get("filename") for chunk in chunks}
            verified = sum(
                1
                for citation in result.get("citations") or []
                if citation.get("verifier_status") in {"verified", "normalized_verified"}
            )
            rows.append(
                {
                    "query": query,
                    "expected": expected,
                    "top_material": top_material,
                    "top1": top_material == expected,
                    "top5": expected in top5,
                    "verified_citations": verified,
                    "ranker": result.get("retrieval_meta", {}).get("ranker"),
                    "vector_model": result.get("retrieval_meta", {}).get("vector", {}).get("model"),
                }
            )

        top1_rate = sum(1 for row in rows if row["top1"]) / len(rows)
        top5_rate = sum(1 for row in rows if row["top5"]) / len(rows)
        print(json.dumps({"top1_rate": top1_rate, "top5_rate": top5_rate, "rows": rows}, ensure_ascii=False, indent=2))
        assert top1_rate >= 0.66, rows
        assert top5_rate == 1.0, rows
        assert all(row["verified_citations"] >= 1 for row in rows), rows
    finally:
        request("DELETE", f"/courses/{course_id}")
        time.sleep(0.1)


if __name__ == "__main__":
    main()
