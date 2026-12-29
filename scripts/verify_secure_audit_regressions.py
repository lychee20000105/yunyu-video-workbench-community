"""End-to-end regressions for the clean-room P0 findings (1.4.74)."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="yunyu-audit-regression-") as raw:
        root = Path(raw)
        os.environ["YUNYU_LIBRARY_ROOT"] = str(root / "library")
        os.environ["YUNYU_PUBLIC_MODE"] = "1"
        os.environ["YUNYU_SESSION_SECRET"] = "audit-regression-session-secret-32-characters"
        os.environ["YUNYU_ADMIN_USERNAME"] = "admin"
        os.environ["YUNYU_ADMIN_PASSWORD"] = "Zebra7!QuartzRiver9"
        os.environ["YUNYU_TRUSTED_HOSTS"] = "127.0.0.1,localhost,testserver"
        os.environ["YUNYU_SESSION_COOKIE_SECURE"] = "0"
        from yunyu_shortvideo_factory.app import app as application
        from yunyu_shortvideo_factory.media_backup import (
            create_media_backup,
            list_media_backups,
            verify_media_backup,
        )
        from yunyu_shortvideo_factory.shortvideo_jobs import JobBusyError, ShortVideoJobStore

        client = TestClient(application)
        missing = client.get("/api/shortvideo/materials")
        assert missing.status_code in {401, 403, 409}, missing.text
        library = root / "library"
        library.mkdir(parents=True, exist_ok=True)
        (library / "sample.txt").write_text("original", encoding="utf-8")
        old_backup = os.environ.get("YUNYU_BACKUP_DIR")
        os.environ["YUNYU_BACKUP_DIR"] = str(root / "backups")
        try:
            created = create_media_backup(library, scope="project-a")
            assert verify_media_backup(library, created["archive"], scope="project-a")["ok"]
            tampered = Path(created["path"]).with_name("tampered.zip")
            with zipfile.ZipFile(created["path"]) as source, zipfile.ZipFile(tampered, "w") as target:
                for name in source.namelist():
                    data = source.read(name)
                    if name == "sample.txt":
                        data = b"X" + data[1:]
                    target.writestr(name, data)
            assert verify_media_backup(library, tampered.name, scope="project-a")["ok"] is False
            try:
                verify_media_backup(library, created["archive"], scope="project-b")
            except ValueError:
                pass
            else:
                raise AssertionError("cross-project backup scope must not pass")
        finally:
            if old_backup is None:
                os.environ.pop("YUNYU_BACKUP_DIR", None)
            else:
                os.environ["YUNYU_BACKUP_DIR"] = old_backup
        # A legacy backup has no scope and must stay invisible to every
        # project-scoped listing, even when it sits in the same directory.
        legacy = Path(created["path"]).with_name("media-legacy-no-scope.zip")
        legacy.write_bytes(Path(created["path"]).read_bytes())
        legacy.with_suffix(".json").write_text(
            json.dumps({"archive": legacy.name, "scope": "", "file_count": 1}),
            encoding="utf-8",
        )
        legacy_listing = list_media_backups(library, 20, scope="project-a")
        assert legacy.name not in {item["name"] for item in legacy_listing["items"]}, legacy_listing
        try:
            verify_media_backup(library, legacy.name, scope="project-a")
        except ValueError:
            pass
        else:
            raise AssertionError("legacy unscoped backup must not verify under a project scope")

        store = ShortVideoJobStore(limit=12)
        gate = threading.Event()
        def work(report):
            gate.wait(2)
            return {"ok": True}
        store.submit("test", "1", work, owner="owner", account_id="a")
        store.submit("test", "2", work, owner="owner", account_id="a")
        try:
            store.submit("test", "3", work, owner="owner", account_id="a")
        except JobBusyError:
            pass
        else:
            raise AssertionError("job concurrency limit not enforced")
        gate.set()
        print(json.dumps({
            "auth_boundary": missing.status_code,
            "backup_hash": "passed",
            "cross_scope": "passed",
            "legacy_scope": "hidden",
            "job_limit": "passed",
        }))
        print("OK: clean-room audit regression passed")


if __name__ == "__main__":
    main()
