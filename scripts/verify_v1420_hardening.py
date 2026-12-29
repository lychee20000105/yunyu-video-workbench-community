from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import yunyu_shortvideo_factory.agent_store as agent_store_module
from yunyu_shortvideo_factory.agent_runtime import MAX_AGENT_OUTPUT_CHARS, AgentRuntime
from yunyu_shortvideo_factory.agent_store import OBSIDIAN_INCLUDED_PREFIXES, AgentStore
from yunyu_shortvideo_factory.desktop_update import desktop_client_version, find_latest_installer
from yunyu_shortvideo_factory.security import SAFE_METHODS


os.environ.setdefault("YUNYU_PUBLIC_MODE", "1")
os.environ.setdefault("YUNYU_ADMIN_USERNAME", "admin")
os.environ.setdefault("YUNYU_ADMIN_PASSWORD", "Verify-v1420-hardening-2026")
os.environ.setdefault("YUNYU_SESSION_SECRET", "verify-v1420-hardening-session-secret-32")
os.environ.setdefault("YUNYU_SESSION_COOKIE_SECURE", "0")


class OversizeRuntime(AgentRuntime):
    def _stream_model(self, action, message, history, context, stream_info, preferences=None):
        stream_info["supported"] = True
        yield "x" * (MAX_AGENT_OUTPUT_CHARS + 1)


def wait_for_terminal(store: AgentStore, run_id: str, owner_id: str, account_id: str) -> dict:
    deadline = time.time() + 10
    while time.time() < deadline:
        run = store.get_run(run_id, owner_id, account_id)
        if run["status"] in {"completed", "failed", "cancelled"}:
            return run
        time.sleep(0.02)
    raise AssertionError("oversized agent run did not finish")


def ready_account(store: AgentStore) -> str:
    account = store.create_account("owner", {"project_id": "yunyu", "name": "Hardening account", "platform": "douyin"})
    sections = {
        "identity": {"business": "local photography", "offer": "event coverage"},
        "positioning": {"positioning": "warm local stories", "style": "plain spoken"},
        "audience": {"audience": "local families", "conversion_path": "comment to consult"},
        "history": {"history": "new account", "baseline": "no baseline yet"},
        "benchmarks": {"benchmarks": "licensed references", "constraints": "small team"},
    }
    for section, payload in sections.items():
        account = store.save_account_intake(account["id"], "owner", {"payload": {section: payload}})
    return account["id"]


def verify_agent_output_limit(root: Path) -> None:
    store = AgentStore(root / "agent.db")
    account_id = ready_account(store)
    thread = store.create_thread("owner", "Hardening test", "yunyu", account_id)
    runtime = OversizeRuntime(store)
    started = runtime.start_run("owner", thread["id"], "write a short draft", action="write", account_id=account_id)
    run = wait_for_terminal(store, started["id"], "owner", account_id)
    assert run["status"] == "failed", run
    events = store.list_events(started["id"], "owner", account_id=account_id)
    assert any(event["type"] == "run.failed" for event in events)
    assert not any(event["type"] == "artifact.created" for event in events)
    assert not store.list_artifacts("owner", thread["id"], account_id)


def verify_obsidian_prefix_boundary(root: Path) -> None:
    store = AgentStore(root / "obsidian.db")
    vault = root / "vault"
    allowed = vault / OBSIDIAN_INCLUDED_PREFIXES[0]
    lookalike = vault / f"{OBSIDIAN_INCLUDED_PREFIXES[0]}_private_backup"
    allowed.mkdir(parents=True)
    lookalike.mkdir(parents=True)
    (allowed / "allowed.md").write_text("# Allowed knowledge\npublic business context", encoding="utf-8")
    (lookalike / "private.md").write_text("# Private backup\nshould never be indexed", encoding="utf-8")
    status = store.sync_obsidian(vault)
    assert status["document_count"] == 1, status
    assert not store.search_knowledge("private backup")
    assert (allowed / "allowed.md").read_text(encoding="utf-8").startswith("# Allowed")


def verify_obsidian_resource_and_stale_index_boundaries(root: Path) -> None:
    store = AgentStore(root / "obsidian-limits.db")
    vault = root / "bounded-vault"
    allowed = vault / OBSIDIAN_INCLUDED_PREFIXES[0]
    allowed.mkdir(parents=True)
    stable = allowed / "stable.md"
    retained = allowed / "retained.md"
    stable.write_text("# Stable\npublic business context", encoding="utf-8")
    retained.write_text("# Retained\nsecond public context", encoding="utf-8")
    assert store.sync_obsidian(vault)["document_count"] == 2

    # A limited rescan must not mistake documents past its cap for deletions.
    original_document_limit = agent_store_module.MAX_OBSIDIAN_DOCUMENTS
    try:
        agent_store_module.MAX_OBSIDIAN_DOCUMENTS = 1
        assert store.sync_obsidian(vault)["document_count"] == 2
    finally:
        agent_store_module.MAX_OBSIDIAN_DOCUMENTS = original_document_limit

    # A previously indexed path must disappear when it becomes sensitive.
    stable.write_text("# Secret\napi_key=0123456789abcdef", encoding="utf-8")
    store.sync_obsidian(vault)
    assert not store.search_knowledge("Stable")
    assert store.search_knowledge("second public")

    # Size checks happen before decoding and before the SQLite write.
    oversized = allowed / "oversized.md"
    oversized.write_bytes(b"x" * (agent_store_module.MAX_OBSIDIAN_DOCUMENT_BYTES + 1))
    status = store.sync_obsidian(vault)
    assert status["document_count"] == 1
    assert not store.search_knowledge("xxxxx")

    # Sensitive patterns beyond a short prefix must still be detected.
    delayed_secret = allowed / "delayed-secret.md"
    delayed_secret.write_text("safe line\n" * 10_000 + "access_token=0123456789abcdef", encoding="utf-8")
    status = store.sync_obsidian(vault)
    assert status["document_count"] == 1
    assert not store.search_knowledge("access token")

    # Historical databases may predate sync limits; search must not load them.
    with store._lock, store._connect() as conn:
        conn.execute(
            """INSERT INTO knowledge_documents(id, relative_path, category, title, content, content_hash, source_mtime, indexed_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?)""",
            ("legacy-oversized", "01/legacy.md", "01", "Legacy", "legacy searchable " * 100_000, "legacy", 0, "now"),
        )
    assert not store.search_knowledge("legacy searchable")

    linked = allowed / "linked.md"
    external = root / "external.md"
    external.write_text("# External\nnever index", encoding="utf-8")
    try:
        os.symlink(external, linked)
    except (OSError, NotImplementedError):
        linked = None
    if linked is not None:
        status = store.sync_obsidian(vault)
        assert status["document_count"] == 1
        assert not store.search_knowledge("External")


def verify_installer_boundaries(root: Path) -> None:
    dist = root / "desktop-client"
    dist.mkdir(parents=True)
    old = dist / "Yunyu Setup 0.0.1.exe"
    current = dist / f"Yunyu Setup {desktop_client_version()}.exe"
    old.write_bytes(b"old")
    current.write_bytes(b"current")
    decoy = dist / "unrelated-newer.exe"
    decoy.write_bytes(b"decoy")
    os.utime(old, (1, 1))
    os.utime(current, (2, 2))
    os.utime(decoy, (3, 3))
    assert find_latest_installer(dist) == current

    link = dist / "Yunyu Setup link.exe"
    try:
        os.symlink(current, link)
    except (OSError, NotImplementedError):
        link = None
    if link is not None:
        assert find_latest_installer(dist) == current

    import yunyu_shortvideo_factory.app as app_module

    client = TestClient(app_module.app)
    with patch.object(app_module, "DESKTOP_DIST_DIR", dist.resolve()), patch.object(
        app_module, "find_latest_installer", return_value=current
    ):
        assert client.get(f"/api/desktop-client/download/{old.name}").status_code == 404
        response = client.get(f"/api/desktop-client/download/{current.name}")
        assert response.status_code == 200, response.text
    if link is not None:
        with patch.object(app_module, "DESKTOP_DIST_DIR", dist.resolve()), patch.object(
            app_module, "find_latest_installer", return_value=link
        ):
            assert client.get(f"/api/desktop-client/download/{link.name}").status_code == 404


def main() -> None:
    assert "TRACE" not in SAFE_METHODS
    with tempfile.TemporaryDirectory(prefix="yunyu-v1420-hardening-") as raw_root:
        root = Path(raw_root)
        verify_agent_output_limit(root)
        verify_obsidian_prefix_boundary(root)
        verify_obsidian_resource_and_stale_index_boundaries(root)
        verify_installer_boundaries(root)
    print("v1.4.20 hardening verification passed")


if __name__ == "__main__":
    main()
