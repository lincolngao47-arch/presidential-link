import asyncio
import json
import subprocess
import sys
import uuid

import pytest
import pytest_asyncio
from aiohttp import web

from presidential_link.agent import Agent
from presidential_link.client import Remote, RemoteError
from presidential_link.collaboration import Rooms
from presidential_link.providers import extract_reply, invocation, room_reply, task_prompt
from presidential_link.workspace import PROVIDERS


@pytest.fixture
def fake_tools(tmp_path, monkeypatch):
    """Real subprocesses and HTTP; substitute CLIs so tests never consume model quota."""
    import presidential_link.runners as module

    script = tmp_path / "provider.py"
    script.write_text("""
import json, os, sys, threading
import time
provider, mode = sys.argv[1:3]
prompt = sys.stdin.read()
if "WAIT_FOR_STOP" in prompt:
    threading.Event().wait()
if "CHAT_WORK_LOG" in prompt:
    print(json.dumps({"type":"item.started","item":{"id":"test-cmd","type":"command_execution",
          "status":"in_progress","command":"pytest -q","aggregated_output":"","exit_code":None}}),flush=True)
    print(json.dumps({"type":"item.completed","item":{"id":"internal","type":"reasoning",
          "text":"PRIVATE_REASONING_SENTINEL"}}),flush=True)
    time.sleep(2.5)
    print(json.dumps({"type":"item.completed","item":{"id":"test-cmd","type":"command_execution",
          "status":"completed","command":"pytest -q","aggregated_output":"12 passed\\nAPI_KEY=private-demo-value",
          "exit_code":0}}),flush=True)
if "SIMULATE_AUTH_FAILURE" in prompt:
    print("Authentication required: sign in on this host", file=sys.stderr)
    sys.exit(7)
pid = "p1" if "Your participant ID: p1" in prompt else "p2" if "Your participant ID: p2" in prompt else "p3"
assignment = prompt.split("Current assignment: ")[-1]
requests = []
if "ROUTE_TEST" in prompt and pid == "p1" and "Contribute to the objective" in assignment:
    requests = [{"to": "p2", "task": "Investigate REDSTONE and report a concrete finding."}]
if "CHAT_HANDOFF" in prompt and pid == "p1" and "Hand off focused" in assignment:
    requests = [{"to": "p2", "task": "Verify the Windows check."}]
if "CHAT_BLOCK" in prompt and provider == "gemini":
    print("Authentication required: sign in on this host", file=sys.stderr)
    sys.exit(7)
if "INVALID_RECIPIENT" in prompt:
    requests = [{"to": "p99", "task": "Unauthorized participant"}]
if mode == "work":
    open("agent-result.txt", "w").write("isolated worktree change")
reply = {"message": f"{pid} contribution: " + ("REDSTONE checked" if "REDSTONE" in prompt else "findings shared"),
         "to": "all", "done": True, "requests": requests}
if "CHAT_WORK_LOG" in prompt:
    reply["message"] = f"Shared notes present: {'NOTES_SENTINEL' in prompt}. Model: {sys.argv[3]}."
if "CHAT_EDIT" in prompt and mode == "discuss":
    reply["attention"] = {"kind": "edit", "text": "Create the fixture result file"}
if "CHAT_MAJOR" in prompt and mode == "discuss":
    reply["attention"] = {"kind": "major", "text": "Replace the fixture storage format",
                          "why": "Test new format", "impact": "Old readers", "rollback": "Restore the snapshot"}
if "ECHO_INBOX_TEST" in prompt and pid == "p1":
    reply.update(message="FRESH_VALUE=73KQ8R2M", to="p2")
elif "ECHO_INBOX_TEST" in prompt and pid == "p2":
    reply.update(message="ACK_CODE=73KQ8R2M" if "FRESH_VALUE=73KQ8R2M" in prompt else "NO_CODE", to="p1")
text = json.dumps(reply)
if provider == "codex":
    print(json.dumps({"type": "thread.started", "thread_id": "fake-codex-session"}))
    print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": text}}))
elif provider == "gemini":
    print(json.dumps({"response": text, "stats": {}}))
elif provider == "claude":
    print(json.dumps({"result": text, "is_error": False}))
else:
    print(json.dumps({"event": "result", "result": {"response": text, "status": "SUCCESS"}}))
""")
    monkeypatch.setattr(module, "resolve_tool", lambda provider: sys.executable)
    monkeypatch.setattr(
        module,
        "invocation",
        lambda provider, executable, mode, prompt, model="": (
            [sys.executable, str(script), provider, mode, model],
            prompt.encode(),
        ),
    )


@pytest_asyncio.fixture
async def mesh(tmp_path, fake_tools):
    hosts = []
    for index in range(3):
        shared = tmp_path / f"shared-{index}"
        shared.mkdir()
        (shared / "project").mkdir()
        agent = Agent(tmp_path / f"state-{index}", shared, f"Host {index}")
        runner = web.AppRunner(agent.app, access_log=None, shutdown_timeout=1)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0, ssl_context=agent.ssl_context)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        client = Remote({"address": f"https://127.0.0.1:{port}", "fingerprint": agent.fingerprint})
        await client.pair(agent.trust.open_pairing())
        hosts.append((agent, client, shared, runner))
    try:
        yield hosts
    finally:
        # Coordinator host shuts down first, while participant hosts can still cancel jobs.
        for agent, client, shared, runner in hosts:
            await runner.cleanup()
            await client.close()


async def room_configuration(mesh, objective="ROUTE_TEST", maximum=8):
    identity = uuid.uuid4().hex
    participants = []
    for index, provider in enumerate(["codex", "gemini", "antigravity"], 1):
        agent, client, _, _ = mesh[index - 1]
        grant = await client.request(
            "POST",
            "/runner/grants",
            json={
                "room": identity,
                "participant": f"p{index}",
                "provider": provider,
                "mode": "discuss",
                "project": "project",
            },
        )
        participants.append(
            {
                **grant,
                "id": f"p{index}",
                "name": provider,
                "device_name": agent.name,
                "device_id": agent.id,
                "provider": provider,
                "mode": "discuss",
                "role": "Implementer" if index == 1 else "Reviewer",
                "fingerprint": agent.fingerprint,
                "address": client.address,
            }
        )
    return {
        "id": identity,
        "title": "Cross-device task",
        "objective": objective,
        "participants": participants,
        "max_turns": maximum,
        "timeout": 10,
    }


def test_cli_adapters_keep_native_permission_boundaries():
    for provider in PROVIDERS:
        for mode in ["discuss", "work"]:
            command, stdin = invocation(provider, "/provider", mode, "task with `shell` and $(literal)")
            assert command[0] == "/provider"
            assert not any("dangerously" in flag or flag == "--yolo" for flag in command)
            assert "task with" not in " ".join(command)
            assert b"task with" in stdin
    assert "read-only" in invocation("codex", "codex", "discuss", "x")[0]
    assert invocation("codex", "codex", "discuss", "x", "model-example")[0][-3:] == [
        "--model", "model-example", "-"
    ]
    assert "workspace-write" in invocation("codex", "codex", "work", "x")[0]
    with pytest.raises(ValueError):
        invocation("unknown", "x", "work", "x")


@pytest.mark.parametrize(
    "provider,envelope",
    [
        ("gemini", {"error": {"message": "auth required"}}),
        ("claude", {"is_error": True, "result": "permission denied"}),
        ("antigravity", {"event": "result", "result": {"status": "ERROR", "error": "denied"}}),
        ("codex", {"type": "turn.failed", "error": {"message": "denied"}}),
    ],
)
def test_provider_failure_envelopes(provider, envelope):
    with pytest.raises(ValueError):
        extract_reply(provider, json.dumps(envelope))


def test_message_protocol_rejects_invalid_requests():
    assert room_reply("A plain response")["unstructured"]
    with pytest.raises(ValueError):
        room_reply(json.dumps({"message": "x", "requests": [{"to": "p2", "task": 123}]}))


async def test_cross_device_team_routes_messages_and_survives_controller_disconnect(mesh):
    coordinator, client, _, _ = mesh[0]
    configuration = await room_configuration(mesh)
    created = await client.request("POST", "/rooms", json=configuration)
    assert all("token" not in participant for participant in created["participants"])
    await client.request("POST", f"/rooms/{created['id']}/start", json={})
    await client.close()  # The host coordinates without its controller UI or WebSocket.
    await asyncio.wait_for(coordinator.rooms.tasks[created["id"]], 15)
    await client.start_http()
    result = await client.request("GET", f"/rooms/{created['id']}")
    assert result["status"] == "finished"
    assert 4 <= result["turns"] <= 8
    assert any(event["kind"] == "assignment" and event["to"] == "p2" for event in result["events"])
    assert any(event["sender"] == "p2" and "REDSTONE checked" in event["text"] for event in result["events"])
    assert {"p1", "p2", "p3"}.issubset(
        {event["sender"] for event in result["events"] if event["kind"] == "message"}
    )
    assert all(not agent.runners.tasks for agent, *_ in mesh)


async def test_next_agent_waits_for_pending_inbox_delivery(mesh, monkeypatch):
    coordinator, client, _, _ = mesh[0]
    config = await room_configuration(mesh, objective="ECHO_INBOX_TEST", maximum=2)
    config["participants"] = config["participants"][:2]
    config["concurrency"] = 1
    deliver = coordinator.rooms._deliver

    async def delayed_delivery(room, pid):
        if pid == "p2" and any(
            d["recipient"] == pid and d["kind"] == "message" and d["status"] == "queued"
            for d in room["deliveries"].values()
        ):
            await asyncio.sleep(0.15)
        await deliver(room, pid)

    monkeypatch.setattr(coordinator.rooms, "_deliver", delayed_delivery)
    room = await client.request("POST", "/rooms", json=config)
    await client.request("POST", f"/rooms/{room['id']}/start", json={})
    await asyncio.wait_for(coordinator.rooms.tasks[room["id"]], 12)
    result = await client.request("GET", f"/rooms/{room['id']}")
    assert result["turns"] == 2
    assert any(e["sender"] == "p2" and e["text"] == "ACK_CODE=73KQ8R2M" for e in result["events"])


async def test_scoped_runner_token_cannot_control_machine_or_other_jobs(mesh):
    config = await room_configuration(mesh)
    participant = config["participants"][1]
    scoped = Remote({"id": participant["device_id"], **participant})
    try:
        for path in ["/info", "/files", "/rooms", "/controllers"]:
            with pytest.raises(RemoteError):
                await scoped.request("GET", path)
        run = {"id": uuid.uuid4().hex, "grant": participant["grant"], "prompt": "test request", "timeout": 10}
        first = await scoped.request("POST", "/runner/jobs", json=run)
        second = await scoped.request("POST", "/runner/jobs", json=run)
        assert first["id"] == second["id"]
        with pytest.raises(RemoteError):
            await scoped.request("POST", "/runner/jobs", json={**run, "prompt": "changed"})
        wrong = {**run, "id": uuid.uuid4().hex, "grant": config["participants"][0]["grant"]}
        with pytest.raises(RemoteError):
            await scoped.request("POST", "/runner/jobs", json=wrong)
    finally:
        await scoped.close()


async def test_turn_budget_and_explicit_followup(mesh):
    agent, client, _, _ = mesh[0]
    config = await room_configuration(mesh, objective="Discuss", maximum=3)
    await client.request("POST", "/rooms", json=config)
    await client.request("POST", f"/rooms/{config['id']}/start", json={})
    await asyncio.wait_for(agent.rooms.tasks[config["id"]], 15)
    result = await client.request("GET", f"/rooms/{config['id']}")
    assert result["status"] == "turn_limit" and result["turns"] == 3
    await client.request("POST", f"/rooms/{config['id']}/start", json={"extra_turns": 1})
    await asyncio.wait_for(agent.rooms.tasks[config["id"]], 10)
    assert (await client.request("GET", f"/rooms/{config['id']}"))["status"] == "finished"


async def test_auth_failure_blocks_and_never_retries_automatically(mesh):
    agent, client, _, _ = mesh[0]
    config = await room_configuration(mesh, objective="SIMULATE_AUTH_FAILURE")
    await client.request("POST", "/rooms", json=config)
    await client.request("POST", f"/rooms/{config['id']}/start", json={})
    await asyncio.wait_for(agent.rooms.tasks[config["id"]], 10)
    room = await client.request("GET", f"/rooms/{config['id']}")
    assert room["status"] == "blocked"
    assert any("Authentication required" in event["text"] for event in room["events"])
    assert room["turns"] == 3


async def test_unselected_delegation_is_rejected(mesh):
    agent, client, _, _ = mesh[0]
    config = await room_configuration(mesh, objective="INVALID_RECIPIENT")
    await client.request("POST", "/rooms", json=config)
    await client.request("POST", f"/rooms/{config['id']}/start", json={})
    await asyncio.wait_for(agent.rooms.tasks[config["id"]], 10)
    room = await client.request("GET", f"/rooms/{config['id']}")
    assert room["status"] == "blocked"
    assert any("not selected" in event["text"] for event in room["events"])


async def test_stop_cancels_real_child_processes(mesh):
    agent, client, _, _ = mesh[0]
    config = await room_configuration(mesh, objective="WAIT_FOR_STOP")
    config["concurrency"] = 3  # Explicitly exercise cancellation of parallel jobs.
    await client.request("POST", "/rooms", json=config)
    await client.request("POST", f"/rooms/{config['id']}/start", json={})
    # Long-poll the durable state rather than waiting an arbitrary fixed interval.
    started = asyncio.Event()

    async def observe():
        while not all(a.runners.processes for a, *_ in mesh):
            await asyncio.wait(set(agent.rooms.tasks.values()), timeout=0.01)
        started.set()

    await asyncio.wait_for(observe(), 5)
    stopped = await client.request("POST", f"/rooms/{config['id']}/stop", json={})
    assert stopped["status"] == "cancelled"
    assert all(not a.runners.processes for a, *_ in mesh)
    assert all(all(job["status"] == "cancelled" for job in a.runners.jobs.values()) for a, *_ in mesh)


async def test_work_mode_changes_only_its_worktree(mesh):
    agent, client, root, _ = mesh[0]
    project = root / "project"

    def git(*args):
        subprocess.run(["git", "-C", str(project), *args], check=True, capture_output=True)

    git("init")
    (project / "main.txt").write_text("initial")
    git("add", "main.txt")
    git("-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-m", "Initial")
    (project / "main.txt").write_text("user's uncommitted work")
    grant = await client.request(
        "POST",
        "/runner/grants",
        json={
            "room": uuid.uuid4().hex,
            "participant": "p1",
            "provider": "codex",
            "mode": "work",
            "project": "project",
        },
    )
    job = await client.request(
        "POST",
        "/runner/jobs",
        json={"id": uuid.uuid4().hex, "grant": grant["grant"], "prompt": "work", "timeout": 10},
    )
    await asyncio.wait_for(agent.runners.tasks[job["id"]], 5)
    assert (root / grant["project"] / "agent-result.txt").read_text() == "isolated worktree change"
    assert not (project / "agent-result.txt").exists()
    assert (project / "main.txt").read_text() == "user's uncommitted work"


async def test_room_ownership_expiry_and_restart(mesh):
    agent, client, _, _ = mesh[0]
    config = await room_configuration(mesh)
    await client.request("POST", "/rooms", json=config)
    owner = client.device["client_id"]
    with pytest.raises(PermissionError):
        agent.rooms.get("another-controller", config["id"])
    room = agent.rooms.get(owner, config["id"])
    room["status"] = "running"
    agent.rooms._save(room)
    reloaded = Rooms(agent.directory / "rooms", lambda owner: True)
    assert reloaded.get(owner, config["id"])["status"] == "interrupted"
    assert not reloaded.tasks
    reloaded.get(owner, config["id"])["participants"][0]["expires"] = 0
    with pytest.raises(ValueError, match="expired"):
        await reloaded.start(owner, config["id"])


def test_direct_messages_and_credentials_not_in_prompt():
    room = {
        "objective": "Task",
        "participants": [
            {
                "id": "p1",
                "name": "Codex",
                "provider": "codex",
                "role": "Reviewer",
                "mode": "discuss",
                "device_name": "Mini",
                "token": "SECRET",
            }
        ],
        "events": [
            {"kind": "message", "sender": "p2", "to": "p3", "text": "PRIVATE_FOR_P3"},
            {"kind": "message", "sender": "user", "to": "all", "text": "SHARED"},
        ],
    }
    prompt = task_prompt(room, room["participants"][0], "Review")
    assert "SECRET" not in prompt and "PRIVATE_FOR_P3" not in prompt and "SHARED" in prompt


async def create_team_chat(mesh):
    members = []
    devices = {}
    specs = [
        ("Planner", "Mac-mini", "codex"),
        ("WindowsTester", "Windows", "gemini"),
        ("Reviewer", "Review", "antigravity"),
    ]
    for (agent, client, _, _), (name, team, provider) in zip(mesh, specs):
        team_data = await client.request(
            "POST",
            "/team/agents",
            json={"name": name, "job": f"{name} job", "provider": provider},
        )
        member = team_data["agents"][0]
        devices[agent.id] = client.device
        members.append(
            {
                "id": member["id"],
                "device_id": agent.id,
                "name": name,
                "device": agent.name,
                "provider": provider,
                "job": member["job"],
                "team": f"{team} team",
                "handle": name,
                "team_handle": team,
                "project": "project",
                "representative": True,
            }
        )
    lead = mesh[0][1]
    chat = await lead.request(
        "POST",
        "/chats",
        json={
            "title": "Team Lead",
            "id": uuid.uuid4().hex,
            "members": members,
            "lead": members[0]["id"],
            "primary": True,
        },
    )
    return lead, "/chats/" + chat["id"], devices


async def run_chat(client, path, devices, text, reply_to=None):
    from presidential_link.chat_client import advance

    identity = uuid.uuid4().hex
    data = {"id": identity, "text": text, "reply_to": reply_to}
    await client.request("POST", path + "/send", json=data)
    chat = await client.request("POST", path + "/send", json=data)
    await advance(client, chat, devices)
    return await wait_chat(client, path, identity)


async def wait_chat(client, path, identity):
    async with asyncio.timeout(20):
        while True:
            state = await client.request("GET", path)
            request = next(r for r in state["requests"] if r["id"] == identity)
            if request["status"] not in {"draft", "preparing", "running", "waiting_network"}:
                return request
            await asyncio.sleep(0.1)


@pytest.mark.asyncio
async def test_team_chat_reuses_rooms_for_default_lead_handoff_reply_and_reopen(mesh):
    from presidential_link.chats import Chats

    lead, path, devices = await create_team_chat(mesh)
    first = await run_chat(lead, path, devices, "Say hello")
    assert first["status"] == "finished"
    assert first["room"]["turns"] == 1
    assert first["room"]["max_turns"] == 4
    assert not any("token" in p for p in first["room"]["participants"])
    handoff = await run_chat(lead, path, devices, "CHAT_HANDOFF")
    events = handoff["room"]["events"]
    assert any(e["kind"] == "assignment" and e["sender"] == "p1" and e["to"] == "p2" for e in events)
    assert handoff["room"]["turns"] == 3
    answer = next(e for e in events if e["kind"] == "message" and e["sender"] == "p2")
    reply = await run_chat(lead, path, devices, "What did you check?", answer["id"])
    assert reply["targets"] == [handoff["members"][1]["id"]]
    assert reply["quote"] == answer["text"]
    assert await lead.request("GET", "/rooms") == []
    agent = mesh[0][0]
    agent.chats = Chats(agent.directory / "chats", agent.rooms)
    assert len((await lead.request("GET", path))["requests"]) == 3


@pytest.mark.asyncio
async def test_team_chat_dnd_keeps_independent_work_and_lists_skip_impact(mesh):
    lead, path, devices = await create_team_chat(mesh)
    await lead.request("POST", path + "/settings", json={"quiet": True})
    request = await run_chat(lead, path, devices, "@Windows @Reviewer CHAT_BLOCK")
    step = next(item for item in request["attention"] if item["kind"] == "sign_in")
    assert any(e["kind"] == "message" and e["sender"] == "p2" for e in request["room"]["events"])
    # Install a genuine queued dependency on the failed Windows delivery, then preview the skip.
    room = mesh[0][0].rooms.rooms[request["id"]]
    affected_id = mesh[0][0].rooms._route(
        room,
        "user",
        "p2",
        "Use the Windows result",
        "assignment",
        depends_on=[step["delivery"]],
    )[0]
    chat = await lead.request("GET", path)
    assert chat["quiet"] is True
    step = next(item for item in chat["requests"][0]["attention"] if item["kind"] == "sign_in")
    assert step["affected"] == [{"id": affected_id, "text": "Use the Windows result"}]
    with pytest.raises(RemoteError, match="Dependent work changed"):
        await lead.request("POST", path + "/decision", json={"step": step["id"], "decision": "skip"})
    state = await lead.request(
        "POST",
        path + "/decision",
        json={"step": step["id"], "decision": "skip", "affected": [affected_id]},
    )
    assert state["requests"][0]["room"]["deliveries"][affected_id]["status"] == "cancelled"
    state = await lead.request("POST", path + "/settings", json={"quiet": False})
    assert not state["quiet"]
    assert state["requests"][0]["attention"][0]["decision"]["decision"] == "skip"


@pytest.mark.asyncio
async def test_team_chat_authorizes_one_scoped_edit_and_requires_major_confirmation(mesh):
    from presidential_link.chat_client import advance

    agent, _, root, _ = mesh[0]
    project = root / "project"
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(project),
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "--allow-empty",
            "-qm",
            "Initial",
        ],
        check=True,
    )
    lead, path, devices = await create_team_chat(mesh)
    edit = await run_chat(lead, path, devices, "CHAT_EDIT")
    att = edit["attention"][0]
    await lead.request("POST", path + "/decision", json={"step": att["id"], "decision": "deny"})
    assert not any(job["branch"] for job in agent.runners.jobs.values())
    second = await run_chat(lead, path, devices, "CHAT_EDIT again")
    data = {"step": second["attention"][0]["id"], "decision": "allow", "run_id": uuid.uuid4().hex}
    await lead.request("POST", path + "/decision", json=data)
    state = await lead.request("POST", path + "/decision", json={**data, "run_id": uuid.uuid4().hex})
    assert len([request for request in state["requests"] if request["approved"]]) == 1
    await advance(lead, state, devices)
    approved = await wait_chat(lead, path, data["run_id"])
    assert approved["status"] == "finished"
    assert approved["room"]["turns"] == 1
    assert len([job for job in agent.runners.jobs.values() if job["branch"]]) == 1
    assert not (project / "agent-result.txt").exists()
    result = await lead.request("POST", path + "/artifact", json={"id": data["run_id"]})
    assert "+isolated worktree change" in result["preview"]
    with pytest.raises(RemoteError, match="one run"):
        await lead.request(
            "POST",
            "/runner/jobs",
            json={
                "id": uuid.uuid4().hex,
                "grant": data["run_id"],
                "prompt": "Different work",
            },
        )
    major = await run_chat(lead, path, devices, "CHAT_MAJOR")
    with pytest.raises(RemoteError, match="explicitly approve"):
        await lead.request(
            "POST",
            path + "/decision",
            json={
                "step": major["attention"][0]["id"],
                "decision": "allow",
                "run_id": uuid.uuid4().hex,
            },
        )


@pytest.mark.asyncio
async def test_team_chat_work_log_streams_commands_and_keeps_provider_internals_out(mesh):
    from presidential_link.chat_client import advance

    lead, path, devices = await create_team_chat(mesh)
    settings = {"notes": "NOTES_SENTINEL", "model": "model-fixture"}
    configured = await lead.request("POST", path + "/settings", json=settings)
    assert all(configured[key] == value for key, value in settings.items())
    identity = uuid.uuid4().hex
    chat = await lead.request(
        "POST",
        path + "/send",
        json={"id": identity, "text": "CHAT_WORK_LOG"},
    )
    chat = await lead.request("POST", path + "/settings", json={"notes": "Edited later", "model": ""})
    await advance(lead, chat, devices)
    async with asyncio.timeout(12):
        while True:
            work = await lead.request("POST", path + "/work", json={"id": identity})
            runs = [run for run in work["runs"] if run["activity"]]
            if runs:
                break
            await asyncio.sleep(0.1)
    assert runs[0]["activity"][0]["command"] == "pytest -q"
    assert runs[0]["activity"][0]["status"] == "in_progress"
    summary = next(chat for chat in await lead.request("GET", "/chats") if path.endswith(chat["id"]))
    assert summary["status"] == "Working"
    assert summary["agent_status"] == {configured["lead"]: "Working"}
    assert "requests" not in summary
    await wait_chat(lead, path, identity)
    summary = next(chat for chat in await lead.request("GET", "/chats") if path.endswith(chat["id"]))
    assert summary["status"] == "Done"
    work = await lead.request("POST", path + "/work", json={"id": identity})
    output = work["runs"][0]["activity"][0]
    assert work["runs"][0]["model"] == "model-fixture"
    assert work["runs"][0]["session_id"] == "fake-codex-session"
    assert output["exit_code"] == 0 and "12 passed" in output["output"]
    assert "private-demo-value" not in str(work)
    assert "PRIVATE_REASONING_SENTINEL" not in str(work)
    public = await lead.request("GET", path)
    assert public["notes"] == "Edited later" and not public["model"]
    assert any("Shared notes present: True. Model: model-fixture." in event["text"]
               for event in public["requests"][0]["room"]["events"])
    assert all("work" not in delivery for delivery in public["requests"][0]["room"]["deliveries"].values())
