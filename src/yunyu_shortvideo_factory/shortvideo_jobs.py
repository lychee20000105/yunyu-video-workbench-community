"""In-process short-video jobs with replayable server-sent events."""

from __future__ import annotations

import json
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any
from uuid import uuid4


TERMINAL_STATUSES = {"completed", "failed", "cancelled"}
MAX_EVENT_COUNT = 100
GLOBAL_JOB_LIMIT = 8
OWNER_JOB_LIMIT = 2


class JobBusyError(RuntimeError):
    """Raised when short-video task concurrency is saturated."""




class ShortVideoJobStore:
    """Keep a bounded set of jobs and ordered progress events.

    A job's public snapshot remains compatible with the existing polling API.
    The event log lets EventSource clients resume after a disconnect without
    replaying the entire task or depending on a browser-side timer.
    """

    def __init__(self, limit: int = 40) -> None:
        self._limit = max(4, int(limit))
        self._lock = threading.RLock()
        self._jobs: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
        self._active: dict[str, int] = {}
        self._active_total = 0

    def submit(
        self,
        kind: str,
        title: str,
        worker: Callable[[Callable[[int, str], None]], Any],
        owner: str = "",
        account_id: str = "",
    ) -> dict[str, Any]:
        job_id = uuid4().hex
        owner_key = str(owner or "anonymous")[:120]
        with self._lock:
            if self._active_total >= GLOBAL_JOB_LIMIT:
                raise JobBusyError("服务器当前短视频任务较多，请稍后再试。")
            if self._active.get(owner_key, 0) >= OWNER_JOB_LIMIT:
                raise JobBusyError("当前账号已有 2 个任务在进行，请等待完成后再提交。")
            self._active_total += 1
            self._active[owner_key] = self._active.get(owner_key, 0) + 1
        now = time.time()
        job = {
            "id": job_id,
            "owner": str(owner or "")[:120],
            "account_id": str(account_id or "")[:120],
            "kind": str(kind or "task")[:40],
            "title": str(title or "短视频任务")[:120],
            "status": "queued",
            "progress": 0,
            "message": "任务已排队",
            "result": None,
            "error": "",
            "created_at": now,
            "updated_at": now,
            "sequence": 1,
            "events": [],
        }
        self._append_locked(
            job,
            "job.queued",
            {"progress": 0, "status": "queued", "message": "任务已排队"},
        )
        with self._lock:
            self._jobs[job_id] = job
            self._trim_locked()

        def report(progress: int, message: str) -> None:
            with self._lock:
                current = self._jobs.get(job_id)
                if not current or str(current.get("status")) in TERMINAL_STATUSES:
                    return
                current["progress"] = max(0, min(100, int(progress)))
                current["message"] = str(message or "")[:300]
                current["status"] = "running"
                current["updated_at"] = time.time()
                self._append_locked(
                    current,
                    "job.progress",
                    {
                        "progress": current["progress"],
                        "status": "running",
                        "message": current["message"],
                    },
                )

        def run() -> None:
            try:
                _run_job()
            finally:
                with self._lock:
                    self._active_total = max(0, self._active_total - 1)
                    remaining = max(0, self._active.get(owner_key, 0) - 1)
                    if remaining:
                        self._active[owner_key] = remaining
                    else:
                        self._active.pop(owner_key, None)

        def _run_job() -> None:
            with self._lock:
                current = self._jobs.get(job_id)
                if not current:
                    return
                current["status"] = "running"
                current["message"] = "任务正在处理"
                current["updated_at"] = time.time()
                self._append_locked(
                    current,
                    "job.started",
                    {"progress": 0, "status": "running", "message": current["message"]},
                )
            try:
                result = worker(report)
                with self._lock:
                    current = self._jobs.get(job_id)
                    if current:
                        current["status"] = "completed"
                        current["progress"] = 100
                        current["message"] = "任务完成"
                        current["result"] = result
                        current["updated_at"] = time.time()
                        self._append_locked(
                            current,
                            "job.completed",
                            {"progress": 100, "status": "completed", "message": "任务完成", "result": result},
                        )
            except Exception as exc:
                with self._lock:
                    current = self._jobs.get(job_id)
                    if current:
                        message = self._safe_error(exc)
                        current["status"] = "failed"
                        current["message"] = "任务失败"
                        current["error"] = message
                        current["updated_at"] = time.time()
                        self._append_locked(
                            current,
                            "job.failed",
                            {"progress": current["progress"], "status": "failed", "message": "任务失败", "error": message},
                        )

        threading.Thread(target=run, name=f"shortvideo-{job_id[:8]}", daemon=True).start()
        return self.public(job_id) or {}

    def get(self, job_id: str, owner: str = "", account_id: str = "") -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(str(job_id or ""))
            if not job:
                return None
            if owner and str(job.get("owner") or "") != str(owner):
                return None
            if account_id and str(job.get("account_id") or "") != str(account_id):
                return None
            return self.public_locked(job)

    def list(self, limit: int = 20, owner: str = "", account_id: str = "") -> list[dict[str, Any]]:
        with self._lock:
            items = [
                item
                for item in self._jobs.values()
                if (not owner or str(item.get("owner") or "") == str(owner))
                and (not account_id or str(item.get("account_id") or "") == str(account_id))
            ]
            items = items[-max(1, min(int(limit or 20), self._limit)):]
            return [self.public_locked(item) for item in reversed(items)]

    def events(self, job_id: str, owner: str = "", account_id: str = "", after: int = 0) -> list[dict[str, Any]]:
        with self._lock:
            job = self._jobs.get(str(job_id or ""))
            if not job:
                return []
            if owner and str(job.get("owner") or "") != str(owner):
                return []
            if account_id and str(job.get("account_id") or "") != str(account_id):
                return []
            return [dict(item) for item in job["events"] if int(item["sequence"]) > max(0, int(after or 0))]

    def stream(
        self,
        job_id: str,
        owner: str = "",
        account_id: str = "",
        after: int = 0,
        *,
        idle_timeout_seconds: float = 300.0,
    ):
        cursor = max(0, int(after or 0))
        idle_ticks = 0
        deadline = time.time() + max(10.0, float(idle_timeout_seconds))
        while time.time() < deadline:
            with self._lock:
                job = self._jobs.get(str(job_id or ""))
                if not job:
                    return
                if owner and str(job.get("owner") or "") != str(owner):
                    return
                if account_id and str(job.get("account_id") or "") != str(account_id):
                    return
                batch = [dict(item) for item in job["events"] if int(item["sequence"]) > cursor]
                status = str(job.get("status") or "")
            for item in batch:
                cursor = int(item["sequence"])
                yield (
                    f"id: {cursor}\n"
                    f"event: {item['event_type']}\n"
                    f"data: {json.dumps(item['payload'], ensure_ascii=False)}\n\n"
                )
            if status in TERMINAL_STATUSES and not batch:
                return
            if not batch:
                idle_ticks += 1
                if idle_ticks % 20 == 0:
                    yield ": keep-alive\n\n"
            else:
                idle_ticks = 0
            time.sleep(0.35)
        yield "event: job.timeout\ndata: {\"status\":\"running\",\"message\":\"事件流断开，可重新连接\"}\n\n"

    def public(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(str(job_id or ""))
            return self.public_locked(job) if job else None

    @staticmethod
    def public_locked(job: dict[str, Any]) -> dict[str, Any]:
        return {
            key: value
            for key, value in job.items()
            if key in {
                "id", "kind", "title", "status", "progress", "message", "result",
                "error", "created_at", "updated_at", "sequence",
            }
        }

    @staticmethod
    def _safe_error(exc: BaseException) -> str:
        value = getattr(exc, "detail", None)
        text = str(value if value not in (None, "") else exc or "任务失败。")
        text = re.sub(r"(?i)\b[A-Z]:\\[^\r\n]+", "本机文件", text)
        text = re.sub(r"(?i)(api[_ -]?key|token|secret)\s*[:=]\s*\S+", r"\1=***", text)
        return text[-1200:] or "任务失败。"

    def _append_locked(self, job: dict[str, Any], event_type: str, payload: dict[str, Any]) -> None:
        sequence = int(job.get("sequence") or 0) + 1
        job["sequence"] = sequence
        job["events"].append(
            {
                "sequence": sequence,
                "event_type": str(event_type),
                "payload": payload,
                "created_at": time.time(),
            }
        )
        if len(job["events"]) > MAX_EVENT_COUNT:
            del job["events"][:-MAX_EVENT_COUNT]

    def _trim_locked(self) -> None:
        while len(self._jobs) > self._limit:
            self._jobs.popitem(last=False)
