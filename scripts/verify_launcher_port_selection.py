from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import launcher  # noqa: E402


class PlainHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:  # noqa: N802
        body = b"plain occupied service"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class YunyuLikeHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:  # noqa: N802
        if self.path.startswith("/api/version"):
            body = json.dumps({"running_version": "verify", "disk_version": "verify"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()


def main() -> None:
    detected_addresses = launcher._lan_ipv4_addresses()
    assert all(address and not address.startswith(("127.", "169.254.", "0.", "255.")) for address in detected_addresses)
    if os.name == "nt":
        powershell = shutil.which("powershell") or shutil.which("pwsh")
        if powershell:
            result = subprocess.run(
                [
                    powershell,
                    "-NoProfile",
                    "-Command",
                    "Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | "
                    "Where-Object { $_.AddressState -eq 'Preferred' -and $_.IPAddress -notlike '127.*' "
                    "-and $_.IPAddress -notlike '169.254.*' -and $_.IPAddress -notlike '0.*' "
                    "-and $_.IPAddress -notlike '255.*' } | Select-Object -ExpandProperty IPAddress -Unique",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=8,
                check=False,
            )
            preferred_addresses = {line.strip() for line in result.stdout.splitlines() if line.strip()}
            assert preferred_addresses.issubset(set(detected_addresses)), (preferred_addresses, detected_addresses)

    plain = start_server(PlainHandler)
    yunyu = start_server(YunyuLikeHandler)
    try:
        occupied_port = int(plain.server_address[1])
        selected = launcher.choose_runtime_port(ROOT, occupied_port, max_tries=20)
        assert selected != occupied_port
        assert not launcher.port_open(selected)

        yunyu_port = int(yunyu.server_address[1])
        selected_yunyu = launcher.choose_runtime_port(ROOT, yunyu_port, max_tries=20)
        assert selected_yunyu == yunyu_port
        print("OK")
        print(f"occupied={occupied_port}")
        print(f"selected={selected}")
        print(f"yunyu={yunyu_port}")
        print(f"trusted_lan_addresses={','.join(detected_addresses)}")
    finally:
        plain.shutdown()
        yunyu.shutdown()


def start_server(handler: type[BaseHTTPRequestHandler]) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


if __name__ == "__main__":
    main()
