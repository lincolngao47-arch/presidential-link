import asyncio
import time
import uuid

import pytest
from test_collaboration import fake_tools as fake_tools
from test_collaboration import mesh as mesh

from presidential_link.client import RemoteError
from presidential_link.mailbox import Mailbox
from presidential_link.providers import task_prompt


async def configuration(mesh, roles=None, mode="discuss"):
    identity = uuid.uuid4().hex
    participants = []
    choices = roles or [
        (0, "codex", ["plan", "code"]),
        (0, "gemini", ["review", "test"]),
        (1, "codex", ["plan"]),
        (1, "gemini", ["review", "test"]),
    ]
    for index, (host, provider, caps) in enumerate(choices, 1):
        agent, client, _, _ = mesh[host]
        inventory = await client.request(
            "POST",
            "/team/agents",
            json={
                "name": f"Agent {index}",
                "job": ", ".join(caps),
                "provider": provider,
                "capabilities": caps,
            },
        )
        registered = inventory["agents"][-1]
        grant = await client.request(
            "POST",
            "/runner/grants",
            json={
                "room": identity,
                "participant": f"p{index}",
                "provider": provider,
                "mode": mode,
                "project": "project",
                "agent_id": registered["id"],
            },
        )
        participants.append(
            {
                **grant,
                "id": f"p{index}",
                "name": registered["name"],
                "role": registered["job"],
                "provider": provider,
                "mode": mode,
                "address": client.address,
                "fingerprint": agent.fingerprint,
                "device_id": agent.id,
                "device_name": agent.name,
            }
        )
    groups = []
    for device in dict.fromkeys(p["device_id"] for p in participants):
        members = [p for p in participants if p["device_id"] == device]
        groups.append(
            {
                "device_id": device,
                "name": members[0]["device_name"] + " team",
                "responsibility": "Development" if not groups else "Specialist checks",
                "representative": members[0]["id"],
            }
        )
    return {
        "id": identity,
        "title": "Device teams",
        "objective": "Collaborate within and across teams",
        "participants": participants,
        "groups": groups,
        "max_turns": 12,
        "timeout": 10,
    }


async def test_hierarchy_and_live_runner_membership(mesh):
    agent, client, *_ = mesh[0]
    data = await configuration(mesh)
    room = await client.request("POST", "/rooms", json=data)
    assert [g["members"] for g in room["groups"]] == [["p1", "p2"], ["p3", "p4"]]
    assert [g["representative"] for g in room["groups"]] == ["p1", "p3"]
    await client.request("POST", f"/rooms/{room['id']}/start", json={})
    await asyncio.wait_for(agent.rooms.tasks[room["id"]], 15)
    result = await client.request("GET", f"/rooms/{room['id']}")
    assert result["status"] == "finished"
    assert result["turns"] == 7  # Four individual turns, two representatives, final synthesis.
    assert all(d["receipt"]["id"] == d["id"] for d in result["deliveries"].values())
    assert all("token" not in p for p in result["participants"])


async def test_every_communication_path_and_representative_notices(mesh):
    agent, client, *_ = mesh[0]
    config = await configuration(mesh)
    await client.request("POST", "/rooms", json=config)
    room = agent.rooms.get(client.device["client_id"], config["id"])

    def routed(sender, target, kind="message", **kwargs):
        keys = agent.rooms._route(room, sender, target, "specific finding", kind, **kwargs)
        return {room["deliveries"][key]["recipient"] for key in keys}

    assert routed("p1", "p2") == {"p2"}
    assert routed("p2", "g1") == {"p1", "p2"}
    assert routed("p1", "g2") == {"p3"}
    assert routed("p2", "p4") == {"p4"}
    assert any(e["kind"] == "notice" and e["to"] == "p1" for e in room["events"])
    assert any(e["kind"] == "notice" and e["to"] == "p3" for e in room["events"])
    assert routed("p2", "g2", "assignment", requires=["test"]) == {"p4"}
    assert routed("user", "all", "assignment") == {"p1", "p3"}
    assert routed("user", "all", "assignment", broadcast=True) == {"p1", "p2", "p3", "p4"}
    with pytest.raises(ValueError, match="eligible"):
        routed("p1", "g2", "assignment", requires=["gpu"])
    with pytest.raises(ValueError, match="eligible"):
        routed("p1", "g2", "assignment", requires=["test"], verified=True)
    for _ in range(3):
        routed("p1", "p2", "assignment")
    with pytest.raises(ValueError, match="cycle"):
        routed("p1", "p2", "assignment")


def test_mailbox_ack_dedup_order_and_restart(tmp_path):
    grant = {"id": uuid.uuid4().hex, "room": uuid.uuid4().hex, "participant": "p1"}
    mailbox = Mailbox(tmp_path)

    def message(sequence, kind="assignment"):
        return {
            "id": uuid.uuid4().hex,
            "room": grant["room"],
            "recipient": "p1",
            "sequence": sequence,
            "kind": kind,
            "text": "Do the assigned task",
            "expires": time.time() + 60,
        }

    second, first = message(2), message(1)
    assert mailbox.receive(grant, second)["status"] == "queued"
    assert mailbox.receive(grant, first)["status"] == "delivered"
    assert mailbox.receive(grant, second)["status"] == "delivered"
    assert len(mailbox.load(grant)["messages"]) == 2
    restored = Mailbox(tmp_path)
    assert restored.receive(grant, first)["id"] == first["id"]
    with pytest.raises(ValueError, match="different content"):
        restored.receive(grant, {**first, "text": "changed"})
    run = uuid.uuid4().hex
    restored.begin(grant, first["id"], run)
    restored.begin(grant, first["id"], run)
    with pytest.raises(ValueError, match="different run"):
        restored.begin(grant, first["id"], uuid.uuid4().hex)
    third = message(3)
    third["expires"] = time.time() - 1
    assert restored.receive(grant, third)["status"] == "expired"
    assert restored.receive(grant, message(4, "message"))["status"] == "delivered"


async def test_registered_capability_evidence_and_runner_enforcement(mesh):
    host, client, *_ = mesh[0]
    config = await configuration(mesh)
    p = config["participants"][1]
    with pytest.raises(RemoteError, match="lacks"):
        await client.request(
            "POST",
            "/runner/jobs",
            json={"id": uuid.uuid4().hex, "grant": p["grant"], "prompt": "test", "requires": ["gpu"]},
        )
    with pytest.raises(RemoteError, match="evidence"):
        await client.request(
            "POST",
            "/runner/jobs",
            json={
                "id": uuid.uuid4().hex,
                "grant": p["grant"],
                "prompt": "test",
                "requires": ["review"],
                "evidence_required": True,
            },
        )
    job = await client.request(
        "POST", "/runner/jobs", json={"id": uuid.uuid4().hex, "grant": p["grant"], "prompt": "Review"}
    )
    await asyncio.wait_for(host.runners.tasks[job["id"]], 5)
    result = await client.request(
        "POST",
        f"/team/agents/{p['agent_id']}/evidence",
        json={
            "run": job["id"],
            "capabilities": ["review"],
            "note": "Reviewed the concrete output and checks",
        },
    )
    assert "review" in [
        e["capability"] for e in next(a for a in result["agents"] if a["id"] == p["agent_id"])["evidence"]
    ]
    new_grant = await client.request(
        "POST",
        "/runner/grants",
        json={
            "room": config["id"],
            "participant": "p2",
            "provider": "gemini",
            "mode": "discuss",
            "project": "project",
            "agent_id": p["agent_id"],
        },
    )
    assert "review" in new_grant["verified_capabilities"]
    await client.request(
        "POST",
        "/team/agents",
        json={
            "id": p["agent_id"],
            "name": "Reviewer",
            "job": "Review",
            "provider": "gemini",
            "capabilities": ["review"],
            "enabled": False,
        },
    )
    assert not host.runners.valid(host.runners.grants[new_grant["grant"]])


async def test_delivery_retry_after_lost_ack_never_duplicates_work(mesh, monkeypatch):
    from presidential_link.client import Remote

    agent, client, *_ = mesh[0]
    config = await configuration(mesh)
    await client.request("POST", "/rooms", json=config)
    original = Remote.request
    dropped = set()

    async def unreliable(remote, method, path, **kwargs):
        result = await original(remote, method, path, **kwargs)
        if path == "/runner/jobs" and method == "POST" and kwargs["json"]["id"] not in dropped:
            dropped.add(kwargs["json"]["id"])
            raise TimeoutError("Response lost after job accepted")
        return result

    monkeypatch.setattr(Remote, "request", unreliable)
    await client.request("POST", f"/rooms/{config['id']}/start", json={})
    await asyncio.wait_for(agent.rooms.tasks[config["id"]], 25)
    room = await client.request("GET", f"/rooms/{config['id']}")
    assert room["status"] == "finished"
    jobs = [job for host, *_ in mesh for job in host.runners.jobs.values()]
    assert len(jobs) == room["turns"] == 7
    assert len({job["delivery"] for job in jobs}) == 7


async def test_group_and_individual_controls_and_visibility(mesh):
    host, client, *_ = mesh[0]
    config = await configuration(mesh)
    await client.request("POST", "/rooms", json=config)
    result = await client.request(
        "POST", f"/rooms/{config['id']}/control", json={"target": "g2", "operation": "pause"}
    )
    assert result["groups"][1]["status"] == "paused"
    result = await client.request(
        "POST", f"/rooms/{config['id']}/representative", json={"group": "g1", "member": "p2"}
    )
    assert result["groups"][0]["representative"] == "p2"
    with pytest.raises(RemoteError):
        await client.request(
            "POST", f"/rooms/{config['id']}/representative", json={"group": "g1", "member": "p4"}
        )
    room = host.rooms.get(client.device["client_id"], config["id"])
    keys = host.rooms._route(room, "p1", "p4", "SECRET_DIRECT_REVIEW", "message")
    delivery = room["deliveries"][keys[0]]
    delivery["status"] = "delivered"
    assert "SECRET_DIRECT_REVIEW" in task_prompt(room, room["participants"][3], "review")
    assert "SECRET_DIRECT_REVIEW" not in task_prompt(room, room["participants"][2], "coordinate")
    await client.request("POST", f"/rooms/{config['id']}/control", json={"target": "p2", "operation": "stop"})
    with pytest.raises(RemoteError):
        await client.request(
            "POST", f"/rooms/{config['id']}/control", json={"target": "p2", "operation": "resume"}
        )
