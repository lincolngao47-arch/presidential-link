"""Read-only host readiness report. Run with the installed project environment."""

import argparse
import asyncio
import json
from pathlib import Path

from presidential_link.diagnostics import network_report, preview_ports, probe_endpoint
from presidential_link.workspace import doctor, inspect_project, skill_requirements


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--peer", help="Optional HTTPS host address to check without sending credentials")
    parser.add_argument("--project", type=Path, help="Optional local clone to inspect")
    args = parser.parse_args()
    result = {
        "network": await asyncio.to_thread(network_report),
        "tools": await asyncio.to_thread(doctor),
        "local_listeners": await asyncio.to_thread(preview_ports),
        "note": "No models, sign-in, permission changes or pairing started. CLI version checks do not prove authentication.",
    }
    if args.peer:
        result["peer"] = await probe_endpoint(args.peer)
    if args.project:
        result["project"] = await asyncio.to_thread(inspect_project, args.project.resolve())
        result["skills"] = await asyncio.to_thread(skill_requirements, args.project.resolve())
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
