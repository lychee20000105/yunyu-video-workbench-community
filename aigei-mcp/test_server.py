#!/usr/bin/env python3
"""Self-tests for aigei-mcp/server.py (stdlib only, no live quota spent)."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import server  # noqa: E402


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False


class AigeiServerTests(unittest.TestCase):
    def test_load_api_key_from_dotenv_and_env_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            env_file = Path(td) / ".env"
            env_file.write_text('# comment\nexport AIGEI_API_KEY="secret_from_file"\n', encoding="utf-8")
            with mock.patch.dict(os.environ, {}, clear=True):
                self.assertEqual(server.load_api_key(env_file), "secret_from_file")
            with mock.patch.dict(os.environ, {"AIGEI_API_KEY": "secret_from_env"}, clear=True):
                self.assertEqual(server.load_api_key(env_file), "secret_from_env")

    def test_missing_api_key_gives_clear_error(self) -> None:
        with mock.patch.object(server, "load_api_key", return_value=""):
            with self.assertRaises(server.AigeiError) as ctx:
                server.call_tool("aigei_user_info", {})
            self.assertIn("AIGEI_API_KEY", ctx.exception.message)

    def test_audio_search_payload_and_auth_header(self) -> None:
        captured = {}

        def fake_urlopen(req, timeout=90):
            captured["url"] = req.full_url
            captured["method"] = req.get_method()
            captured["auth"] = req.get_header("Authorization")
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return FakeResponse(
                json.dumps({"code": "10001", "message": "Success", "data": {"itemList": []}}).encode()
            )

        with mock.patch.object(server, "load_api_key", return_value="test_key_123"), mock.patch.object(
            server.urllib.request, "urlopen", side_effect=fake_urlopen
        ):
            res = server.call_tool(
                "aigei_audio_search",
                {"keyword": "雨声", "cat": "sound", "pageNumber": 2, "condition": {"fileCommon": {"fileExtNameIn": "mp3"}}},
            )

        self.assertEqual(res["code"], "10001")
        self.assertEqual(captured["url"], "https://www.aigei.com/open/api/v1/audio/search")
        self.assertEqual(captured["method"], "POST")
        self.assertEqual(captured["auth"], "Bearer test_key_123")
        self.assertEqual(captured["body"]["pageNumber"], 2)

    def test_download_and_preview_download_save_to_disk(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            calls = []

            def fake_urlopen(req, timeout=90):
                url = req.full_url
                calls.append(url)
                if "/audio/download" in url:
                    return FakeResponse(
                        json.dumps(
                            {
                                "code": "10001",
                                "message": "Success",
                                "fund": {"fundValue": 0, "fundBalance": 50},
                                "data": {
                                    "file": {
                                        "fileId": "f123",
                                        "fileExtName": "mp3",
                                        "fileDownloadUrl": "https://cdn.example/a.mp3?sig=1",
                                    }
                                },
                            }
                        ).encode()
                    )
                if "/video/preview-download" in url:
                    return FakeResponse(
                        json.dumps(
                            {
                                "code": "10001",
                                "message": "Success",
                                "data": {
                                    "fileId": "p456",
                                    "fileExtName": "jpg",
                                    "fileDownloadUrl": "https://cdn.example/p.jpg?sig=2",
                                },
                            }
                        ).encode()
                    )
                return FakeResponse(b"binary-media-bytes")

            with mock.patch.object(server, "load_api_key", return_value="k"), mock.patch.object(
                server.urllib.request, "urlopen", side_effect=fake_urlopen
            ):
                r1 = server.call_tool("aigei_audio_download", {"fileId": "f123", "savePath": td + "/"})
                r2 = server.call_tool(
                    "aigei_video_preview_download",
                    {"fileId": "p456", "imageSize": "middle", "savePath": str(Path(td) / "thumb.jpg")},
                )

            p1 = Path(r1["localFile"]["savedFile"])
            p2 = Path(r2["localFile"]["savedFile"])
            self.assertEqual(p1.name, "f123.mp3")
            self.assertEqual(p1.read_bytes(), b"binary-media-bytes")
            self.assertEqual(p2.name, "thumb.jpg")
            self.assertEqual(p2.read_bytes(), b"binary-media-bytes")
            self.assertTrue(any("imageSize=middle" in u for u in calls))

    def test_similar_search_auto_uploads_local_file_and_validates_type(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            img = Path(td) / "ref.png"
            img.write_bytes(b"\x89PNG\r\n\x1a\n1234")
            bad = Path(td) / "bad.txt"
            bad.write_text("nope", encoding="utf-8")

            seen = []

            def fake_urlopen(req, timeout=90):
                seen.append((req.full_url, req.get_header("Content-type")))
                if "/reference/upload" in req.full_url:
                    return FakeResponse(
                        json.dumps({"code": "10001", "message": "Success", "data": {"fileName": "tmp-1.png"}}).encode()
                    )
                body = json.loads(req.data.decode("utf-8"))
                self.assertEqual(body["fileUrl"], "tmp-1.png")
                return FakeResponse(json.dumps({"code": "10001", "message": "Success", "data": {"itemList": []}}).encode())

            with mock.patch.object(server, "load_api_key", return_value="k"), mock.patch.object(
                server.urllib.request, "urlopen", side_effect=fake_urlopen
            ):
                res = server.call_tool("aigei_image_similar_search", {"filePath": str(img), "cat": "imageBg"})
                self.assertEqual(res["code"], "10001")
                with self.assertRaises(server.AigeiError):
                    server.call_tool("aigei_image_similar_search", {"filePath": str(bad)})

            self.assertEqual(len(seen), 2)
            self.assertTrue(seen[0][1].startswith("multipart/form-data; boundary="))

    def test_mcp_stdio_handshake_and_tools_list(self) -> None:
        proc = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve().parent / "server.py")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        assert proc.stdin and proc.stdout
        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "ping"},
        ]
        out, err = proc.communicate("\n".join(json.dumps(m) for m in messages) + "\n", timeout=5)
        self.assertEqual(proc.returncode, 0, err)
        lines = [json.loads(line) for line in out.strip().splitlines()]
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[0]["result"]["serverInfo"]["name"], "aigei")
        tools = lines[1]["result"]["tools"]
        self.assertEqual(len(tools), 15)
        self.assertIn("aigei_user_info", {t["name"] for t in tools})
        self.assertEqual(lines[2]["result"], {})


if __name__ == "__main__":
    unittest.main()
