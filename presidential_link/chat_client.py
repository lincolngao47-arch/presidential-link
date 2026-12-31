"""Controller-side discovery and grant preparation for durable chat requests."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from .client import Remote, RemoteError

RUNNING = {"running", "waiting_network"}


@asynccontextmanager
async def connection(device):
    remote = Remote(dict(device))
    try:
        yield remote
    finally:
        await remote.close()


async def inventory(devices):
    async def load(device):
        async with connection(device) as client:
            return device, await client.request("GET", "/team")

    found = await asyncio.gather(*(load(device) for device in devices), return_exceptions=True)
    return [entry for entry in found if isinstance(entry, tuple)]


async def advance(coordinator, chat, devices):
    if any(request["status"] in RUNNING for request in chat["requests"]):
        return chat
    request = next((r for r in chat["requests"] if r["status"] in {"preparing", "draft"}), None)
    if not request:
        return chat
    path = f"/chats/{chat['id']}/launch"
    if request["status"] == "draft":
        return await coordinator.request("POST", path, json={"id": request["id"], "participants": []})
    # Put the requested recipients first so valid grants can keep a stable participant ID
    # even if a different device is unavailable during preparation.
    members = sorted(request["members"], key=lambda member: member["id"] not in request["targets"])

    async def prepare(member, index):
        device = devices.get(member["device_id"])
        if not device:
            return "Pair this computer to continue."
        if not member["project"]:
            return "Choose a project folder in Team settings."
        async with connection(device) as target:
            try:
                data = {
                    "room": request["id"],
                    "participant": f"p{index}",
                    "agent_id": member["id"],
                    "provider": member["provider"],
                    "project": member["project"],
                    "mode": "work" if request["approved"] else "discuss",
                }
                choose_model = request.get("model") and member["provider"] == "codex"
                if choose_model or request["approved"]:
                    info = await target.request("GET", "/info")
                    if choose_model and not info.get("codex_model_selection"):
                        return "Update this device before using a selected Codex model."
                if choose_model:
                    data["model"] = request["model"]
                if request["approved"]:
                    if not info.get("single_run_edit"):
                        return "Update this device to run one-time edit approvals."
                    data.update(single_run=request["id"], scope=request["text"])
                grant = await target.request("POST", "/runner/grants", json=data)
                if choose_model and grant.get("model") != request["model"]:
                    return "This device did not accept the selected Codex model."
                return {**grant, "address": device["address"], "fingerprint": device["fingerprint"]}
            except RemoteError as exc:
                return str(exc)
            except (OSError, TimeoutError):
                return "Waiting for this device. Reconnect it and retry."

    found = await asyncio.gather(*(prepare(member, index) for index, member in enumerate(members, 1)))
    # A partial roster is allowed. The room uses the participant IDs already bound to
    # the successful grants. Present unreachable participants as deferred work.
    participants = [item for item in found if isinstance(item, dict)]
    unavailable = {member["id"]: result for member, result in zip(members, found) if isinstance(result, str)}
    return await coordinator.request(
        "POST",
        path,
        json={
            "id": request["id"],
            "participants": participants,
            "unavailable": unavailable,
        },
    )
