import asyncio
import time

import aiohttp
import pytest

from presidential_link.client import (
    Remote,
    RemoteError,
    normalize_address,
    probe_certificate,
)
from presidential_link.paths import contained_path
from presidential_link.security import Trust, tls_identity


def test_containment_including_symlinks(tmp_path):
    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / "outside").symlink_to(tmp_path, target_is_directory=True)
    assert contained_path(shared, "nested/file") == shared / "nested/file"
    for value in ["../secret", str(tmp_path), "outside/secret", "\x00"]:
        with pytest.raises(ValueError):
            contained_path(shared, value)


def test_pairing_expiry_reuse_and_revocation(tmp_path):
    trust = Trust(tmp_path)
    code = trust.open_pairing()
    trust.pair_expires = time.monotonic() - 1
    with pytest.raises(PermissionError):
        trust.pair(code, "Controller", "one")
    code = trust.open_pairing()
    result = trust.pair(code, "Controller", "one")
    assert trust.authenticate(result["token"]) == result["client_id"]
    assert result["token"] not in trust.path.read_text()
    with pytest.raises(PermissionError):
        trust.pair(code, "Other", "two")
    Trust(tmp_path).revoke_all()
    assert trust.authenticate(result["token"]) is None


def test_pairing_rate_limit(tmp_path):
    trust = Trust(tmp_path)
    code = trust.open_pairing()
    for _ in range(5):
        with pytest.raises(PermissionError):
            trust.pair("incorrect", "Controller", "same-address")
    with pytest.raises(PermissionError, match="Too many"):
        trust.pair(code, "Controller", "same-address")


def test_certificate_is_persistent(tmp_path):
    _, first = tls_identity(tmp_path, "Host")
    _, second = tls_identity(tmp_path, "Renamed host")
    assert first == second
    assert (tmp_path / "private-key.pem").stat().st_mode & 0o077 == 0


@pytest.mark.parametrize(
    "value",
    [
        "http://localhost:9417",
        "https://user:password@host",
        "host/path",
        "https://host?token=secret",
        "host:99999",
    ],
)
def test_address_validation(value):
    with pytest.raises(ValueError):
        normalize_address(value)


async def test_tls_pinning_and_anonymous_denial(linked):
    agent, client, _ = linked
    assert await probe_certificate(client.address) == agent.fingerprint
    async with aiohttp.ClientSession() as anonymous:
        async with anonymous.get(
            client.address + "/info", ssl=aiohttp.Fingerprint(bytes.fromhex(agent.fingerprint))
        ) as response:
            assert response.status == 401
    wrong = Remote({**client.device, "fingerprint": "00" * 32})
    try:
        with pytest.raises(aiohttp.ServerFingerprintMismatch):
            await wrong.request("GET", "/info")
    finally:
        await wrong.close()


async def test_browser_origin_denied(linked):
    _, client, _ = linked
    with pytest.raises(RemoteError):
        await client.request("GET", "/info", headers={"Origin": "https://malicious.example"})


async def test_live_revocation_closes_session(linked):
    agent, client, _ = linked
    await client.connect()
    await client.request("DELETE", "/controllers/" + client.device["client_id"])
    await asyncio.wait_for(client.reader_task, 3)
    assert not client.connected
    with pytest.raises(RemoteError):
        await client.request("GET", "/info")
