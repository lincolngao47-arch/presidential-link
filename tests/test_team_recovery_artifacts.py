import asyncio
import subprocess
import time
import uuid

import pytest
from test_collaboration import fake_tools as fake_tools
from test_collaboration import mesh as mesh
from test_device_teams import configuration

from presidential_link.artifacts import apply_patch, patch_for
from presidential_link.client import Remote, RemoteError
from presidential_link.collaboration import Rooms


def initial_repository(path):
    def git(*args):
        return subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True)

    git("init")
    (path / "base.txt").write_text("Initial content\n")
    git("add", "base.txt")
    git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-m", "Initial")


def test_reviewed_patch_roundtrip_unicode_manifest_and_conflict(tmp_path):
    source, target = tmp_path / "source", tmp_path / "target"
    source.mkdir()
    target.mkdir()
    initial_repository(source)
    initial_repository(target)
    (source / "base.txt").write_text("Changed content\n")
    (source / "中文 file.txt").write_text("New file\n")
    artifact = patch_for(source)
    assert set(artifact["files"]) == {"base.txt", "中文 file.txt"}
    apply_patch(target, artifact)
    assert (target / "中文 file.txt").read_text() == "New file\n"
    assert (target / "base.txt").read_text() == "Changed content\n"
    with pytest.raises(ValueError):
        apply_patch(target, artifact)
    forged = {**artifact, "files": ["another-file"]}
    with pytest.raises(ValueError, match="manifest"):
        apply_patch(target, forged)
    with pytest.raises(ValueError, match="integrity"):
        apply_patch(target, {**artifact, "sha256": "0" * 64})


def test_patch_refuses_private_configuration(tmp_path):
    initial_repository(tmp_path)
    (tmp_path / ".env").write_text("PRIVATE_VALUE=not-for-sharing")
    with pytest.raises(ValueError, match="private"):
        patch_for(tmp_path)


async def test_coordinator_checkpoint_single_dispatcher_and_retry(mesh):
    source, client, *_ = mesh[0]
    target, target_client, *_ = mesh[2]
    config = await configuration(mesh)
    await client.request("POST", "/rooms", json=config)
    checkpoint = await client.request("POST", f"/rooms/{config['id']}/move", json={"destination": target.id})
    repeated = await client.request("POST", f"/rooms/{config['id']}/move", json={"destination": target.id})
    assert checkpoint == repeated
    with pytest.raises(RemoteError):
        await mesh[1][1].request("POST", "/room-import", json=checkpoint)
    moved = await target_client.request("POST", "/room-import", json=checkpoint)
    assert moved["status"] == "paused"
    assert all("token" not in p for p in moved["participants"])
    assert await target_client.request("POST", "/room-import", json=checkpoint) == moved
    # Pausing the old room must not remove its dispatch fence.
    await client.request("POST", f"/rooms/{config['id']}/pause", json={})
    with pytest.raises(RemoteError, match="moved"):
        await client.request("POST", f"/rooms/{config['id']}/start", json={})
    await target_client.request("POST", f"/rooms/{config['id']}/start", json={})
    await asyncio.wait_for(target.rooms.tasks[config["id"]], 15)
    assert (await target_client.request("GET", f"/rooms/{config['id']}"))["status"] == "finished"
    assert len([j for host, *_ in mesh for j in host.runners.jobs.values()]) == 7
    assert config["id"] not in source.rooms.tasks


async def test_coordinator_can_return_to_previous_host_without_unfencing_old_copy(mesh):
    source, client, *_ = mesh[0]
    target, target_client, *_ = mesh[2]
    config = await configuration(mesh)
    await client.request("POST", "/rooms", json=config)
    first = await client.request("POST", f"/rooms/{config['id']}/move", json={"destination": target.id})
    await target_client.request("POST", "/room-import", json=first)
    second = await target_client.request(
        "POST", f"/rooms/{config['id']}/move", json={"destination": source.id}
    )
    returned = await client.request("POST", "/room-import", json=second)
    assert returned["status"] == "paused"
    with pytest.raises(RemoteError):
        await target_client.request("POST", f"/rooms/{config['id']}/start", json={})
    await client.request("POST", f"/rooms/{config['id']}/start", json={})
    await asyncio.wait_for(source.rooms.tasks[config["id"]], 15)
    assert source.rooms.get(client.device["client_id"], config["id"])["status"] == "finished"


async def test_pending_outbox_survives_restart_and_expired_slot(mesh):
    host, client, *_ = mesh[0]
    config = await configuration(mesh)
    await client.request("POST", "/rooms", json=config)
    room = host.rooms.get(client.device["client_id"], config["id"])
    first = next(d for d in room["deliveries"].values() if d["recipient"] == "p1")
    first["expires"] = time.time() - 1
    host.rooms._save(room)
    restored = Rooms(host.directory / "rooms", host.rooms.authorized)
    host.rooms = restored
    room = restored.get(client.device["client_id"], config["id"])
    assert first["id"] in room["deliveries"]
    restored.message(client.device["client_id"], config["id"], "New instruction", "p1")
    await restored.start(client.device["client_id"], config["id"])
    await asyncio.wait_for(restored.tasks[config["id"]], 15)
    assert room["deliveries"][first["id"]]["status"] == "expired"
    assert any(
        d["recipient"] == "p1" and d["text"] == "New instruction" and d["status"] == "answered"
        for d in room["deliveries"].values()
    )


async def test_reply_and_delegations_commit_atomically_without_partial_delivery(mesh, monkeypatch):
    host, client, *_ = mesh[0]
    config = await configuration(mesh)
    await client.request("POST", "/rooms", json=config)
    room = host.rooms.get(client.device["client_id"], config["id"])
    p = room["participants"][0]
    d = next(d for d in room["deliveries"].values() if d["recipient"] == p["id"])
    previous_deliveries = set(room["deliveries"])
    original = host.rooms._route
    count = 0

    def interrupted(*args, **kwargs):
        nonlocal count
        result = original(*args, **kwargs)
        count += 1
        if count == 2:
            raise RuntimeError("Interrupted during reply transaction")
        return result

    monkeypatch.setattr(host.rooms, "_route", interrupted)
    job = {
        "id": uuid.uuid4().hex,
        "reply": {
            "message": "Findings",
            "to": "all",
            "done": True,
            "requests": [{"to": "p2", "task": "Review this change"}],
        },
    }
    with pytest.raises(RuntimeError):
        host.rooms._apply_reply(room, p, d, job)
    assert set(room["deliveries"]) == previous_deliveries
    assert host.rooms.member(room, p["id"]) is p
    restored = Rooms(host.directory / "rooms", host.rooms.authorized)
    assert set(restored.get(client.device["client_id"], room["id"])["deliveries"]) == previous_deliveries


async def test_offline_recipient_recovers_without_holding_healthy_team(mesh, monkeypatch):
    host, client, *_ = mesh[0]
    config = await configuration(mesh)
    await client.request("POST", "/rooms", json=config)
    original = Remote.request
    online = False

    async def disconnected(remote, method, path, **kwargs):
        if remote.address == mesh[1][1].address and path.startswith("/runner/") and not online:
            raise TimeoutError("Device offline")
        return await original(remote, method, path, **kwargs)

    monkeypatch.setattr(Remote, "request", disconnected)
    await client.request("POST", f"/rooms/{config['id']}/start", json={})
    room = host.rooms.get(client.device["client_id"], config["id"])

    async def healthy_completed():
        while not any(
            d["recipient"] in {"p1", "p2"} and d["kind"] == "assignment" and d["status"] == "answered"
            for d in room["deliveries"].values()
        ):
            await asyncio.wait(set(host.rooms.tasks.values()), timeout=0.01)

    await asyncio.wait_for(healthy_completed(), 5)
    assert not mesh[1][0].runners.jobs
    online = True
    for delivery in room["deliveries"].values():
        delivery["retry_at"] = 0
    host.rooms.wakes[room["id"]].set()
    await asyncio.wait_for(host.rooms.tasks[room["id"]], 15)
    assert room["status"] == "finished"


async def test_cross_host_patch_preview_apply_and_idempotent_confirmation(mesh):
    for host, client, root, _ in mesh[:2]:
        initial_repository(root / "project")
    config = await configuration(mesh, roles=[(0, "codex", ["code"]), (1, "gemini", ["test"])], mode="work")
    host, client, *_ = mesh[0]
    await client.request("POST", "/rooms", json=config)
    await client.request("POST", f"/rooms/{config['id']}/start", json={})
    await asyncio.wait_for(host.rooms.tasks[config["id"]], 15)
    room = await client.request("GET", f"/rooms/{config['id']}")
    source = next(
        d for d in room["deliveries"].values() if d["recipient"] == "p1" and d["kind"] == "assignment"
    )
    destination = mesh[1][2] / config["participants"][1]["project"]
    (destination / "agent-result.txt").unlink()  # Disposable fixture output, not user data.
    plan = await client.request(
        "POST", f"/rooms/{room['id']}/patch/preview", json={"run": source["run"], "target": "p2"}
    )
    assert plan["files"] == ["agent-result.txt"]
    assert not (destination / "agent-result.txt").exists()  # Preview does not apply.
    result = await client.request("POST", f"/rooms/{room['id']}/patch/apply", json={"plan": plan["plan"]})
    assert result["applied"] and (destination / "agent-result.txt").is_file()
    assert (
        await client.request("POST", f"/rooms/{room['id']}/patch/apply", json={"plan": plan["plan"]})
        == result
    )
    assert not (mesh[1][2] / "project/agent-result.txt").exists()
