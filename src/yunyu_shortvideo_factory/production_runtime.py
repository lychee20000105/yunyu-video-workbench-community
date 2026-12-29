from __future__ import annotations

import json
import os
import re
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

from .agent_store import AgentStore


TERMINAL_STATUSES = {"completed", "failed", "cancelled"}
DEFAULT_MAX_ACTIVE_RUNS = 2


class RuntimeBusyError(RuntimeError):
    """Raised when the server has reached its configured task concurrency."""


def _max_active_runs() -> int:
    try:
        value = int(os.getenv("YUNYU_MAX_PRODUCTION_RUNS", str(DEFAULT_MAX_ACTIVE_RUNS)))
    except ValueError:
        value = DEFAULT_MAX_ACTIVE_RUNS
    return max(1, min(value, 16))


Worker = Callable[[dict, Callable[[str, str, dict | None], None]], dict]


class ProductionRuntime:
    def __init__(self, store: AgentStore):
        self.store = store
        self._threads: dict[str, threading.Thread] = {}
        self._cancelled: set[str] = set()
        self._lock = threading.RLock()

    def start_run(
        self,
        owner_id: str,
        project_id: str,
        kind: str,
        payload: dict,
        worker: Worker,
        *,
        source_run_id: str = "",
        account_id: str = "",
        series_id: str = "",
    ) -> dict:
        run = self.store.create_production_run(owner_id, project_id, kind, payload, source_run_id, account_id, series_id)
        thread = threading.Thread(
            target=self._execute,
            args=(run["id"], owner_id, account_id, worker),
            name=f"yunyu-production-{run['id'][-8:]}",
            daemon=True,
        )
        with self._lock:
            active = sum(1 for item in self._threads.values() if item.is_alive())
            if active >= _max_active_runs():
                message = "服务器当前生产任务较多，请稍后重试。"
                self.store.append_production_event(
                    run["id"], owner_id, "run.failed", {"phase": "failed", "label": message}, account_id
                )
                self.store.update_production_run(
                    run["id"], owner_id, status="failed", phase="failed", error_text=message, account_id=account_id
                )
                raise RuntimeBusyError(message)
            self._threads[run["id"]] = thread
            try:
                thread.start()
            except Exception as exc:
                self._threads.pop(run["id"], None)
                message = "服务器无法启动生产任务，请稍后重试。"
                self.store.append_production_event(
                    run["id"], owner_id, "run.failed", {"phase": "failed", "label": message}, account_id
                )
                self.store.update_production_run(
                    run["id"], owner_id, status="failed", phase="failed", error_text=message, account_id=account_id
                )
                raise RuntimeBusyError(message) from exc
        return run

    def cancel_run(self, run_id: str, owner_id: str, account_id: str = "") -> dict:
        with self._lock:
            run = self.store.get_production_run(run_id, owner_id, account_id)
            if run["status"] in TERMINAL_STATUSES:
                return run
            self._cancelled.add(run_id)
            self.store.append_production_event(
                run_id,
                owner_id,
                "run.cancelled",
                {"phase": "cancelled", "label": "Production run cancelled"},
                account_id,
            )
            return self.store.update_production_run(
                run_id,
                owner_id,
                status="cancelled",
                phase="cancelled",
                error_text="Production run cancelled by user",
                account_id=account_id,
            )

    def _is_cancelled(self, run_id: str) -> bool:
        with self._lock:
            return run_id in self._cancelled

    def _execute(self, run_id: str, owner_id: str, account_id: str, worker: Worker) -> None:
        try:
            with self._lock:
                if run_id in self._cancelled:
                    return
                run = self.store.update_production_run(run_id, owner_id, status="running", phase="starting", account_id=account_id)
                if run_id in self._cancelled:
                    return
                self.store.append_production_event(
                    run_id,
                    owner_id,
                    "run.started",
                    {"kind": run["kind"], "phase": "starting", "label": "任务已开始"},
                    account_id,
                )

            def emit(phase: str, label: str, payload: dict | None = None) -> None:
                if self._is_cancelled(run_id):
                    raise RuntimeError("Production run cancelled by user")
                self.store.update_production_run(run_id, owner_id, phase=phase, account_id=account_id)
                self.store.append_production_event(
                    run_id,
                    owner_id,
                    "run.phase",
                    {"phase": phase, "label": label, **(payload or {})},
                    account_id,
                )

            result = worker(run, emit)
            with self._lock:
                if run_id in self._cancelled:
                    return
                self.store.update_production_run(
                    run_id,
                    owner_id,
                    phase="completed",
                    result=result,
                    error_text="",
                    account_id=account_id,
                )
                self.store.append_production_event(
                    run_id,
                    owner_id,
                    "run.completed",
                    {"phase": "completed", "label": "任务已完成", "result": result},
                    account_id,
                )
                self.store.update_production_run(run_id, owner_id, status="completed", phase="completed", account_id=account_id)
        except BaseException as exc:
            if self._is_cancelled(run_id):
                return
            message = _safe_error(exc)
            self.store.update_production_run(
                run_id,
                owner_id,
                phase="failed",
                error_text=message,
                account_id=account_id,
            )
            self.store.append_production_event(
                run_id,
                owner_id,
                "run.failed",
                {"phase": "failed", "label": "任务没有完成", "message": message},
                account_id,
            )
            self.store.update_production_run(run_id, owner_id, status="failed", phase="failed", account_id=account_id)
        finally:
            with self._lock:
                self._threads.pop(run_id, None)
                self._cancelled.discard(run_id)


def production_sse_stream(
    store: AgentStore,
    run_id: str,
    owner_id: str,
    *,
    after: int = 0,
    account_id: str = "",
) -> Iterator[str]:
    sequence = max(0, int(after))
    idle_ticks = 0
    while True:
        events = store.list_production_events(run_id, owner_id, sequence, account_id)
        for item in events:
            sequence = int(item["sequence"])
            payload = {
                "sequence": sequence,
                "run_id": run_id,
                "event_type": item["event_type"],
                "payload": item.get("payload") or {},
                "created_at": item.get("created_at") or "",
            }
            yield (
                f"id: {sequence}\n"
                f"event: {item['event_type']}\n"
                f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
            )
        run = store.get_production_run(run_id, owner_id, account_id)
        if run["status"] in TERMINAL_STATUSES and not events:
            break
        if events:
            idle_ticks = 0
        else:
            idle_ticks += 1
            if idle_ticks % 20 == 0:
                yield ": keep-alive\n\n"
        time.sleep(0.35)


def _safe_error(exc: BaseException) -> str:
    detail: Any = getattr(exc, "detail", None)
    message = str(detail if detail not in (None, "") else exc or "生产任务失败。")
    message = re.sub(r"(?i)\b[A-Z]:\\[^\r\n]+", "本机文件", message)
    message = re.sub(r"(?i)(api[_ -]?key|token|secret)\s*[:=]\s*\S+", r"\1=***", message)
    return message[-800:] or "生产任务失败。"
