from __future__ import annotations

from fastapi.testclient import TestClient

from yunyu_shortvideo_factory import runtime_monitor
from yunyu_shortvideo_factory.app import app


def main() -> None:
    client = TestClient(app)

    version_response = client.get("/api/version")
    assert version_response.status_code == 200, version_response.text
    version = version_response.json()
    assert version.get("running_version"), version
    assert version.get("disk_version"), version
    assert isinstance(version.get("changelog"), dict), version

    monitor_response = client.get("/api/monitor")
    assert monitor_response.status_code == 200, monitor_response.text
    monitor = monitor_response.json()
    assert "version" in monitor, monitor
    assert "update" in monitor, monitor

    runtime_monitor.RESTART_THREAD_STARTED = True
    restart_response = client.post(
        "/api/update/restart",
        json={"target_version": version["disk_version"], "reason": "verify update pending state"},
    )
    assert restart_response.status_code == 200, restart_response.text
    restart = restart_response.json()
    assert restart["pending"] is True, restart
    assert restart["target_version"] == version["disk_version"], restart

    update = runtime_monitor.update_state()
    assert update["pending"] is True, update
    assert update["target_version"] == version["disk_version"], update

    print("OK")


if __name__ == "__main__":
    main()
