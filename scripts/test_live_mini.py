"""Explicit physical-host acceptance: temporary files, shell recovery and small live Codex task."""

import argparse
import asyncio
import hashlib
import os
import shlex
import tempfile
import time
import uuid
from pathlib import Path

from presidential_link.client import Remote, Store
from presidential_link.paths import state_dir, write_private


async def main():
    parser = argparse.ArgumentParser(description="Run live acceptance checks against a paired host.")
    parser.add_argument(
        "--address",
        default=os.environ.get("PRESIDENTIAL_LINK_TEST_ADDRESS", ""),
        help="Paired host HTTPS address, e.g. https://100.x.y.z:9417",
    )
    args = parser.parse_args()
    if not args.address:
        raise SystemExit("Pass --address https://HOST-IP:9417 or set PRESIDENTIAL_LINK_TEST_ADDRESS")

    store = Store(state_dir())
    device = next(d for d in store.data["devices"] if d["address"] == args.address)
    identity = uuid.uuid4().hex
    folder = "presidential-link-acceptance-" + identity
    results = {"test": identity, "checks": {}, "physical_input": "NOT TESTED", "windows": "NOT TESTED"}
    output = ""
    changed = asyncio.Event()
    frame = asyncio.Event()
    frame_shape = []
    terminal = None
    remote_folder = False
    grants = []
    room_id = None

    def notify(kind, data):
        nonlocal output
        if kind == "terminal" and data.get("id") == terminal:
            output += data.get("text", "")
            changed.set()
        elif kind == "frame":
            frame_shape[:] = [data[1], data[2]]
            frame.set()

    client = Remote(device, notify)

    def record(name, status, evidence):
        results["checks"][name] = {"status": status, "evidence": evidence}
        print(name + ": " + status + " — " + evidence, flush=True)
        write_private(state_dir() / "last-live-acceptance.json", results)

    async def shell(command, prefix):
        nonlocal output
        marker = prefix + identity
        output = ""
        changed.clear()
        await client.rpc(
            "terminal.input",
            terminal=terminal,
            text=command + f" && printf '%s%s\\n' {shlex.quote(prefix)} {shlex.quote(identity)}\n",
        )
        async with asyncio.timeout(20):
            while marker not in output:
                changed.clear()
                if marker in output:
                    break
                await changed.wait()

    try:
        info = await client.connect()
        metrics = await client.request("GET", "/metrics")
        team = await client.request("GET", "/team")
        record(
            "authentication_monitoring",
            "PASS",
            f"Pinned TLS and authenticated session; v{info['version']}; CPU/RAM fields present: {'cpu' in metrics and 'memory_percent' in metrics}",
        )
        record("registered_team", "PASS", ", ".join(a["name"] for a in team["agents"]))
        results["capabilities"] = info["capabilities"]

        opened = await client.rpc("terminal.open", cwd=".")
        terminal = opened["id"]
        await shell("pwd", "SHELL_READY_")
        record("terminal_execution", "PASS", "Unique command result received from real remote PTY")
        await client.close()
        client = Remote(device, notify)
        await client.connect()
        attached = await client.rpc("terminal.attach", terminal=terminal)
        assert attached["id"] == terminal and "SHELL_READY_" + identity in attached["buffer"]
        await shell("pwd", "RECONNECTED_")
        record(
            "terminal_recovery",
            "PASS",
            "Same PTY and buffer survived controller disconnect; second command executed",
        )

        await client.request("POST", "/folders", json={"path": folder})
        remote_folder = True
        with tempfile.TemporaryDirectory(prefix="plink-acceptance-") as temporary:
            source = Path(temporary) / "payload.bin"
            source.write_bytes(bytes(range(256)) * 1024)
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
            await client.upload(source, folder + "/payload.bin", lambda *_: None)
            downloaded = Path(temporary) / "downloaded.bin"
            await client.download(folder + "/payload.bin", downloaded, lambda *_: None)
            assert hashlib.sha256(downloaded.read_bytes()).hexdigest() == digest
        record("file_roundtrip", "PASS", "262,144-byte upload/download; both SHA-256 hashes matched")

        try:
            await asyncio.wait_for(client.desktop(width=640, fps=5), 20)
            await asyncio.wait_for(frame.wait(), 20)
            record(
                "desktop_capture",
                "PASS",
                f"Real remote frame decoded: {frame_shape[0]}×{frame_shape[1]}; no keyboard/mouse input sent",
            )
        except Exception as exc:
            record("desktop_capture", "BLOCKED", str(exc)[:400] or type(exc).__name__)
        finally:
            await client.stop_desktop()

        # Isolate CLI trust checks in a disposable repository, never an existing project.
        absolute = str(Path(info["root"]) / folder)
        try:
            await shell("git -C " + shlex.quote(absolute) + " init -q", "TEST_REPO_READY_")
        except Exception:
            record(
                "live_agents", "BLOCKED", "Could not prepare disposable Git repository; no model task started"
            )
            return
        selected = [
            next(a for a in team["agents"] if a["name"] == name)
            for name in ["Codex Planner", "Codex Reviewer"]
        ]
        participants = []
        room_id = uuid.uuid4().hex
        for index, agent in enumerate(selected, 1):
            pid = f"p{index}"
            grant = await client.request(
                "POST",
                "/runner/grants",
                json={
                    "room": room_id,
                    "participant": pid,
                    "provider": "codex",
                    "mode": "discuss",
                    "project": folder,
                    "agent_id": agent["id"],
                },
            )
            grants.append(grant["grant"])
            participants.append(
                {
                    **grant,
                    "id": pid,
                    "name": agent["name"],
                    "provider": "codex",
                    "role": agent["job"],
                    "mode": "discuss",
                    "device_id": info["id"],
                    "device_name": info["name"],
                    "address": device["address"],
                    "fingerprint": device["fingerprint"],
                }
            )
        objective = (
            "Connectivity smoke test only. Do not inspect files, invoke tools/shell, edit, or launch agents. "
            "Keep every message under 80 words. In p1's INITIAL contribution only, send PLANNER_READY to p2 "
            "and make exactly one requests entry addressed to p2 with task 'Reply REVIEWER_ACK to p1'. "
            "p2: send REVIEWER_READY to p1 on initial contribution, and REVIEWER_ACK to p1 when asked. "
            "No other follow-up requests. On group/final synthesis simply summarize this exchange. "
            "Use the required JSON reply protocol. Do not claim tests beyond this message exchange."
        )
        await client.request(
            "POST",
            "/rooms",
            json={
                "id": room_id,
                "title": "Live mini acceptance " + identity[:8],
                "objective": objective,
                "acceptance": "Two real agents exchange markers through routed, acknowledged deliveries without project edits.",
                "participants": participants,
                "groups": [
                    {
                        "device_id": info["id"],
                        "name": team["name"],
                        "responsibility": "Read-only connectivity check",
                        "representative": "p1",
                    }
                ],
                "max_turns": 6,
                "timeout": 120,
                "concurrency": 1,
                "context_chars": 4000,
            },
        )
        await client.request("POST", f"/rooms/{room_id}/start", json={})
        record(
            "live_agents",
            "RUNNING",
            "Two real Codex agents on mini; one concurrent contribution; maximum six turns; 120 s/turn; 4,000 history characters",
        )
        deadline = time.monotonic() + 6 * 120 + 30
        previous = None
        while time.monotonic() < deadline:
            room = await client.request("GET", f"/rooms/{room_id}")
            state = (room["status"], room["turns"])
            if state != previous:
                print(f"Live task: {state[0]}; {state[1]}/6 contributions started", flush=True)
                previous = state
            if room["status"] not in {"running", "waiting_network"}:
                break
            await asyncio.sleep(1)
        else:
            await client.request("POST", f"/rooms/{room_id}/stop", json={})
            record("live_agents", "BLOCKED", "Stopped at 750-second overall test deadline")
            return
        results["task_room"] = room_id
        messages = "\n".join(
            e["text"] for e in room["events"] if e["kind"] == "message" and e["sender"] in {"p1", "p2"}
        )
        receipts = [d for d in room["deliveries"].values() if d["sender"] in {"p1", "p2"}]
        markers = all(marker in messages for marker in ["PLANNER_READY", "REVIEWER_READY", "REVIEWER_ACK"])
        acknowledged = any(
            d["kind"] == "assignment" and d["recipient"] == "p2" and d["status"] == "answered"
            for d in receipts
        )
        if room["status"] == "finished" and markers and acknowledged:
            record(
                "live_agents",
                "PASS",
                f"Real Codex message/request/reply exchange completed in {room['turns']} turns; routed request answered; room {room_id}",
            )
        else:
            errors = [e["text"] for e in room["events"] if e["kind"] == "error"]
            # Do not expose provider diagnostic content or login URLs.
            hint = (
                "Authentication or CLI permission failure"
                if any("auth" in e.lower() or "sign in" in e.lower() for e in errors)
                else "Inspect task room errors / protocol results"
            )
            record(
                "live_agents",
                "FAIL",
                f"Status {room['status']}; expected markers {markers}; answered request {acknowledged}; {hint}; room {room_id}",
            )
    except Exception as exc:
        record("unexpected_error", "FAIL", str(exc)[:400] or type(exc).__name__)
    finally:
        if not client.connected:
            try:
                await client.connect()
            except Exception:
                pass
        if room_id:
            try:
                room = await client.request("GET", f"/rooms/{room_id}")
                if room["status"] in {"running", "waiting_network"}:
                    await client.request("POST", f"/rooms/{room_id}/stop", json={})
            except Exception:
                pass
        for grant in grants:
            try:
                await client.request("DELETE", "/runner/grants/" + grant)
            except Exception:
                pass
        if remote_folder and terminal and client.connected:
            try:
                await shell("rm -rf -- " + shlex.quote(str(Path(info["root"]) / folder)), "CLEANED_")
                listing = await client.request("GET", "/files", params={"path": "."})
                assert not any(e["name"] == folder for e in listing["entries"])
                record(
                    "temporary_cleanup",
                    "PASS",
                    "Only the unique test directory removed; test grants revoked; task journal retained",
                )
            except Exception:
                record("temporary_cleanup", "FAIL", "Manual cleanup needed for " + folder)
        if terminal and client.connected:
            try:
                await client.rpc("terminal.close", terminal=terminal)
            except Exception:
                pass
        await client.close()
        print(
            "Report saved privately to last-live-acceptance.json; no desktop input or Windows test performed.",
            flush=True,
        )


if __name__ == "__main__":
    asyncio.run(main())
