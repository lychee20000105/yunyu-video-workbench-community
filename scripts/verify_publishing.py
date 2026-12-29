from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from fastapi.testclient import TestClient


ROOT = Path(__file__).resolve().parents[1]
TMP = ROOT / "tmp" / "verify_publishing"


def main() -> None:
    shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True, exist_ok=True)
    os.environ.update(
        {
            "YUNYU_PROJECTS_PATH": str(TMP / "projects.json"),
            "YUNYU_LIBRARY_ROOT": str(TMP / "library"),
            "YUNYU_PUBLISHING_PATH": str(TMP / "publishing.json"),
            "YUNYU_AGENT_DB_PATH": str(TMP / "agent.db"),
        }
    )
    try:
        from yunyu_shortvideo_factory.app import app
        from yunyu_shortvideo_factory.projects import project_paths

        project = project_paths()
        project.output_dir.mkdir(parents=True, exist_ok=True)
        project.finished_video_dir.mkdir(parents=True, exist_ok=True)
        video = project.finished_video_dir / "verify_publish.mp4"
        video.write_bytes(b"verify-video")
        meta = {
            "summary": "发布验证",
            "created_at": "2026-07-08 22:00:00",
            "output": str(video),
            "duration": 12.3,
            "user": {"id": "local_admin", "username": "local", "role": "admin"},
            "user_id": "local_admin",
            "username": "local",
        }
        (project.output_dir / "verify_publish.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        client = TestClient(app)
        data = client.get("/api/publishing").json()
        assert any(item["file"] == "verify_publish.mp4" for item in data["video_options"])
        assert any(item["id"] == "douyin" for item in data["platforms"])

        saved_account = client.post(
            "/api/publishing/accounts",
            json={"platform": "douyin", "name": "云屿摄影抖音号", "homepage": "https://example.com"},
        ).json()
        account = saved_account["account"]
        assert account["platform"] == "douyin"
        assert account["name"] == "云屿摄影抖音号"

        saved_post = client.post(
            "/api/publishing/posts",
            json={
                "video_file": "verify_publish.mp4",
                "title": "发布验证标题",
                "caption": "发布验证文案 #云屿摄影",
                "platforms": ["douyin", "xiaohongshu"],
                "account_ids": [account["id"]],
                "status": "ready",
            },
        ).json()
        post = saved_post["post"]
        assert post["video_file"] == "verify_publish.mp4"
        assert post["project_id"] == "yunyu"
        assert post["status"] == "ready"

        updated = client.post(
            "/api/publishing/posts/status",
            json={"id": post["id"], "status": "published", "publish_url": "https://example.com/published"},
        ).json()
        assert updated["post"]["status"] == "published"
        assert updated["post"]["publish_url"] == "https://example.com/published"

        print("OK")
        print(f"store={TMP / 'publishing.json'}")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
