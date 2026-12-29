from __future__ import annotations

from pathlib import Path


def resolve_path_within(path: Path, root: Path, *, must_exist: bool = False) -> Path | None:
    """Resolve a path and return it only when it stays below the trusted root."""
    try:
        trusted_root = Path(root).resolve(strict=False)
        resolved = Path(path).resolve(strict=must_exist)
    except (OSError, RuntimeError):
        return None
    try:
        resolved.relative_to(trusted_root)
    except ValueError:
        return None
    return resolved


def safe_file(path: Path, root: Path, suffixes: set[str] | None = None) -> Path | None:
    resolved = resolve_path_within(path, root, must_exist=True)
    if not resolved or not resolved.is_file():
        return None
    if suffixes and resolved.suffix.lower() not in suffixes:
        return None
    return resolved


def safe_directory(path: Path, root: Path) -> Path | None:
    candidate = Path(path)
    if candidate.exists() and candidate.is_symlink():
        return None
    resolved = resolve_path_within(candidate, root, must_exist=False)
    if not resolved:
        return None
    if candidate.exists() and not candidate.is_dir():
        return None
    return resolved
