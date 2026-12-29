from __future__ import annotations

import os
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests
from urllib3.exceptions import NewConnectionError

ROOT = Path(__file__).resolve().parents[1]
TMP = ROOT / "tmp" / "verify_security_boundaries"


def main() -> None:
    shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True, exist_ok=True)
    previous = {key: os.environ.get(key) for key in (
        "YUNYU_PUBLIC_MODE", "YUNYU_ALLOW_INSECURE_REMOTE", "YUNYU_LIBRARY_ROOT",
        "YUNYU_USERS_PATH", "YUNYU_CREDITS_PATH", "YUNYU_PROJECTS_PATH",
        "YUNYU_REVOKED_SESSIONS_PATH", "YUNYU_AGENT_DB_PATH",
    )}
    try:
        os.environ.update({
            "YUNYU_PUBLIC_MODE": "0",
            "YUNYU_ALLOW_INSECURE_REMOTE": "0",
            "YUNYU_LIBRARY_ROOT": str(TMP / "library"),
            "YUNYU_USERS_PATH": str(TMP / "users.json"),
            "YUNYU_CREDITS_PATH": str(TMP / "credits.json"),
            "YUNYU_PROJECTS_PATH": str(TMP / "projects.json"),
            "YUNYU_REVOKED_SESSIONS_PATH": str(TMP / "revoked.json"),
            "YUNYU_AGENT_DB_PATH": str(TMP / "agent.db"),
        })
        from fastapi.testclient import TestClient
        from yunyu_shortvideo_factory import llm
        from yunyu_shortvideo_factory.app import app
        from yunyu_shortvideo_factory.network_safety import (
            _PeerValidatingHTTPConnectionPool,
            _validate_connected_socket,
            safe_outbound_session,
            validate_outbound_url,
        )

        remote = TestClient(app, client=("192.168.1.50", 1234))
        local = TestClient(app, client=("127.0.0.1", 1234))
        assert remote.get("/api/ping").status_code == 403
        assert local.get("/api/ping").status_code == 200
        os.environ["YUNYU_ALLOW_INSECURE_REMOTE"] = "1"
        assert remote.get("/api/ping").status_code == 200
        os.environ["YUNYU_ALLOW_INSECURE_REMOTE"] = "0"

        for value in (
            "file:///tmp/model",
            "http://169.254.169.254/latest",
            "http://0.0.0.0:11434",
            "http://2130706433:11434",
            "http://0177.0.0.1:11434",
            "http://0x7f000001:11434",
        ):
            try:
                validate_outbound_url(value)
            except ValueError:
                pass
            else:
                raise AssertionError(f"unsafe URL accepted: {value}")
        assert validate_outbound_url("http://127.0.0.1:11434") == "http://127.0.0.1:11434"

        # DNS is resolved twice: once during validation and again by urllib3
        # while it opens the socket. Verify that the actual connected peer is
        # rejected before HTTP data can be sent, while local gateways remain
        # supported for the intended LAN/Ollama workflow.
        rejected_socket = PeerSocket("169.254.169.254")
        try:
            _validate_connected_socket(object(), rejected_socket)
        except NewConnectionError:
            pass
        else:
            raise AssertionError("forbidden connected peer accepted")
        assert rejected_socket.closed
        local_socket = PeerSocket("127.0.0.1")
        assert _validate_connected_socket(object(), local_socket) is local_socket
        with safe_outbound_session() as session:
            adapter = session.get_adapter("http://127.0.0.1")
            pool = adapter.poolmanager.connection_from_url("http://127.0.0.1")
            assert isinstance(pool, _PeerValidatingHTTPConnectionPool)
            try:
                session.get("http://127.0.0.1:1", proxies={"http": "http://127.0.0.1:2"})
            except ValueError:
                pass
            else:
                raise AssertionError("outbound proxy override accepted")

        redirect_server = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
        thread = threading.Thread(target=redirect_server.serve_forever, daemon=True)
        thread.start()
        try:
            try:
                llm._post_openai_chat(
                    f"http://127.0.0.1:{redirect_server.server_address[1]}/v1",
                    "test-key",
                    {"model": "test"},
                    timeout=2,
                    retries=0,
                )
            except RuntimeError:
                pass
            else:
                raise AssertionError("redirect response unexpectedly followed")
            assert RedirectHandler.target_hits == 0
        finally:
            redirect_server.shutdown()
        print("OK")
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(TMP, ignore_errors=True)


class RedirectHandler(BaseHTTPRequestHandler):
    target_hits = 0

    def do_POST(self) -> None:  # noqa: N802
        if self.path.endswith("/target"):
            type(self).target_hits += 1
            self.send_response(200)
            self.end_headers()
            return
        self.send_response(302)
        self.send_header("Location", "/target")
        self.end_headers()

    def log_message(self, _format: str, *_args) -> None:
        return


class PeerSocket:
    def __init__(self, peer: str) -> None:
        self.peer = peer
        self.closed = False

    def getpeername(self) -> tuple[str, int]:
        return self.peer, 443

    def close(self) -> None:
        self.closed = True


if __name__ == "__main__":
    main()
