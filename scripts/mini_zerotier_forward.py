"""Bounded private TLS TCP passthrough between two local VPN interfaces (e.g. ZeroTier -> Tailscale).

Example:
    python scripts/mini_zerotier_forward.py --listen 10.x.y.z --upstream 100.x.y.z --port 9417
"""

import argparse
import asyncio
import os
from pathlib import Path

BASE = Path.home() / "Library/Application Support/Presidential Link"


async def forward(reader, writer, upstream_host: str, port: int):
    peer = None
    try:
        upstream, peer = await asyncio.wait_for(asyncio.open_connection(upstream_host, port), 5)

        async def pump(source, target):
            while True:
                data = await source.read(65536)
                if not data:
                    break
                target.write(data)
                await target.drain()

        tasks = [asyncio.create_task(pump(reader, peer)), asyncio.create_task(pump(upstream, writer))]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    except (OSError, TimeoutError, ConnectionError):
        pass
    finally:
        writer.close()
        if peer:
            peer.close()


async def main():
    parser = argparse.ArgumentParser(description="Opaque TLS passthrough between private VPN interfaces.")
    parser.add_argument("--listen", required=True, help="Local bind IPv4 address (e.g. ZeroTier IP)")
    parser.add_argument("--upstream", required=True, help="Local upstream host IPv4 address (e.g. Tailscale IP)")
    parser.add_argument("--port", type=int, default=9417, help="TCP port to forward (default: 9417)")
    args = parser.parse_args()

    BASE.mkdir(parents=True, exist_ok=True)
    server = await asyncio.start_server(
        lambda r, w: forward(r, w, args.upstream, args.port),
        args.listen,
        args.port,
    )
    (BASE / "zt-forward.pid").write_text(str(os.getpid()))
    print(
        f"Private TLS passthrough listening on {args.listen}:{args.port} -> {args.upstream}:{args.port}.",
        flush=True,
    )
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
