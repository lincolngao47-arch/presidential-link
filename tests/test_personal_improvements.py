import asyncio
import json
import socket

import pytest
from test_collaboration import fake_tools as fake_tools
from test_collaboration import mesh as mesh
from test_device_teams import configuration

from presidential_link.client import BandwidthLimiter, Remote, Store
from presidential_link.diagnostics import probe_endpoint
from presidential_link.hosting import ManagedHost
from presidential_link.providers import task_prompt
from presidential_link.workspace import skill_requirements


def test_project_clone_mapping_preserves_individual_paths(tmp_path):
    store = Store(tmp_path)
    store.data["devices"] = [{"id": "mini"}, {"id": "pc"}]
    first = store.map_project("Example", "mini", "projects/example")
    store.map_project("example", "pc", "Code/example")
    updated = store.map_project("Example", "mini", "src/example")
    assert updated["id"] == first["id"]
    assert Store(tmp_path).project_mapping("EXAMPLE") == {"mini": "src/example", "pc": "Code/example"}
    with pytest.raises(ValueError):
        store.map_project("Example", "unknown", ".")


def test_skill_requirements_check_presence_without_executing(tmp_path):
    skill = tmp_path / ".agents/skills/check"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("Do a thing")
    (skill / "helper.py").write_text("raise RuntimeError('must never execute')")
    manifest = skill / "requirements.json"
    manifest.write_text(
        json.dumps({"commands": ["presidential-tool-that-does-not-exist"], "files": ["helper.py"]})
    )
    result = skill_requirements(tmp_path)["skills"][0]
    assert result["status"] == "missing" and result["files"][0]["available"]
    manifest.write_text(json.dumps({"files": ["../../../outside"]}))
    assert skill_requirements(tmp_path)["skills"][0]["status"] == "invalid"
    manifest.write_text(json.dumps({"commands": ["python -c evil"]}))
    assert skill_requirements(tmp_path)["skills"][0]["status"] == "invalid"


async def test_shared_transfer_limiter_serializes_reservations(monkeypatch):
    calls = []
    original = asyncio.sleep

    async def sleep(seconds):
        calls.append(seconds)
        await original(0)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    limiter = BandwidthLimiter(512)
    await asyncio.gather(limiter.pace(512 * 1024), limiter.pace(256 * 1024))
    assert calls == [1, 0.5]
    limiter.kib_per_second = 0
    await limiter.pace(1)
    assert calls[-1] == 0.025


async def test_diagnostic_routes_are_authenticated_and_read_only(linked):
    agent, client, root = linked
    await client.connect()
    assert (await client.request("GET", "/info"))["usage_controls"]
    assert "listeners" in await client.request("GET", "/workspace/previews")
    assert (await client.request("POST", "/skills/check", json={"project": "."}))["skills"] == []
    unauthenticated = Remote({"address": client.address, "fingerprint": agent.fingerprint})
    try:
        with pytest.raises(Exception, match="[Aa]uth|credential|token"):
            await unauthenticated.request("GET", "/network/doctor")
    finally:
        await unauthenticated.close()
    assert not list(root.iterdir())


@pytest.mark.parametrize("concurrency", [1, 3])
async def test_concurrency_limit_and_usage_observation(mesh, monkeypatch, concurrency):
    agent, client, *_ = mesh[0]
    data = await configuration(mesh)
    data.update(concurrency=concurrency, context_chars=4000)
    await client.request("POST", "/rooms", json=data)
    original = agent.rooms._turn
    active = peak = 0

    async def observed(*args):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        try:
            await asyncio.sleep(0.03)
            return await original(*args)
        finally:
            active -= 1

    monkeypatch.setattr(agent.rooms, "_turn", observed)
    await client.request("POST", f"/rooms/{data['id']}/start", json={})
    await asyncio.wait_for(agent.rooms.tasks[data["id"]], 15)
    result = await client.request("GET", f"/rooms/{data['id']}")
    assert result["status"] == "finished"
    assert peak == concurrency
    observation = result["usage_observation"]
    assert observation["prepared_runs"] == 7
    assert observation["codex_prompt_chars"] > 0
    assert all("prompt" not in d for d in result["deliveries"].values())


async def test_compact_history_preserves_assignment_and_hides_unaddressed_messages(mesh):
    agent, client, *_ = mesh[0]
    data = await configuration(mesh)
    data["context_chars"] = 4000
    await client.request("POST", "/rooms", json=data)
    room = agent.rooms.rooms[data["id"]]
    room["events"].extend(
        [
            {"sender": "user", "kind": "message", "to": "p1", "text": "x" * 20000},
            {"sender": "p3", "kind": "message", "to": "p4", "text": "PRIVATE_OTHER_TEAM"},
        ]
    )
    prompt = task_prompt(room, room["participants"][0], "EXACT_CURRENT_ASSIGNMENT")
    assert "EXACT_CURRENT_ASSIGNMENT" in prompt and "PRIVATE_OTHER_TEAM" not in prompt
    history = prompt.split("Shared conversation (JSON):\n")[1].split("\nCurrent assignment:")[0]
    assert len(history) <= 4000
    invalid = dict(data, id="f" * 32, concurrency=0)
    with pytest.raises(Exception, match="concurrent"):
        await client.request("POST", "/rooms", json=invalid)


async def test_managed_host_survives_manager_reload_and_stops_only_owned_process(tmp_path):
    host = ManagedHost(tmp_path)
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    try:
        host.start(listen="127.0.0.1", port=port, root=tmp_path, name="Disposable host")
        for _ in range(150):
            if "Listening:" in host.output():
                break
            await asyncio.sleep(0.05)
        assert "Listening:" in host.output()
        reopened = ManagedHost(tmp_path)
        assert reopened.process().pid == host.process().pid
        with pytest.raises(ValueError, match="already running"):
            reopened.start(listen="127.0.0.1", port=port, root=tmp_path, name="Duplicate")
        assert (await probe_endpoint(f"https://127.0.0.1:{port}"))["tcp_reachable"]
        record = json.loads(host.record.read_text())
        host.record.write_text(json.dumps(dict(record, created=record["created"] + 100)))
        assert reopened.process() is None  # PID reuse / ownership mismatch must never kill another process.
        host.record.write_text(json.dumps(record))
        reopened.stop()
        assert host.process() is None
    finally:
        host.stop()
