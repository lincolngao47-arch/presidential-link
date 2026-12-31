"""Bounded Git patch exchange. Applying a patch is an explicit user action."""

from __future__ import annotations

import base64
import hashlib
import os
import subprocess
from pathlib import Path

from .paths import contained_path
from .workspace import git

LIMIT = 512 * 1024
PRIVATE = {".env", "auth.json", "credentials.json", "private-key.pem", "settings.json"}


def patch_for(project: Path):
    # Stage nothing and commit nothing; include tracked and newly created regular files.
    changed = [
        name
        for name in git(project, "diff", "--no-renames", "--name-only", "-z", "HEAD").split("\x00")
        if name
    ]
    untracked = [
        name
        for name in git(project, "ls-files", "--others", "--exclude-standard", "-z").split("\x00")
        if name
    ]
    files = list(dict.fromkeys(changed + untracked))
    if any((project / name).is_symlink() for name in files):
        raise ValueError("Symbolic links are not included in patch exchange")
    if any(
        Path(name).name in PRIVATE
        or any(part in {".codex", ".gemini", ".claude", ".ssh"} for part in Path(name).parts)
        for name in files
    ):
        raise ValueError("Patch includes private configuration; exclude it from the worktree changes first")
    if len(files) > 200:
        raise ValueError("Review a smaller change set (at most 200 files)")
    if (
        sum(
            contained_path(project, name).stat().st_size
            for name in files
            if contained_path(project, name).is_file()
        )
        > 4 * LIMIT
    ):
        raise ValueError("Changes exceed the bounded patch size; transfer large assets separately")
    response = subprocess.run(
        ["git", "-C", str(project), "diff", "--binary", "--no-renames", "--no-ext-diff", "HEAD", "--"],
        capture_output=True,
        check=True,
        timeout=20,
    )
    patch = response.stdout
    for name in untracked:
        path = contained_path(project, name)
        if path.is_symlink() or not path.is_file():
            raise ValueError("Only regular files can be shared in patches")
        # --no-index returns 1 to indicate a difference. Paths are relative and Git quotes them.
        response = subprocess.run(
            [
                "git",
                "-C",
                str(project),
                "diff",
                "--binary",
                "--no-ext-diff",
                "--no-index",
                "--",
                os.devnull,
                name,
            ],
            capture_output=True,
            timeout=20,
        )
        if response.returncode not in {0, 1}:
            raise ValueError("Could not generate a patch for a new file")
        patch += response.stdout
        if len(patch) > LIMIT:
            raise ValueError("Patch exceeds 512 KB; transfer larger assets separately")
    if not patch or len(patch) > LIMIT:
        raise ValueError("No bounded Git patch is available for these changes")
    return {
        "format": "git-patch-v1",
        "files": files,
        "sha256": hashlib.sha256(patch).hexdigest(),
        "data": base64.b64encode(patch).decode(),
        "preview": patch.decode("utf-8", errors="replace"),
    }


def apply_patch(project: Path, artifact):
    if artifact.get("format") != "git-patch-v1":
        raise ValueError("Unsupported patch format")
    patch = base64.b64decode(artifact["data"], validate=True)
    if not patch or len(patch) > LIMIT or hashlib.sha256(patch).hexdigest() != artifact["sha256"]:
        raise ValueError("Patch size or integrity check failed")
    summary = subprocess.run(
        ["git", "-C", str(project), "apply", "--numstat", "-z"], input=patch, capture_output=True, timeout=20
    )
    if summary.returncode:
        raise ValueError("Invalid Git patch")
    names = []
    for entry in summary.stdout.split(b"\x00"):
        if not entry:
            continue
        fields = entry.split(b"\t", 2)
        if len(fields) != 3 or not fields[2]:
            raise ValueError("Rename patches are not supported; share additions/deletions explicitly")
        names.append(fields[2].decode("utf-8"))
    if set(names) != set(artifact.get("files", [])):
        raise ValueError("Patch file manifest does not match its contents")
    for name in names:
        contained_path(project, name)
        if Path(name).name in PRIVATE or any(
            part in {".git", ".ssh", ".codex", ".gemini", ".claude"} for part in Path(name).parts
        ):
            raise ValueError("Private configuration is not eligible for patch exchange")
    for check in [True, False]:
        args = ["git", "-C", str(project), "apply", "--whitespace=nowarn"]
        if check:
            args.append("--check")
        result = subprocess.run(args, input=patch, capture_output=True, timeout=20)
        if result.returncode:
            raise ValueError(
                result.stderr.decode(errors="replace")[:4000] or "Patch conflicts with the destination"
            )
    return {"applied": True, "sha256": artifact["sha256"]}
