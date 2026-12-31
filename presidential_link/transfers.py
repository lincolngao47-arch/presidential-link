from __future__ import annotations

import asyncio
import re
import secrets
from pathlib import Path

from .paths import contained_path, read_json, sha256_file, write_private


class Uploads:
    """Durable, owner-scoped upload checkpoints; destination changes only at commit."""

    def __init__(self, directory: Path, root: Path):
        self.directory, self.root = directory, root
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.locks: dict[str, asyncio.Lock] = {}

    def load(self, identity: str, owner: str) -> dict:
        if not re.fullmatch(r"[a-f0-9]{32}", identity):
            raise ValueError("Invalid upload ID")
        meta = read_json(self.directory / f"{identity}.json")
        if not meta or meta.get("owner") != owner:
            raise PermissionError("Upload is unavailable to this controller")
        return meta

    def begin(self, owner: str, relative: str, size: int, digest: str, overwrite=False):
        destination = contained_path(self.root, relative)
        if not destination.parent.is_dir():
            raise ValueError("Destination folder does not exist")
        if destination.is_dir() or destination.exists() and not overwrite:
            raise FileExistsError("Destination already exists")
        if not isinstance(size, int) or not 0 <= size <= 2**50 or not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise ValueError("Invalid size or SHA-256")
        for path in self.directory.glob("*.json"):
            meta = read_json(path)
            if all(
                meta.get(k) == v
                for k, v in {
                    "owner": owner,
                    "path": relative,
                    "size": size,
                    "sha256": digest,
                    "overwrite": bool(overwrite),
                }.items()
            ):
                part = self.directory / f"{path.stem}.part"
                if part.exists() and part.stat().st_size <= size:
                    return {"id": path.stem, "offset": part.stat().st_size}
        identity = secrets.token_hex(16)
        meta = {
            "owner": owner,
            "path": relative,
            "size": size,
            "sha256": digest,
            "overwrite": bool(overwrite),
        }
        write_private(self.directory / f"{identity}.json", meta)
        self.directory.joinpath(f"{identity}.part").touch(mode=0o600)
        return {"id": identity, "offset": 0}

    def append(self, identity: str, owner: str, offset: int, data: bytes) -> int:
        meta = self.load(identity, owner)
        part = self.directory / f"{identity}.part"
        if part.stat().st_size != offset:
            raise ValueError("Upload offset mismatch; resume the transfer")
        if offset + len(data) > meta["size"]:
            raise ValueError("Chunk exceeds declared file size")
        with part.open("ab") as out:
            out.write(data)
        return part.stat().st_size

    def commit(self, identity: str, owner: str):
        meta = self.load(identity, owner)
        part = self.directory / f"{identity}.part"
        if part.stat().st_size != meta["size"] or sha256_file(part) != meta["sha256"]:
            raise ValueError("File is incomplete or failed integrity verification")
        destination = contained_path(self.root, meta["path"])
        # Recheck containment and overwrite policy at commit, not only at begin.
        if destination.is_dir() or destination.exists() and not meta["overwrite"]:
            raise FileExistsError("Destination already exists")
        # Move through a sibling temporary file to support different filesystems.
        import os
        import shutil
        import tempfile

        fd, temporary = tempfile.mkstemp(prefix=".presidential-", dir=destination.parent)
        try:
            with os.fdopen(fd, "wb") as out, part.open("rb") as source:
                shutil.copyfileobj(source, out, 1024 * 1024)
                out.flush()
                os.fsync(out.fileno())
            if meta["overwrite"]:
                os.replace(temporary, destination)
            else:
                # Atomic no-clobber creation, including a file appearing mid-transfer.
                os.link(temporary, destination)
                os.unlink(temporary)
            part.unlink()
            (self.directory / f"{identity}.json").unlink()
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return {"path": meta["path"], "sha256": meta["sha256"]}
