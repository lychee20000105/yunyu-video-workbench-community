from __future__ import annotations

import os
import socket
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, TypeVar


T = TypeVar("T")

STARTED_AT = time.time()
HEAVY_TASK_LOCK = threading.Lock()
STATE_LOCK = threading.Lock()
MAX_JOB_HISTORY = 100
ONLINE_SECONDS = 45


@dataclass
class ClientRecord:
    key: str
    host: str
    user_agent: str
    username: str = ""
    display_name: str = ""
    first_seen: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    request_count: int = 0
    last_path: str = ""


@dataclass
class JobRecord:
    id: str
    kind: str
    label: str
    status: str
    client: str
    username: str = ""
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    ended_at: float | None = None
    error: str = ""
    summary: str = ""
    thread_name: str = ""


CLIENTS: dict[str, ClientRecord] = {}
JOBS: list[JobRecord] = []
UPDATE_PENDING = False
UPDATE_REQUESTED_AT: float | None = None
UPDATE_REASON = ""
UPDATE_TARGET_VERSION = ""
RESTART_THREAD_STARTED = False


def record_client(host: str, user_agent: str, path: str, user: dict | None = None) -> None:
    host = (host or "unknown").strip()
    user_agent = (user_agent or "unknown").strip()
    key = f"{host}|{user_agent[:80]}"
    user = user or {}
    now = time.time()
    with STATE_LOCK:
        record = CLIENTS.get(key)
        if not record:
            record = ClientRecord(key=key, host=host, user_agent=user_agent[:180], first_seen=now)
            CLIENTS[key] = record
        record.last_seen = now
        record.request_count += 1
        record.last_path = path[:160]
        record.username = str(user.get("username") or record.username or "")
        record.display_name = str(user.get("display_name") or record.display_name or "")


def run_heavy_task(
    kind: str,
    label: str,
    client: str,
    user: dict | None,
    work: Callable[[], T],
    summarize: Callable[[T], str] | None = None,
) -> T:
    job = JobRecord(
        id=uuid.uuid4().hex[:10],
        kind=kind,
        label=label,
        status="queued",
        client=client or "unknown",
        username=str((user or {}).get("display_name") or (user or {}).get("username") or ""),
        thread_name=threading.current_thread().name,
    )
    with STATE_LOCK:
        JOBS.insert(0, job)
        del JOBS[MAX_JOB_HISTORY:]

    try:
        with HEAVY_TASK_LOCK:
            with STATE_LOCK:
                job.status = "running"
                job.started_at = time.time()
                job.thread_name = threading.current_thread().name
            result = work()
            with STATE_LOCK:
                job.status = "completed"
                job.ended_at = time.time()
                if summarize:
                    job.summary = str(summarize(result) or "")[:240]
            return result
    except BaseException as exc:
        with STATE_LOCK:
            job.status = "failed"
            job.ended_at = time.time()
            job.error = str(exc)[-500:]
        raise


def has_active_jobs() -> bool:
    with STATE_LOCK:
        return any(item.status in {"queued", "running"} for item in JOBS)


def request_restart_when_idle(target_version: str = "", reason: str = "") -> dict[str, Any]:
    global RESTART_THREAD_STARTED
    global UPDATE_PENDING
    global UPDATE_REASON
    global UPDATE_REQUESTED_AT
    global UPDATE_TARGET_VERSION

    with STATE_LOCK:
        UPDATE_PENDING = True
        UPDATE_REQUESTED_AT = time.time()
        UPDATE_REASON = reason or "检测到项目文件已更新，等待当前任务结束后自动重启。"
        UPDATE_TARGET_VERSION = target_version
        busy = any(item.status in {"queued", "running"} for item in JOBS)
        if not RESTART_THREAD_STARTED:
            RESTART_THREAD_STARTED = True
            thread = threading.Thread(target=_restart_process_when_idle, name="yunyu-update-restart", daemon=True)
            thread.start()
    return {
        "pending": True,
        "busy": busy,
        "target_version": target_version,
        "message": "已有任务正在运行，更新将在任务结束后自动生效。" if busy else "服务即将重启并应用更新。",
    }


def update_state() -> dict[str, Any]:
    with STATE_LOCK:
        running = sum(1 for item in JOBS if item.status == "running")
        queued = sum(1 for item in JOBS if item.status == "queued")
        return {
            "pending": UPDATE_PENDING,
            "requested_at": UPDATE_REQUESTED_AT,
            "target_version": UPDATE_TARGET_VERSION,
            "reason": UPDATE_REASON,
            "busy": running > 0 or queued > 0,
            "running": running,
            "queued": queued,
        }


def _restart_process_when_idle() -> None:
    while True:
        time.sleep(1.0)
        if has_active_jobs():
            continue
        time.sleep(1.5)
        os._exit(3)


def snapshot() -> dict[str, Any]:
    now = time.time()
    with STATE_LOCK:
        clients = [
            {
                "host": item.host,
                "user_agent": item.user_agent,
                "username": item.username,
                "display_name": item.display_name,
                "request_count": item.request_count,
                "last_path": item.last_path,
                "last_seen": item.last_seen,
                "last_seen_seconds": round(now - item.last_seen, 1),
                "online": now - item.last_seen <= ONLINE_SECONDS,
            }
            for item in CLIENTS.values()
        ]
        jobs = [
            {
                "id": item.id,
                "kind": item.kind,
                "label": item.label,
                "status": item.status,
                "client": item.client,
                "username": item.username,
                "created_at": item.created_at,
                "started_at": item.started_at,
                "ended_at": item.ended_at,
                "queued_seconds": round(((item.started_at or now) - item.created_at), 1),
                "running_seconds": round((now - item.started_at), 1) if item.status == "running" and item.started_at else 0,
                "duration_seconds": round(((item.ended_at or now) - (item.started_at or item.created_at)), 1),
                "error": item.error,
                "summary": item.summary,
                "thread_name": item.thread_name,
            }
            for item in JOBS
        ]
    clients.sort(key=lambda item: item["last_seen"], reverse=True)
    threads = [
        {
            "name": thread.name,
            "ident": thread.ident,
            "daemon": thread.daemon,
            "alive": thread.is_alive(),
        }
        for thread in threading.enumerate()
    ]
    running_jobs = [item for item in jobs if item["status"] == "running"]
    queued_jobs = [item for item in jobs if item["status"] == "queued"]
    return {
        "process": {
            "pid": os.getpid(),
            "hostname": socket.gethostname(),
            "uptime_seconds": round(now - STARTED_AT, 1),
            "started_at": STARTED_AT,
        },
        "clients": clients,
        "online_clients": sum(1 for item in clients if item["online"]),
        "jobs": jobs,
        "running_jobs": running_jobs,
        "queued_jobs": queued_jobs,
        "queue": {
            "max_parallel": 1,
            "running": len(running_jobs),
            "queued": len(queued_jobs),
            "recent_total": len(jobs),
        },
        "update": update_state(),
        "threads": threads,
        "thread_count": len(threads),
    }
