from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path


def state_dir() -> Path:
    if override := os.environ.get("PRESIDENTIAL_LINK_STATE"):
        root = Path(override)
    elif sys.platform == "win32":
        root = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Presidential Link"
    elif sys.platform == "darwin":
        root = Path.home() / "Library/Application Support/Presidential Link"
    else:
        root = Path.home() / ".local/share/presidential-link"
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    return root


def write_private(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".write-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(value, out, indent=2)
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def read_json(path: Path, default=None):
    if not path.exists():
        return {} if default is None else default
    return json.loads(path.read_text(encoding="utf-8"))


def contained_path(root: Path, relative: str) -> Path:
    """Resolve symlinks before granting access; reject paths outside the share."""
    relative = relative or "."
    if "\x00" in relative or Path(relative).is_absolute():
        raise ValueError("Use a path relative to the shared folder")
    result = (root / relative).resolve()
    if not result.is_relative_to(root.resolve()):
        raise ValueError("Path is outside the shared folder")
    return result


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()
