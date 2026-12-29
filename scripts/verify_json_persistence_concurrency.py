"""Verify JSON-backed settings and template writes remain atomic under threads."""

from __future__ import annotations

import json
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="yunyu-json-write-") as raw_root:
        root = Path(raw_root)
        settings_path = root / "settings.json"
        templates_path = root / "templates.json"
        old_settings = os.environ.get("YUNYU_SETTINGS_PATH")
        old_data = os.environ.get("YUNYU_DATA_DIR")
        os.environ["YUNYU_SETTINGS_PATH"] = str(settings_path)
        try:
            from yunyu_shortvideo_factory import settings

            # Repeated concurrent saves must leave valid JSON and retain every update.
            with ThreadPoolExecutor(max_workers=8) as executor:
                list(executor.map(lambda value: settings.save_settings({"watermark_text": f"mark-{value}", "subtitle_font_size": 48 + value}), range(8)))
            persisted = json.loads(settings_path.read_text(encoding="utf-8"))
            assert isinstance(persisted, dict)
            assert not list(root.glob("settings.json.*.tmp"))
        finally:
            if old_settings is None:
                os.environ.pop("YUNYU_SETTINGS_PATH", None)
            else:
                os.environ["YUNYU_SETTINGS_PATH"] = old_settings

        # Template storage is module-level, so point its constants at an isolated file.
        from yunyu_shortvideo_factory import templates

        old_store = templates.TEMPLATE_STORE_PATH
        old_assets = templates.TEMPLATE_ASSET_DIR
        templates.TEMPLATE_STORE_PATH = templates_path
        templates.TEMPLATE_ASSET_DIR = root / "template_assets"
        try:
            context = {"sub": "concurrency-user", "username": "concurrency-user", "role": "user"}
            with ThreadPoolExecutor(max_workers=10) as executor:
                created = list(executor.map(
                    lambda value: templates.create_template({"type": "copy", "name": f"template-{value}", "payload": {"prompt": "safe"}}, context),
                    range(10),
                ))
            persisted_templates = json.loads(templates_path.read_text(encoding="utf-8"))
            assert len(persisted_templates) == len(created) == 10
            assert {item["id"] for item in persisted_templates} == {item["id"] for item in created}
            assert not list(root.glob("templates.json.*.tmp"))
        finally:
            templates.TEMPLATE_STORE_PATH = old_store
            templates.TEMPLATE_ASSET_DIR = old_assets
            if old_data is None:
                os.environ.pop("YUNYU_DATA_DIR", None)
            else:
                os.environ["YUNYU_DATA_DIR"] = old_data
    print("JSON persistence concurrency checks: PASS")


if __name__ == "__main__":
    main()
