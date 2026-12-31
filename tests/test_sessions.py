import asyncio
import sys

import pytest

from presidential_link.client import Remote


@pytest.mark.skipif(sys.platform == "win32", reason="Unix shell command; Windows PTY tested on Windows host")
async def test_terminal_survives_disconnect(linked):
    agent, client, root = linked
    await client.connect()
    terminal = await client.rpc("terminal.open", cwd=".")
    await client.rpc(
        "terminal.input", terminal=terminal["id"], text="printf 'LINK_SESSION_%s\\n' 'PERSISTED'\r"
    )
    marker = "LINK_SESSION_PERSISTED"
    seen = asyncio.Event()
    original_notify = agent.terminal_notify

    def notify(identity, text):
        original_notify(identity, text)
        if marker in agent.terminals[identity].buffer:
            seen.set()

    agent.terminals[terminal["id"]].notify = notify
    if marker not in agent.terminals[terminal["id"]].buffer:
        await asyncio.wait_for(seen.wait(), 5)
    await client.close()
    second = Remote(dict(client.device))
    try:
        await second.connect()
        sessions = await second.rpc("terminal.list")
        assert sessions[0]["id"] == terminal["id"]
        attached = await second.rpc("terminal.attach", terminal=terminal["id"])
        assert marker in attached["buffer"]
        await second.rpc("terminal.close", terminal=terminal["id"])
        assert not await second.rpc("terminal.list")
    finally:
        await second.close()


async def test_preview_tunnel_carries_real_tcp(linked):
    _, client, _ = linked

    async def echo(reader, writer):
        try:
            while data := await reader.read(65536):
                writer.write(data)
                await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(echo, "127.0.0.1", 0)
    try:
        remote_port = server.sockets[0].getsockname()[1]
        local_port = await client.preview(remote_port)
        reader, writer = await asyncio.open_connection("127.0.0.1", local_port)
        writer.write(b"real development preview")
        await writer.drain()
        assert await asyncio.wait_for(reader.readexactly(24), 5) == b"real development preview"
        writer.close()
        await writer.wait_closed()
    finally:
        server.close()
        await server.wait_closed()


async def test_metrics_are_real(linked):
    _, client, _ = linked
    metrics = await client.request("GET", "/metrics")
    assert metrics["memory_total"] > 0
    assert 0 <= metrics["cpu"] <= 100
    assert metrics["processes"]
