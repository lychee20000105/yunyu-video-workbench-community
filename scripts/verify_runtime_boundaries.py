from __future__ import annotations

import json
import gc
import tempfile
import time
from pathlib import Path

from yunyu_shortvideo_factory import runtime_monitor, tts
from yunyu_shortvideo_factory.agent_store import AgentStore
from yunyu_shortvideo_factory.production_runtime import ProductionRuntime


def wait_for_terminal(store: AgentStore, run_id: str, owner_id: str, account_id: str) -> dict:
    deadline = time.monotonic() + 5
    current = store.get_production_run(run_id, owner_id, account_id)
    while current["status"] not in {"completed", "failed", "cancelled"} and time.monotonic() < deadline:
        time.sleep(0.02)
        current = store.get_production_run(run_id, owner_id, account_id)
    assert current["status"] in {"completed", "failed", "cancelled"}, current
    return current


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="yunyu-boundary-") as raw_root:
        root = Path(raw_root)
        original_voice_dir = tts.VOICE_DIR
        tts.VOICE_DIR = root / "voice_profiles"
        tts.VOICE_DIR.mkdir()
        try:
            outside = root / "outside.wav"
            outside.write_bytes(b"outside-audio")
            profile_dir = tts.VOICE_DIR / "safe-profile"
            profile_dir.mkdir()
            (profile_dir / "manifest.json").write_text(
                json.dumps(
                    {
                        "name": "safe-profile",
                        "reference_audio": str(outside),
                        "source_audio": str(outside),
                    }
                ),
                encoding="utf-8",
            )
            assert tts._profile("../outside") is None
            assert tts._profile("C:\\outside") is None
            assert tts.voice_reference_path("safe-profile") is None
            listed = tts.list_voice_profiles()
            assert listed and listed[0]["reference_audio"] == "", listed

            store = AgentStore(root / "agent.db")
            runtime = ProductionRuntime(store)

            def exits(_run: dict, _emit) -> dict:
                raise SystemExit("model worker exited")

            failed_run = runtime.start_run("owner-a", "project-a", "audio", {}, exits, account_id="account-a")
            failed = wait_for_terminal(store, failed_run["id"], "owner-a", "account-a")
            assert failed["status"] == "failed", failed
            assert "model worker exited" in failed["error_text"], failed
            assert store.list_production_events(failed_run["id"], "owner-a", account_id="account-a")[-1]["event_type"] == "run.failed"

            def long_worker(_run: dict, emit) -> dict:
                emit("working", "Working")
                time.sleep(0.3)
                emit("working", "Working again")
                return {"ok": True}

            cancellable = runtime.start_run("owner-a", "project-a", "video", {}, long_worker, account_id="account-a")
            deadline = time.monotonic() + 2
            while store.get_production_run(cancellable["id"], "owner-a", "account-a")["status"] == "queued" and time.monotonic() < deadline:
                time.sleep(0.01)
            cancelled = runtime.cancel_run(cancellable["id"], "owner-a", "account-a")
            assert cancelled["status"] == "cancelled", cancelled
            final_cancelled = wait_for_terminal(store, cancellable["id"], "owner-a", "account-a")
            assert final_cancelled["status"] == "cancelled", final_cancelled
            deadline = time.monotonic() + 5
            while cancellable["id"] in runtime._threads and time.monotonic() < deadline:
                time.sleep(0.02)
            assert cancellable["id"] not in runtime._threads
            cancel_events = store.list_production_events(cancellable["id"], "owner-a", account_id="account-a")
            assert any(item["event_type"] == "run.cancelled" for item in cancel_events), cancel_events

            try:
                runtime_monitor.run_heavy_task("verify", "SystemExit", "local", {}, lambda: (_ for _ in ()).throw(SystemExit("monitor exited")))
            except SystemExit:
                pass
            else:
                raise AssertionError("runtime monitor swallowed SystemExit unexpectedly")
            assert runtime_monitor.snapshot()["jobs"][0]["status"] == "failed"
            del runtime, store
            gc.collect()
        finally:
            tts.VOICE_DIR = original_voice_dir

    print("Runtime boundary checks: PASS")


if __name__ == "__main__":
    main()
