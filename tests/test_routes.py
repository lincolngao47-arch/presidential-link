from types import SimpleNamespace

import pytest

from presidential_link.ui.routes import RoutesDialog


async def test_route_requires_existing_certificate_and_device_identity(linked):
    _, client, _ = linked
    route = {"name": "Second private network", "address": client.address}
    result = await RoutesDialog.probe(SimpleNamespace(device=client.device), route)
    assert result["verified"] and "ms median" in result["result"]
    with pytest.raises(ValueError, match="Different device"):
        await RoutesDialog.probe(SimpleNamespace(device={**client.device, "id": "wrong"}), route)
    with pytest.raises(Exception):
        await RoutesDialog.probe(SimpleNamespace(device={**client.device, "fingerprint": "00" * 32}), route)
