"""Exercise the packaged agent without touching real user files or permissions."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import socket
import subprocess
import tempfile
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes

from presidential_link.client import Remote


async def verify(executable: Path):
    with tempfile.TemporaryDirectory(prefix="presidential-link-bundle-") as temporary:
        directory = Path(temporary)
        shared = directory / "shared"
        shared.mkdir()
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        process = subprocess.Popen(
            [
                str(executable),
                "--agent",
                "--listen",
                "127.0.0.1",
                "--port",
                str(port),
                "--also-listen",
                "::1",
                "--state",
                str(directory / "state"),
                "--root",
                str(shared),
                "--pair",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        client = None
        try:
            code = None
            next_is_code = False
            while True:
                line = await asyncio.wait_for(asyncio.to_thread(process.stdout.readline), 20)
                if not line:
                    raise RuntimeError("Packaged agent exited before startup")
                if next_is_code:
                    code, next_is_code = line.strip(), False
                if line.startswith("Pairing code"):
                    next_is_code = True
                if line.startswith("Listening:"):
                    break
            certificate = x509.load_pem_x509_certificate((directory / "state/certificate.pem").read_bytes())
            client = Remote(
                {
                    "address": f"https://127.0.0.1:{port}",
                    "fingerprint": certificate.fingerprint(hashes.SHA256()).hex(),
                }
            )
            await client.pair(code)
            await client.connect()
            info = await client.request("GET", "/info")
            alternate = Remote({**client.device, "address": f"https://[::1]:{port}"})
            try:
                assert (await alternate.request("GET", "/info"))["id"] == info["id"]
            finally:
                await alternate.close()
            assert info.get("device_teams") and info.get("protocol") == 3 and info.get("usage_controls")
            assert (await client.request("GET", "/team"))["agents"] == []
            assert await client.request("GET", "/rooms") == []
            assert "listeners" in await client.request("GET", "/workspace/previews")
            assert (await client.request("POST", "/skills/check", json={"project": "."}))["skills"] == []
            source = directory / "test.txt"
            source.write_text("Packaged agent: real authenticated file transfer.\n")
            await client.upload(source, "test.txt", lambda *args: None)
            assert (shared / "test.txt").read_bytes() == source.read_bytes()
            target = directory / "download.txt"
            await client.download("test.txt", target, lambda *args: None)
            assert (
                hashlib.sha256(target.read_bytes()).digest() == hashlib.sha256(source.read_bytes()).digest()
            )
            print(
                "Packaged v0.5 agent passed: simultaneous IPv4/IPv6 listeners with shared pinned-TLS identity/credentials, pairing, session, team registry, usage controls, dependency checks and verified file transfer. No model calls started."
            )
        finally:
            if client:
                await client.close()
            process.terminate()
            try:
                await asyncio.wait_for(asyncio.to_thread(process.wait), 5)
            except asyncio.TimeoutError:
                process.kill()
                process.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("executable", type=Path)
    asyncio.run(verify(parser.parse_args().executable.resolve()))
