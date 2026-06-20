from __future__ import annotations

import json
import threading
import traceback
from typing import Any, Callable

from . import database as db


JobCallback = Callable[[int, str], None]
JobDispatcher = Callable[[str, str, dict[str, Any], JobCallback], Any]


class JobManager:
    def __init__(self) -> None:
        self._dispatcher: JobDispatcher | None = None
        self._active: set[str] = set()
        self._lock = threading.Lock()

    def configure(self, dispatcher: JobDispatcher) -> None:
        self._dispatcher = dispatcher

    def start(self, *, course_id: str, kind: str, label: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        job_id = db.generate_id()
        db.execute(
            """
            INSERT INTO Job (
                id, course_id, kind, label, status, progress, message, payload_json,
                attempts, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, 'queued', 0, '排队中', ?, 0, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            """,
            (job_id, course_id, kind, label, self._dumps(payload or {})),
        )
        self._spawn(job_id)
        return self.get(job_id) or {"id": job_id, "status": "queued"}

    def get(self, job_id: str) -> dict[str, Any] | None:
        row = db.query_one("SELECT * FROM Job WHERE id = ?", (job_id,))
        return self._parse(row) if row else None

    def recover_pending(self) -> int:
        db.execute(
            """
            UPDATE Job
            SET status = 'queued', progress = MIN(progress, 95),
                message = '服务重启后恢复执行', updated_at = CURRENT_TIMESTAMP
            WHERE status = 'running'
            """
        )
        rows = db.query_all("SELECT id FROM Job WHERE status = 'queued' ORDER BY created_at")
        for row in rows:
            self._spawn(row["id"])
        return len(rows)

    def active_for_course(self, course_id: str) -> list[dict[str, Any]]:
        rows = db.query_all(
            "SELECT * FROM Job WHERE course_id = ? AND status IN ('queued', 'running') ORDER BY created_at",
            (course_id,),
        )
        return [self._parse(row) for row in rows]

    def _spawn(self, job_id: str) -> None:
        if not self._dispatcher:
            raise RuntimeError("Job dispatcher is not configured")
        with self._lock:
            if job_id in self._active:
                return
            self._active.add(job_id)
        thread = threading.Thread(target=self._run, args=(job_id,), daemon=True)
        thread.start()

    def _run(self, job_id: str) -> None:
        try:
            job = self.get(job_id)
            if not job or job.get("status") not in {"queued", "running"}:
                return
            course_id = job.get("course_id") or ""
            if not db.query_one("SELECT id FROM Course WHERE id = ?", (course_id,)):
                self._update(
                    job_id,
                    status="failed",
                    progress=100,
                    message="课程不存在，任务无法恢复",
                    error="Course not found",
                    completed=True,
                )
                return

            self._update(
                job_id,
                status="running",
                progress=max(5, int(job.get("progress") or 0)),
                message="开始执行",
                increment_attempts=True,
                started=True,
            )

            def progress(value: int, message: str) -> None:
                self._update(
                    job_id,
                    status="running",
                    progress=max(0, min(99, int(value))),
                    message=message,
                )

            dispatcher = self._dispatcher
            if not dispatcher:
                raise RuntimeError("Job dispatcher is not configured")
            result = dispatcher(course_id, job["kind"], job.get("payload") or {}, progress)
            self._update(
                job_id,
                status="succeeded",
                progress=100,
                message="已完成",
                result=result,
                error=None,
                trace=None,
                completed=True,
            )
        except Exception as exc:
            self._update(
                job_id,
                status="failed",
                progress=100,
                message="执行失败",
                error=str(exc),
                trace=traceback.format_exc(limit=12),
                completed=True,
            )
        finally:
            with self._lock:
                self._active.discard(job_id)

    def _update(
        self,
        job_id: str,
        *,
        status: str | None = None,
        progress: int | None = None,
        message: str | None = None,
        result: Any = ...,
        error: str | None | object = ...,
        trace: str | None | object = ...,
        increment_attempts: bool = False,
        started: bool = False,
        completed: bool = False,
    ) -> None:
        assignments = ["updated_at = CURRENT_TIMESTAMP"]
        params: list[Any] = []
        for column, value in (("status", status), ("progress", progress), ("message", message)):
            if value is not None:
                assignments.append(f"{column} = ?")
                params.append(value)
        if result is not ...:
            assignments.append("result_json = ?")
            params.append(self._dumps(result) if result is not None else None)
        if error is not ...:
            assignments.append("error = ?")
            params.append(error)
        if trace is not ...:
            assignments.append("traceback = ?")
            params.append(trace)
        if increment_attempts:
            assignments.append("attempts = attempts + 1")
        if started:
            assignments.append("started_at = COALESCE(started_at, CURRENT_TIMESTAMP)")
        if completed:
            assignments.append("completed_at = CURRENT_TIMESTAMP")
        params.append(job_id)
        db.execute(f"UPDATE Job SET {', '.join(assignments)} WHERE id = ?", tuple(params))

    @staticmethod
    def _parse(row: dict[str, Any]) -> dict[str, Any]:
        item = dict(row)
        item["payload"] = JobManager._loads(item.pop("payload_json", None), {})
        item["result"] = JobManager._loads(item.pop("result_json", None), None)
        item["progress"] = int(item.get("progress") or 0)
        item["attempts"] = int(item.get("attempts") or 0)
        return item

    @staticmethod
    def _dumps(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False)

    @staticmethod
    def _loads(value: str | None, default: Any) -> Any:
        if not value:
            return default
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return default


JOBS = JobManager()
