from __future__ import annotations

import argparse
import os
import time
from uuid import uuid4

from .publishing import PublishingStore, publishing_db_path
from .publishing_adapters import get_adapter


def _preflight(store: PublishingStore, job: dict, worker_id: str) -> tuple[bool, str, str]:
    manual_reasons: list[str] = []
    worker = {"sub": worker_id, "username": worker_id, "publishing_role": "worker"}
    for target in job.get("targets", []):
        if not target.get("publishing_account_id"):
            return False, "目标账号不存在", ""
        try:
            account = store.get_account(
                str(target["publishing_account_id"]),
                str(job["operating_account_id"]),
                worker,
                False,
            )
        except ValueError as exc:
            return False, str(exc), ""
        adapter = get_adapter(target.get("platform", ""))
        if not adapter.capabilities().manual_supported:
            return False, f"{target.get('platform')} 当前没有可用发布通道", ""

        binding_mode = str(account.get("ip_binding_mode") or "none")
        bound_ip = str(account.get("bound_ip") or "")
        egress_ip = str(account.get("egress_ip") or "")
        if binding_mode == "unique" and (not egress_ip or egress_ip != bound_ip):
            return False, "严格 IP 绑定检测到出口未确认或已变化，任务已暂停。", "ip_binding_changed"
        if binding_mode == "none":
            store.record_job_event(
                job["id"],
                job["operating_account_id"],
                worker,
                False,
                "account.ip_unbound_risk",
                {"account_id": account["id"], "risk": "unbound"},
            )
            manual_reasons.append(f"{account['name']} 未绑定严格出口 IP")
        elif not egress_ip:
            manual_reasons.append(f"{account['name']} 尚未完成出口检测")

        login_status = str(account.get("login_status") or "unknown")
        if login_status != "logged_in":
            manual_reasons.append(
                f"{account['name']} 登录状态为 {login_status}，需要人工打开环境确认"
            )
            store.record_job_event(
                job["id"],
                job["operating_account_id"],
                worker,
                False,
                "account.login_check_required",
                {"account_id": account["id"], "status": login_status},
            )
    return True, "", "; ".join(dict.fromkeys(manual_reasons))


def process_once(store: PublishingStore | None = None, worker_id: str = "", limit: int = 10) -> dict:
    store = store or PublishingStore(publishing_db_path())
    worker_id = worker_id or f"worker-{uuid4().hex[:10]}"
    worker = {"sub": worker_id, "username": worker_id, "publishing_role": "worker"}
    store.heartbeat_worker(worker_id, "running")
    try:
        recovered = store.recover_stale_jobs(worker_id)
        claimed = store.claim_due_jobs(worker_id, limit)
        processed = []
        for job in claimed:
            store.heartbeat_worker(worker_id, "running", len(processed))
            ok, reason, manual_reason = _preflight(store, job, worker_id)
            if ok:
                result = store.prepare_manual_job(job, worker_id)
                if manual_reason:
                    store.record_job_event(
                        result["id"], result["operating_account_id"], worker,
                        False, "job.manual_preflight_required", {"reason": manual_reason},
                    )
                processed.append(result)
            else:
                if reason.endswith("任务已暂停。"):
                    processed.append(store.set_job_status(job["id"], "paused", job["operating_account_id"], worker, False, reason))
                    store.record_job_event(job["id"], job["operating_account_id"], worker, False, "job.preflight_blocked", {"reason": reason})
                else:
                    processed.append(store.set_job_status(job["id"], "failed", job["operating_account_id"], {"sub": worker_id}, True, reason))
        store.heartbeat_worker(worker_id, "idle", len(claimed))
    except Exception as exc:
        store.heartbeat_worker(worker_id, "error", len(locals().get("claimed", [])), str(exc))
        raise
    return {
        "worker_id": worker_id,
        "recovered": recovered,
        "claimed": len(claimed),
        "processed": processed,
    }


def run_forever(interval: float = 5.0, limit: int = 10) -> None:
    worker_id = os.getenv("YUNYU_PUBLISHING_WORKER_ID", "").strip() or f"worker-{uuid4().hex[:10]}"
    while True:
        try:
            process_once(worker_id=worker_id, limit=limit)
        except Exception as exc:
            try:
                PublishingStore(publishing_db_path()).heartbeat_worker(worker_id, "error", error=str(exc))
            except Exception:
                pass
        time.sleep(max(0.5, interval))


def main() -> None:
    parser = argparse.ArgumentParser(description="云屿发布排期 Worker")
    parser.add_argument("--once", action="store_true", help="只执行一轮")
    parser.add_argument("--interval", type=float, default=5.0)
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()
    if args.once:
        print(process_once(limit=args.limit))
        return
    run_forever(args.interval, args.limit)


if __name__ == "__main__":
    main()
