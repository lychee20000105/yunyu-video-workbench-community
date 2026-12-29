"""Verify metadata writes preserve prior JSON when replacement fails."""

from __future__ import annotations

import tempfile
from pathlib import Path
from unittest.mock import patch


def _verify_writer(writer, root: Path, label: str) -> None:
    target = root / f"{label}.json"
    target.write_text('{"version":"old"}', encoding="utf-8")
    before = target.read_bytes()
    with patch("os.replace", side_effect=OSError("simulated replacement failure")):
        try:
            writer(target, {"version": "new"})
        except OSError as exc:
            assert "simulated" in str(exc)
        else:
            raise AssertionError(f"{label} accepted a failed replacement")
    assert target.read_bytes() == before
    assert not list(root.glob(f".{target.name}.*.tmp"))


def main() -> None:
    from yunyu_shortvideo_factory import app, video

    with tempfile.TemporaryDirectory(prefix="yunyu-metadata-write-") as raw_root:
        root = Path(raw_root)
        _verify_writer(app._atomic_write_json, root, "download-sidecar")
        _verify_writer(video._atomic_write_json, root, "render-metadata")
    print("metadata persistence verification passed")


if __name__ == "__main__":
    main()
