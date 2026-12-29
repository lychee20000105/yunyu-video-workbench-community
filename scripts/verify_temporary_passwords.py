"""Ensure user bootstrap credentials are high-entropy and one-time only."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from yunyu_shortvideo_factory.users import UserStore


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="yunyu-temporary-password-") as raw_dir:
        store_path = Path(raw_dir) / "users.json"
        store = UserStore(store_path)
        created = store.create_user(
            "13800000031",
            "",
            phone="13800000031",
            password_temporary=True,
        )
        initial_password = str(created.get("temporary_password") or "")
        assert len(initial_password) >= 20
        assert initial_password != "0031"
        assert created["must_change_password"] is True
        assert store.authenticate("13800000031", initial_password)
        assert initial_password not in store_path.read_text(encoding="utf-8")

        reset = store.reset_to_temporary_user_password("13800000031")
        reset_password = str(reset.get("temporary_password") or "")
        assert len(reset_password) >= 20
        assert reset_password != initial_password
        assert not store.authenticate("13800000031", initial_password)
        assert store.authenticate("13800000031", reset_password)
        assert reset_password not in json.loads(store_path.read_text(encoding="utf-8")).__str__()
    print("temporary password generation verified")


if __name__ == "__main__":
    main()
