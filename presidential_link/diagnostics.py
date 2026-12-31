"""Bounded, read-only connectivity checks. Never signs in or changes networking."""

from __future__ import annotations

import asyncio
import json
import platform
import shutil
import subprocess
import time
from pathlib import Path
from urllib.parse import urlsplit

import psutil

from .client import normalize_address


def network_report():
    executable = shutil.which("tailscale")
    bundled = Path("/Applications/Tailscale.app/Contents/MacOS/Tailscale")
    if not executable and bundled.is_file():
        executable = str(bundled)
    report = {"platform": platform.system(), "tailscale": {"installed": bool(executable)}}
    if not executable:
        report["next_step"] = (
            "Install Tailscale and sign in on both computers, or use a reachable LAN address."
        )
        return report
    try:
        process = subprocess.run([executable, "status", "--json"], capture_output=True, text=True, timeout=8)
        if process.returncode:
            report["tailscale"]["error"] = (process.stderr or process.stdout)[:1000]
        else:
            state = json.loads(process.stdout)
            report["tailscale"].update(
                state=state.get("BackendState"),
                ips=state.get("TailscaleIPs", []),
                peers=[
                    {
                        "name": p.get("HostName"),
                        "ips": p.get("TailscaleIPs", []),
                        "online": p.get("Online"),
                        "direct_address": p.get("CurAddr") or None,
                        "relay_region": p.get("Relay") or None,
                    }
                    for p in state.get("Peer", {}).values()
                ],
            )
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        report["tailscale"]["error"] = str(exc)
    report["note"] = (
        "Peer route fields are diagnostic hints, not measured video latency. No settings changed."
    )
    return report


async def probe_endpoint(address):
    normalized = normalize_address(address)
    parts = urlsplit(normalized)
    started = time.monotonic()
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(parts.hostname, parts.port), 4)
        writer.close()
        await writer.wait_closed()
        return {
            "address": normalized,
            "tcp_reachable": True,
            "connect_ms": round((time.monotonic() - started) * 1000, 1),
            "next_step": "TCP works. Pair and verify the full certificate fingerprint; TCP does not prove identity.",
        }
    except OSError as exc:
        return {
            "address": normalized,
            "tcp_reachable": False,
            "error": str(exc),
            "next_step": "Start the host on its own Tailscale IP and port; check its firewall and Tailscale access rules.",
        }
    except TimeoutError:
        return {
            "address": normalized,
            "tcp_reachable": False,
            "error": "Connection timed out",
            "next_step": "Check host power, network, Tailscale connection and firewall.",
        }


def preview_ports():
    """Inspect local listening sockets; do not scan other machines or open tunnels."""
    records = {}
    try:
        connections = psutil.net_connections(kind="tcp")
    except psutil.Error as exc:
        return {"listeners": [], "error": str(exc)}
    for connection in connections:
        if connection.status != psutil.CONN_LISTEN or not connection.laddr:
            continue
        host, port = connection.laddr.ip, connection.laddr.port
        if host not in {"127.0.0.1", "::1", "0.0.0.0", "::"} or not 1024 <= port <= 65535:
            continue
        records[port] = {
            "port": port,
            "bind": host,
            "pid": connection.pid,
            "note": "Protocol not identified. Open only a service you recognize.",
        }
    return {"listeners": sorted(records.values(), key=lambda r: r["port"])}
