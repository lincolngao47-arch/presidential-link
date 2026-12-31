import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest_asyncio
from aiohttp import web

from presidential_link.agent import Agent
from presidential_link.client import Remote


@pytest_asyncio.fixture
async def linked(tmp_path):
    root = tmp_path / "shared"
    root.mkdir()
    agent = Agent(tmp_path / "agent-state", root, "Test workstation")
    code = agent.trust.open_pairing()
    runner = web.AppRunner(agent.app, access_log=None, shutdown_timeout=1)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0, ssl_context=agent.ssl_context)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    device = {"address": f"https://127.0.0.1:{port}", "fingerprint": agent.fingerprint}
    client = Remote(device)
    await client.pair(code)
    try:
        yield agent, client, root
    finally:
        await client.close()
        await runner.cleanup()
