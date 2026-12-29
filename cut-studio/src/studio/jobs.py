"""Cooperative background jobs with replayable Server-Sent Events."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import AsyncIterator, Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
import json
import re
from threading import Condition
from typing import Any, Literal
from uuid import uuid4


JobStatus = Literal["queued", "running", "paused", "succeeded", "failed", "cancelled"]
TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled"})
_HEARTBEAT = b": heartbeat\n\n"
_TRANSCODER_ERROR = re.compile(r"^(?:ffmpeg|ffprobe) 退出码 (-?\d+)[：:]?(.*)$", re.I | re.S)
_CREDENTIAL = re.compile(
    r"\b(?:Bearer|Basic)\s+[^\s,;]+|\b(?:api[-_ ]?key|authorization|password|secret|token)"
    r"['\"]?\s*[:=]\s*(?:(?:Bearer|Basic)\s+)?(?:['\"][^'\"]*['\"]|[^\s,;]+)",
    re.I,
)
_URL = re.compile(r"\b(?:https?|wss?)://[^\s<>]+", re.I)


class JobUnavailable(RuntimeError):
    """The service cannot accept a new job."""


class JobFailure(RuntimeError):
    """A job failure whose message was explicitly prepared for API clients."""


class JobCancelled(Exception):
    """Raised at a task checkpoint after a cooperative cancellation request."""


def _safe_error(error: BaseException) -> str:
    if isinstance(error, JobFailure):
        return _CREDENTIAL.sub("[已隐藏]", _URL.sub("[地址已隐藏]", str(error)))[:1600]
    if isinstance(error, FileNotFoundError):
        return "任务所需的文件不存在或离线。"
    text = str(error) if isinstance(error, RuntimeError) else ""
    match = _TRANSCODER_ERROR.fullmatch(text)
    if match:
        code, detail = match.groups()
        detail = _CREDENTIAL.sub("[已隐藏]", _URL.sub("[地址已隐藏]", detail.strip()))
        return f"媒体处理退出码 {code}。{detail[-1200:]}"
    return "后台任务执行失败。"


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _sse(sequence: int, event: str, data: str) -> bytes:
    return f"id: {sequence}\nevent: {event}\ndata: {data}\n\n".encode("utf-8")


@dataclass(eq=False)
class _Job:
    id: str
    kind: str
    task: Callable[[JobContext], Any] | None
    events: deque[tuple[int, bytes]]
    status: JobStatus = "queued"
    progress: str = "{}"
    result: str = "null"
    error: str | None = None
    sequence: int = 0
    started: bool = False
    holds_slot: bool = False
    cancel_requested: bool = False
    waiters: set[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = field(default_factory=set)

    def snapshot(self) -> dict[str, Any]:
        return {
            "id": self.id, "kind": self.kind, "status": self.status,
            "progress": json.loads(self.progress), "result": json.loads(self.result),
            "error": self.error, "event_id": self.sequence,
        }


class JobContext:
    def __init__(self, manager: JobManager, job: _Job):
        self._manager = manager
        self._job = job

    @property
    def job_id(self) -> str:
        return self._job.id

    def progress(self, value: dict[str, Any]) -> None:
        """Publish a JSON object as the latest progress snapshot."""
        self._manager._progress(self._job, value)

    def checkpoint(self) -> None:
        """Honor a pause or cancellation before the next unit of work."""
        self._manager._checkpoint(self._job)


class JobManager:
    """Run bounded jobs with in-memory status and resumable progress events."""

    def __init__(
        self,
        *,
        max_workers: int = 2,
        max_pending: int = 64,
        max_finished: int = 128,
        event_history: int = 128,
        heartbeat_seconds: float = 15.0,
    ):
        if not 1 <= max_workers <= max_pending or min(max_finished, event_history, heartbeat_seconds) <= 0:
            raise ValueError("后台任务容量和心跳间隔必须为正数。")
        self._max_workers = max_workers
        self._max_pending = max_pending
        self._max_finished = max_finished
        self._event_history = event_history
        self._heartbeat_seconds = heartbeat_seconds
        self._condition = Condition()
        self._jobs: dict[str, _Job] = {}
        self._ready: deque[_Job] = deque()
        self._finished: deque[str] = deque()
        self._scan_owner: _Job | None = None
        self._render_owner: _Job | None = None
        self._running = 0
        self._pending = 0
        self._storage_operations = 0
        self._maintaining_storage = False
        self._closed = False
        # Parked threads hold no execution slot. The separate capacity caps
        # parked and pending work even when several tasks suspend together.
        self._pool = ThreadPoolExecutor(max_workers=max_pending, thread_name_prefix="studio-job")

    def _record(self, job: _Job, event: str) -> None:
        job.sequence += 1
        job.events.append((job.sequence, _sse(job.sequence, event, _json(job.snapshot()))))
        waiters = tuple(job.waiters)
        job.waiters.clear()
        for loop, flag in waiters:
            try:
                loop.call_soon_threadsafe(flag.set)
            except RuntimeError:
                # A disconnected stream can close its event loop just as a job publishes.
                continue

    def _status(self, job: _Job, status: JobStatus) -> None:
        job.status = status
        self._record(job, "status")
        self._condition.notify_all()

    def _dispatch(self) -> None:
        while not self._closed and self._ready and self._running < self._max_workers:
            # A parked scanner can still own AssetLibrary's lock. Admit its
            # continuation before any other scanner, without starving other work.
            # A parked export owns the encoder until it resumes or is cancelled.
            owners = {"scan": self._scan_owner, "render": self._render_owner}
            job = next((candidate for candidate in self._ready
                        if owners.get(candidate.kind) in (None,candidate)), None)
            if job is None:
                return
            self._ready.remove(job)
            if job.kind == "scan":
                self._scan_owner = job
            if job.kind == "render":
                self._render_owner = job
            self._running += 1
            job.holds_slot = True
            self._status(job, "running")
            if not job.started:
                job.started = True
                self._pool.submit(self._run, job)

    def _release(self, job: _Job) -> None:
        if job.holds_slot:
            job.holds_slot = False
            self._running -= 1

    def _finish(self, job: _Job, status: JobStatus) -> None:
        if job is self._scan_owner:
            self._scan_owner = None
        if job is self._render_owner:
            self._render_owner = None
        job.task = None
        self._pending -= 1
        self._release(job)
        self._status(job, status)
        self._finished.append(job.id)
        while len(self._finished) > self._max_finished:
            self._jobs.pop(self._finished.popleft())
        self._dispatch()

    def has_active(self) -> bool:
        with self._condition:
            return self._pending > 0

    @contextmanager
    def storage_operation(self) -> Iterator[None]:
        """Keep the cache available for an inline request through its response."""
        with self._condition:
            if self._maintaining_storage:
                raise JobUnavailable("正在清理存储，请稍后再试。")
            self._storage_operations += 1
        try:
            yield
        finally:
            with self._condition:
                self._storage_operations -= 1

    @contextmanager
    def storage_maintenance(self) -> Iterator[bool]:
        """Reserve cache maintenance only while storage is idle."""
        with self._condition:
            available = not (self.has_active() or self._storage_operations or self._maintaining_storage)
            if available:
                self._maintaining_storage = True
        try:
            yield available
        finally:
            if available:
                with self._condition:
                    self._maintaining_storage = False

    def create(self, kind: str, task: Callable[[JobContext], Any], *, paused: bool = False) -> str:
        """Submit a callable, or hold it without allocating a worker until resumed."""
        if not callable(task) or not isinstance(kind, str) or not 1 <= len(kind) <= 80:
            raise ValueError("任务必须有有效类型和可调用对象。")
        with self._condition:
            if self._maintaining_storage:
                raise JobUnavailable("正在清理存储，请稍后再试。")
            if self._closed or self._pending >= self._max_pending:
                raise JobUnavailable("后台任务服务暂时无法接收新任务。")
            from contextvars import copy_context
            context = copy_context()
            job = _Job(uuid4().hex, kind, lambda ctx:context.run(task,ctx), deque(maxlen=self._event_history))
            self._jobs[job.id] = job
            self._pending += 1
            self._status(job, "paused" if paused else "queued")
            if not paused:
                if kind in {"talking_head", "proxy", "change_source"}:
                    self._ready.appendleft(job)
                else:
                    self._ready.append(job)
                self._dispatch()
            return job.id

    def get(self, job_id: str) -> dict[str, Any]:
        with self._condition:
            return self._jobs[job_id].snapshot()

    def pause(self, job_id: str) -> dict[str, Any]:
        with self._condition:
            job = self._jobs[job_id]
            if not job.cancel_requested and job.status in {"queued", "running"}:
                if job.status == "queued":
                    self._ready.remove(job)
                self._status(job, "paused")
            return job.snapshot()

    def resume(self, job_id: str) -> dict[str, Any]:
        with self._condition:
            job = self._jobs[job_id]
            if not job.cancel_requested and job.status == "paused":
                if job.holds_slot:
                    self._status(job, "running")
                else:
                    self._status(job, "queued")
                    self._ready.append(job)
                    self._dispatch()
            return job.snapshot()

    def _cancel(self, job: _Job) -> None:
        if job.status in TERMINAL_STATUSES or job.cancel_requested:
            return
        job.cancel_requested = True
        if job.status == "queued":
            self._ready.remove(job)
        if not job.started:
            self._finish(job, "cancelled")
        else:
            self._condition.notify_all()

    def cancel(self, job_id: str) -> dict[str, Any]:
        with self._condition:
            job = self._jobs[job_id]
            self._cancel(job)
            return job.snapshot()

    def _checkpoint(self, job: _Job) -> None:
        with self._condition:
            if job.status == "paused" and job.holds_slot:
                self._release(job)
                self._dispatch()
            self._condition.wait_for(lambda: job.cancel_requested or job.holds_slot)
            if job.cancel_requested:
                raise JobCancelled()

    def _progress(self, job: _Job, value: dict[str, Any]) -> None:
        if not isinstance(value, dict):
            raise TypeError("任务进度必须是 JSON 对象。")
        value = dict(value)
        done = value.get("completed", value.get("current"))
        total = value.get("total")
        if isinstance(done, (int, float)) and isinstance(total, (int, float)) and total > 0:
            value.setdefault("percent", min(100, max(0, done * 100 / total)))
        elif isinstance(value.get("progress"), (float, int)):
            amount = value["progress"]
            value.setdefault("percent", min(100, max(0, amount * 100 if amount <= 1 else amount)))
        encoded = _json(value)
        with self._condition:
            if not job.cancel_requested and job.status not in TERMINAL_STATUSES and job.progress != encoded:
                job.progress = encoded
                self._record(job, "progress")

    def _run(self, job: _Job) -> None:
        task = job.task
        assert task is not None
        context = JobContext(self, job)
        try:
            context.checkpoint()
            result = _json(task(context))
        except JobCancelled:
            with self._condition:
                self._finish(job, "cancelled")
        except BaseException as error:
            with self._condition:
                if job.cancel_requested:
                    self._finish(job, "cancelled")
                else:
                    job.error = _safe_error(error)
                    self._finish(job, "failed")
        else:
            with self._condition:
                if job.cancel_requested:
                    self._finish(job, "cancelled")
                else:
                    job.result = result
                    self._finish(job, "succeeded")

    def stream(self, job_id: str, since: int = 0) -> AsyncIterator[bytes]:
        """Yield retained events strictly after `since`, then follow updates to completion."""
        if since < 0:
            raise ValueError("事件续传位置不能为负数。")
        with self._condition:
            job = self._jobs[job_id]
        return self._stream(job, since)

    async def _stream(self, job: _Job, since: int) -> AsyncIterator[bytes]:
        loop = asyncio.get_running_loop()
        cursor = since
        while True:
            waiter = None
            with self._condition:
                oldest = job.events[0][0]
                gap = oldest - 1 if cursor < oldest - 1 else None
                batch = [(sequence, frame) for sequence, frame in job.events if sequence > cursor]
                terminal = job.status in TERMINAL_STATUSES
                if not batch and not terminal:
                    flag = asyncio.Event()
                    waiter = (loop, flag)
                    job.waiters.add(waiter)
            if gap is not None:
                data = _json({"since": cursor, "oldest_event_id": oldest})
                yield _sse(gap, "gap", data)
            for cursor, frame in batch:
                yield frame
            if terminal:
                return
            if waiter is not None:
                heartbeat = False
                try:
                    await asyncio.wait_for(waiter[1].wait(), timeout=self._heartbeat_seconds)
                except TimeoutError:
                    heartbeat = True
                finally:
                    with self._condition:
                        job.waiters.discard(waiter)
                if heartbeat:
                    yield _HEARTBEAT

    def shutdown(self, *, wait: bool = True) -> None:
        """Cancel accepted work, wake paused tasks and shut down the executor."""
        with self._condition:
            if not self._closed:
                self._closed = True
                for job in tuple(self._jobs.values()):
                    self._cancel(job)
        self._pool.shutdown(wait=wait)
