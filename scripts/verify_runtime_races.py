"""Regression checks for cancel-versus-completion races."""

from __future__ import annotations

import tempfile
import threading
import time
from pathlib import Path

from yunyu_shortvideo_factory.agent_runtime import AgentRuntime
from yunyu_shortvideo_factory.agent_store import AgentStore
from yunyu_shortvideo_factory.production_runtime import ProductionRuntime


OWNER_ID = "race-owner"


def ready_account(store: AgentStore) -> str:
    account = store.create_account(OWNER_ID, {"project_id": "yunyu", "name": "Race test account"})
    sections = {
        "identity": ("business", "offer"),
        "positioning": ("positioning", "style"),
        "audience": ("audience", "conversion_path"),
        "history": ("history", "baseline"),
        "benchmarks": ("benchmarks", "constraints"),
    }
    for index, (section, fields) in enumerate(sections.items(), start=1):
        account = store.save_account_intake(
            account["id"],
            OWNER_ID,
            {"payload": {section: {field: f"race-{index}-{field}" for field in fields}}},
        )
    assert account["status"] == "completed", account
    return str(account["id"])


def wait_for(predicate, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("condition did not become true before timeout")


def test_agent_completion_wins_over_late_cancel(root: Path) -> None:
    store = AgentStore(root / "agent.db")
    account_id = ready_account(store)
    runtime = AgentRuntime(store)

    def stream_model(action, message, history, context, stream_info, preferences=None):
        stream_info["supported"] = True
        yield "fixed agent result"

    runtime._stream_model = stream_model
    runtime._finalize_workflow = lambda *args: {}
    runtime._capture_memory = lambda *args: None

    artifact_entered = threading.Event()
    release_artifact = threading.Event()
    original_create_artifact = store.create_artifact

    def blocked_create_artifact(*args, **kwargs):
        artifact_entered.set()
        assert release_artifact.wait(5), "agent artifact commit did not release"
        return original_create_artifact(*args, **kwargs)

    store.create_artifact = blocked_create_artifact
    started = runtime.start_run(
        OWNER_ID,
        "",
        "write a short result",
        action="chat",
        account_id=account_id,
    )
    run_id = str(started["id"])
    assert artifact_entered.wait(5), "agent did not reach final artifact commit"

    cancel_result = []
    cancel_finished = threading.Event()

    def cancel_late():
        cancel_result.append(runtime.cancel_run(run_id, OWNER_ID, account_id))
        cancel_finished.set()

    cancel_thread = threading.Thread(target=cancel_late, name="race-agent-cancel")
    cancel_thread.start()
    assert not cancel_finished.wait(0.15), "agent cancel bypassed final commit lock"

    release_artifact.set()
    wait_for(lambda: store.get_run(run_id, OWNER_ID, account_id)["status"] in {"completed", "failed", "cancelled"})
    cancel_thread.join(5)
    assert not cancel_thread.is_alive(), "agent cancel thread did not finish"

    run = store.get_run(run_id, OWNER_ID, account_id)
    assert run["status"] == "completed", run
    assert not run["cancel_requested"], run
    events = store.list_events(run_id, OWNER_ID, account_id=account_id)
    assert [item["type"] for item in events].count("run.completed") == 1, events
    assert "run.cancelled" not in [item["type"] for item in events], events
    assert cancel_result and cancel_result[0]["status"] == "completed", cancel_result


def test_production_completion_wins_over_late_cancel(root: Path) -> None:
    store = AgentStore(root / "production.db")
    account_id = ready_account(store)
    runtime = ProductionRuntime(store)

    completion_entered = threading.Event()
    release_completion = threading.Event()
    original_update = store.update_production_run

    def blocked_update(run_id, owner_id, **kwargs):
        if kwargs.get("phase") == "completed" and kwargs.get("status") is None:
            completion_entered.set()
            assert release_completion.wait(5), "production completion did not release"
        return original_update(run_id, owner_id, **kwargs)

    store.update_production_run = blocked_update
    started = runtime.start_run(
        OWNER_ID,
        "yunyu",
        "audio",
        {"text": "fixed production result"},
        lambda run, emit: {"ok": True},
        account_id=account_id,
    )
    run_id = str(started["id"])
    assert completion_entered.wait(5), "production did not reach final completion commit"

    cancel_result = []
    cancel_finished = threading.Event()

    def cancel_late():
        cancel_result.append(runtime.cancel_run(run_id, OWNER_ID, account_id))
        cancel_finished.set()

    cancel_thread = threading.Thread(target=cancel_late, name="race-production-cancel")
    cancel_thread.start()
    assert not cancel_finished.wait(0.15), "production cancel bypassed final commit lock"

    release_completion.set()
    wait_for(lambda: store.get_production_run(run_id, OWNER_ID, account_id)["status"] in {"completed", "failed", "cancelled"})
    cancel_thread.join(5)
    assert not cancel_thread.is_alive(), "production cancel thread did not finish"

    run = store.get_production_run(run_id, OWNER_ID, account_id)
    assert run["status"] == "completed", run
    events = store.list_production_events(run_id, OWNER_ID, account_id=account_id)
    event_types = [item["event_type"] for item in events]
    assert event_types.count("run.completed") == 1, events
    assert "run.cancelled" not in event_types, events
    assert cancel_result and cancel_result[0]["status"] == "completed", cancel_result


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="yunyu-runtime-races-") as temp_dir:
        root = Path(temp_dir)
        test_agent_completion_wins_over_late_cancel(root)
        test_production_completion_wins_over_late_cancel(root)
    print("runtime race checks passed")


if __name__ == "__main__":
    main()
