from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .paths import ROOT


PYPROJECT_PATH = ROOT / "pyproject.toml"
CHANGELOG_PATH = ROOT / "CHANGELOG.md"
RUNNING_VERSION = ""


def read_project_version(path: Path = PYPROJECT_PATH) -> str:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return ""
    match = re.search(r'^version\s*=\s*"([^"]+)"', text, re.MULTILINE)
    return match.group(1).strip() if match else ""


def changelog_entry(version: str | None = None) -> dict[str, Any]:
    version = (version or read_project_version()).strip()
    if not version:
        return {"version": "", "title": "", "items": []}
    try:
        text = CHANGELOG_PATH.read_text(encoding="utf-8")
    except OSError:
        return {"version": version, "title": f"v{version}", "items": []}

    pattern = re.compile(
        rf"^##\s+v?{re.escape(version)}\s*-\s*([^\n]+)\n(?P<body>.*?)(?=^##\s+v?\d|\Z)",
        re.MULTILINE | re.DOTALL,
    )
    match = pattern.search(text)
    if not match:
        return {"version": version, "title": f"v{version}", "items": []}

    body = re.split(r"^###\s+(?:验证|Verification)\s*$", match.group("body"), maxsplit=1, flags=re.MULTILINE)[0]
    items = []
    for line in body.splitlines():
        line = line.strip()
        if line.startswith("- "):
            items.append(line[2:].strip())
    return {
        "version": version,
        "title": f"v{version} - {match.group(1).strip()}",
        "items": items[:8],
    }


def version_payload() -> dict[str, Any]:
    disk_version = read_project_version()
    running_version = RUNNING_VERSION or disk_version
    return {
        "running_version": running_version,
        "disk_version": disk_version,
        "update_available": bool(disk_version and running_version and disk_version != running_version),
        "changelog": changelog_entry(disk_version or running_version),
    }


RUNNING_VERSION = read_project_version()
