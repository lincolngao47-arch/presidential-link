"""Provider-neutral Git workspaces, reviewable skill synchronization and handoffs."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from .paths import contained_path, read_json, sha256_file, write_private

PROVIDERS = {"codex": "codex", "gemini": "gemini", "claude": "claude", "antigravity": "agy"}


def tool_environment() -> dict:
    """Finder-launched apps often omit package-manager and user CLI directories."""
    environment = dict(os.environ)
    paths = environment.get("PATH", os.defpath).split(os.pathsep)
    extras = [
        Path("/opt/homebrew/bin"),
        Path("/usr/local/bin"),
        Path.home() / ".local/bin",
        Path.home() / ".npm-global/bin",
        Path.home() / ".bun/bin",
    ]
    for path in extras:
        if path.is_dir() and str(path) not in paths:
            paths.append(str(path))
    environment["PATH"] = os.pathsep.join(paths)
    return environment


def resolve_tool(provider: str) -> str | None:
    command = PROVIDERS.get(provider, provider)
    executable = shutil.which(command, path=tool_environment()["PATH"])
    if executable:
        return executable
    if provider == "codex":
        # This is the CLI shipped by the installed ChatGPT app, verified on this host.
        bundled = Path(
            "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
        )
        if bundled.is_file() and os.access(bundled, os.X_OK):
            return str(bundled)
    return None


def git(project: Path, *args) -> str:
    result = subprocess.run(["git", "-C", str(project), *args], capture_output=True, text=True, timeout=20)
    if result.returncode:
        raise ValueError(result.stderr.strip() or "Git operation failed")
    return result.stdout.strip()


def inspect_project(project: Path) -> dict:
    if not project.is_dir():
        raise ValueError("Project folder does not exist")
    result = {
        "path": str(project),
        "tools": {key: resolve_tool(key) for key in PROVIDERS},
        "git": False,
        "branch": None,
        "commit": None,
        "changes": [],
        "worktrees": "",
    }
    try:
        if Path(git(project, "rev-parse", "--show-toplevel")).resolve() != project.resolve():
            result["notice"] = "Choose the repository root to manage branches and worktrees"
            return result
        result.update(
            git=True,
            branch=git(project, "branch", "--show-current") or "detached HEAD",
            commit=git(project, "rev-parse", "HEAD"),
            changes=git(project, "status", "--porcelain=v1").splitlines(),
            worktrees=git(project, "worktree", "list"),
        )
        result["revision"] = {
            "commit": result["commit"],
            "branch": result["branch"],
            "dirty": bool(result["changes"]),
        }
    except (ValueError, FileNotFoundError) as exc:
        result["notice"] = str(exc)
    return result


def create_worktree(root: Path, project_relative: str, destination_relative: str, branch: str) -> dict:
    project = contained_path(root, project_relative)
    destination = contained_path(root, destination_relative)
    if destination.exists():
        raise ValueError("Worktree destination must not exist")
    if not branch or branch.startswith("-") or len(branch) > 120:
        raise ValueError("Enter a valid new branch name")
    if not inspect_project(project)["git"]:
        raise ValueError("Choose a repository root with an initial commit")
    git(project, "check-ref-format", "--branch", branch)
    destination.parent.mkdir(parents=True, exist_ok=True)
    git(project, "worktree", "add", "-b", branch, "--", str(destination), "HEAD")
    return {"path": destination.relative_to(root).as_posix(), "branch": branch}


def handoff(project: Path, title: str, provider: str, notes: str) -> dict:
    state = inspect_project(project)
    directory = contained_path(project, ".presidential-link/handoffs")
    directory.mkdir(parents=True, exist_ok=True)
    identity = datetime.now(UTC).strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    file = directory / f"{identity}.md"
    content = (
        f"# {title[:200]}\n\nCreated: {datetime.now(UTC).isoformat()}\n"
        f"Intended tool: {provider}\nBranch: {state['branch'] or 'No Git repository'}\n"
        f"Base commit: {state['commit'] or 'None'}\n\n## Task and handoff\n\n{notes[:30000]}\n\n"
        f"## Working tree at handoff\n\n```text\n{chr(10).join(state['changes']) or 'Clean'}\n```\n\n"
        "This file shares explicit context. Provider chat history, credentials and permission settings remain local.\n"
    )
    file.write_text(content, encoding="utf-8")
    return {
        "path": file.relative_to(project).as_posix(),
        "content": content,
        "revision": state.get("revision"),
        "changes": state["changes"],
    }


def skill_requirements(project: Path) -> dict:
    """Optional requirements.json is declarative: never execute a skill to check it."""
    source = contained_path(project, ".agents/skills")
    records = []
    if not source.is_dir():
        return {"skills": [], "note": "No project skills found."}
    for directory in sorted(source.iterdir())[:200]:
        if directory.is_symlink() or not directory.is_dir() or not (directory / "SKILL.md").is_file():
            continue
        record = {"name": directory.name, "commands": [], "files": [], "status": "undeclared"}
        manifest = directory / "requirements.json"
        if manifest.exists():
            try:
                if manifest.is_symlink() or manifest.stat().st_size > 16000:
                    raise ValueError("Manifest must be a regular file under 16 KB")
                requirements = json.loads(manifest.read_text())
                for field in ("commands", "files"):
                    values = requirements.get(field, [])
                    if (
                        not isinstance(values, list)
                        or len(values) > 64
                        or any(not isinstance(v, str) for v in values)
                    ):
                        raise ValueError("Use arrays of up to 64 command names / relative file paths")
                for command in requirements.get("commands", []):
                    if not re.fullmatch(r"[A-Za-z0-9_.+-]{1,80}", command):
                        raise ValueError("Commands must be executable names, without arguments")
                    record["commands"].append({"name": command, "available": bool(resolve_tool(command))})
                for relative in requirements.get("files", []):
                    path = contained_path(directory, relative)
                    record["files"].append({"path": relative, "available": path.is_file()})
                record["status"] = (
                    "ready"
                    if all(r["available"] for r in record["commands"] + record["files"])
                    else "missing"
                )
            except (ValueError, OSError, AttributeError) as exc:
                record.update(status="invalid", error=str(exc))
        records.append(record)
    return {
        "skills": records,
        "note": "Presence checks only; versions, authentication and behavior are not verified. No scripts executed.",
    }


def doctor() -> dict:
    result = {}
    for name, command in {**PROVIDERS, "node": "node", "git": "git"}.items():
        path = resolve_tool(name if name in PROVIDERS else command)
        record = {"available": bool(path), "path": path, "version": ""}
        if path:
            try:
                process = subprocess.run(
                    [path, "--version"], capture_output=True, text=True, timeout=5, env=tool_environment()
                )
                record.update(
                    version=(process.stdout or process.stderr).strip()[:2000], exit_code=process.returncode
                )
            except (OSError, subprocess.SubprocessError) as exc:
                record["error"] = str(exc)
        result[name] = record
    return result


class SkillSync:
    def __init__(self, root: Path):
        self.root = root
        self.plans = {}

    def export(self, project_relative: str) -> dict:
        project = contained_path(self.root, project_relative)
        source = contained_path(project, ".agents/skills")
        if not source.is_dir():
            raise ValueError(
                "No .agents/skills folder in this project. Add your portable skills there first."
            )
        files, total = [], 0
        for path in sorted(source.rglob("*")):
            if path.is_symlink():
                raise ValueError("Skill bundles with symbolic links cannot be synced")
            if not path.is_file():
                continue
            relative = path.relative_to(source)
            if not (source / relative.parts[0] / "SKILL.md").is_file():
                continue
            if any(part in {".git", "__pycache__", "node_modules", ".venv"} for part in relative.parts):
                continue
            if path.name in {".env", "auth.json", "credentials.json", "config.toml", "settings.json"}:
                raise ValueError(f"Remove private configuration from skill bundle: {relative}")
            data = path.read_bytes()
            total += len(data)
            if total > 1024 * 1024:
                raise ValueError("Skill bundle exceeds 1 MB. Transfer large assets separately.")
            files.append(
                {
                    "path": relative.as_posix(),
                    "data": base64.b64encode(data).decode(),
                    "sha256": hashlib.sha256(data).hexdigest(),
                    "executable": bool(path.stat().st_mode & 0o111),
                }
            )
        if not files:
            raise ValueError("No skill folders containing SKILL.md were found")
        return {"format": 1, "files": files}

    def preview(self, owner: str, project_relative: str, bundle: dict, claude: bool = False) -> dict:
        project = contained_path(self.root, project_relative)
        if not project.is_dir():
            raise ValueError("Destination project does not exist")
        if bundle.get("format") != 1 or not isinstance(bundle.get("files"), list):
            raise ValueError("Unsupported skill bundle")
        tracking = contained_path(project, ".presidential-link/skill-sync.json")
        managed = read_json(tracking)
        actions, total, seen = [], 0, set()
        for entry in bundle["files"]:
            path = PurePosixPath(entry["path"])
            if (
                len(path.parts) < 2
                or path.is_absolute()
                or any(part in {"..", ".git", ".venv", "node_modules"} for part in path.parts)
            ):
                raise ValueError("Invalid path in skill bundle")
            if "\\" in entry["path"] or entry["path"] in seen:
                raise ValueError("Duplicate or invalid skill path")
            seen.add(entry["path"])
            content = base64.b64decode(entry["data"], validate=True)
            total += len(content)
            if total > 1024 * 1024 or hashlib.sha256(content).hexdigest() != entry["sha256"]:
                raise ValueError("Invalid skill bundle size or integrity")
            for prefix in [".agents/skills", ".claude/skills"] if claude else [".agents/skills"]:
                relative = prefix + "/" + path.as_posix()
                target = contained_path(project, relative)
                old = sha256_file(target) if target.is_file() else None
                if target.exists() and not target.is_file():
                    status = "conflict"
                elif old == entry["sha256"]:
                    status = "unchanged"
                elif old is None:
                    status = "create"
                elif managed.get(relative) == old:
                    status = "update"
                else:
                    status = "conflict"
                actions.append(
                    {
                        "path": relative,
                        "status": status,
                        "old": old,
                        "sha256": entry["sha256"],
                        "content": content,
                        "executable": bool(entry.get("executable")),
                    }
                )
        identity = uuid.uuid4().hex
        self.plans[identity] = {
            "owner": owner,
            "project": project,
            "actions": actions,
            "expires": time.monotonic() + 300,
        }
        for key, value in list(self.plans.items()):
            if value["expires"] < time.monotonic():
                self.plans.pop(key, None)
        return {
            "plan": identity,
            "actions": [{k: a[k] for k in ["path", "status", "sha256"]} for a in actions],
        }

    def apply(self, owner: str, identity: str) -> dict:
        plan = self.plans.pop(identity, None)
        if not plan or plan["owner"] != owner or plan["expires"] < time.monotonic():
            raise ValueError("Skill sync preview expired. Preview changes again.")
        project = plan["project"]
        tracking = contained_path(project, ".presidential-link/skill-sync.json")
        managed = read_json(tracking)
        # Check the entire plan before writing any file.
        for action in plan["actions"]:
            if action["status"] in {"conflict", "unchanged"}:
                continue
            target = contained_path(project, action["path"])
            now = sha256_file(target) if target.is_file() else None
            if now != action["old"] or target.exists() and not target.is_file():
                raise ValueError("A destination changed after preview. Preview again.")
        applied, conflicts = 0, []
        for action in plan["actions"]:
            if action["status"] == "conflict":
                conflicts.append(action["path"])
                continue
            if action["status"] != "unchanged":
                target = contained_path(project, action["path"])
                target.parent.mkdir(parents=True, exist_ok=True)
                import os
                import tempfile

                fd, temporary = tempfile.mkstemp(dir=target.parent, prefix=".skill-")
                try:
                    with os.fdopen(fd, "wb") as out:
                        out.write(action["content"])
                    Path(temporary).chmod(0o755 if action["executable"] else 0o644)
                    os.replace(temporary, target)
                finally:
                    Path(temporary).unlink(missing_ok=True)
                applied += 1
            managed[action["path"]] = action["sha256"]
        write_private(tracking, managed)
        return {"applied": applied, "conflicts": conflicts}
