import base64
import hashlib
import subprocess
from pathlib import Path

import pytest

from presidential_link.workspace import (
    SkillSync,
    create_worktree,
    handoff,
    inspect_project,
    resolve_tool,
    tool_environment,
)


def make_skill(root, text="---\nname: review\ndescription: Review code\n---\nCheck changes.\n"):
    path = root / ".agents/skills/review/SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_gui_tool_environment_does_not_change_process_path(monkeypatch):
    import os

    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    environment = tool_environment()
    assert environment["PATH"].startswith("/usr/bin:/bin")
    assert os.environ["PATH"] == "/usr/bin:/bin"


def test_observed_bundled_codex_is_discovered_when_absent_from_path(monkeypatch):
    import presidential_link.workspace as workspace

    expected = "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
    monkeypatch.setattr(workspace.shutil, "which", lambda *args, **kwargs: None)
    monkeypatch.setattr(Path, "is_file", lambda path: str(path) == expected)
    monkeypatch.setattr(workspace.os, "access", lambda path, mode: str(path) == expected)
    assert resolve_tool("codex") == expected
    assert resolve_tool("gemini") is None


def test_skill_sync_conflicts_updates_and_claude(tmp_path):
    source, destination = tmp_path / "source", tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    file = make_skill(source)
    service = SkillSync(tmp_path)
    bundle = service.export("source")
    plan = service.preview("alice", "destination", bundle, claude=True)
    assert [a["status"] for a in plan["actions"]] == ["create", "create"]
    assert service.apply("alice", plan["plan"])["applied"] == 2
    assert (destination / ".claude/skills/review/SKILL.md").read_text() == file.read_text()
    file.write_text(file.read_text() + "\nUpdated upstream.\n")
    (destination / ".claude/skills/review/SKILL.md").write_text("local edit")
    plan = service.preview("alice", "destination", service.export("source"), claude=True)
    assert [a["status"] for a in plan["actions"]] == ["update", "conflict"]
    applied = service.apply("alice", plan["plan"])
    assert applied["applied"] == 1
    assert len(applied["conflicts"]) == 1
    assert (destination / ".claude/skills/review/SKILL.md").read_text() == "local edit"


def test_skill_apply_rechecks_preview(tmp_path):
    source, destination = tmp_path / "source", tmp_path / "destination"
    source.mkdir()
    destination.mkdir()
    make_skill(source)
    service = SkillSync(tmp_path)
    plan = service.preview("alice", "destination", service.export("source"))
    target = make_skill(destination, "New local work")
    with pytest.raises(ValueError, match="changed after preview"):
        service.apply("alice", plan["plan"])
    assert target.read_text() == "New local work"


def test_skill_path_escape_and_symlink_rejected(tmp_path):
    destination = tmp_path / "destination"
    destination.mkdir()
    service = SkillSync(tmp_path)
    bundle = {
        "format": 1,
        "files": [
            {
                "path": "../../escape",
                "data": base64.b64encode(b"x").decode(),
                "sha256": hashlib.sha256(b"x").hexdigest(),
            }
        ],
    }
    with pytest.raises(ValueError):
        service.preview("alice", "destination", bundle)
    make_skill(destination)
    (destination / ".agents/skills/review/escape").symlink_to(tmp_path)
    with pytest.raises(ValueError, match="symbolic links"):
        service.export("destination")


def test_git_worktree_preserves_main_working_tree(tmp_path):
    project = tmp_path / "project"
    project.mkdir()

    def run(*args):
        return subprocess.run(["git", "-C", str(project), *args], check=True, capture_output=True)

    run("init")
    (project / "main.txt").write_text("initial")
    run("add", "main.txt")
    run("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-m", "Initial")
    original = inspect_project(project)["branch"]
    (project / "main.txt").write_text("uncommitted work")
    result = create_worktree(tmp_path, "project", "worktrees/gemini", "link/gemini-task")
    assert result["branch"] == "link/gemini-task"
    assert inspect_project(project)["branch"] == original
    assert (project / "main.txt").read_text() == "uncommitted work"
    assert (tmp_path / result["path"] / "main.txt").read_text() == "initial"
    note = handoff(project, "Next task", "gemini", "Review the changed code, then run tests.")
    assert (project / note["path"]).exists()
    assert "uncommitted" not in note["content"]  # Does not copy source file contents.
    assert "main.txt" in note["content"]
