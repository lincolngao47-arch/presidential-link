"""Durable task rooms whose coordinator lives on a host, independent of its UI."""

from __future__ import annotations

import asyncio
import copy
import re
import time
import uuid
from contextlib import suppress
from pathlib import Path

from .client import Remote, normalize_address
from .paths import read_json, write_private
from .providers import task_prompt
from .runners import checked_id
from .workspace import PROVIDERS


class Rooms:
    def __init__(self, directory: Path, authorized):
        self.directory, self.authorized = directory, authorized
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.rooms = {}
        self.tasks = {}
        for file in directory.glob("*.json"):
            room = read_json(file)
            if room["status"] == "running":
                room["status"] = "interrupted"
                self._save(room)
            self.rooms[room["id"]] = room

    def _save(self, room):
        room["updated"] = time.time()
        write_private(self.directory / f"{checked_id(room['id'])}.json", room)

    def _event(self, room, kind, sender, text, to="all", **extra):
        room["events"].append(
            {
                "id": uuid.uuid4().hex,
                "time": time.time(),
                "kind": kind,
                "sender": sender,
                "to": to,
                "text": text[:32000],
                **extra,
            }
        )
        self._save(room)

    @staticmethod
    def public(room):
        value = copy.deepcopy(room)
        value.pop("owner", None)
        value.pop("queue", None)
        for participant in value["participants"]:
            participant.pop("token", None)
        return value

    def get(self, owner, identity):
        room = self.rooms.get(checked_id(identity))
        if not room or room["owner"] != owner:
            raise PermissionError("Task room belongs to another controller or is unavailable")
        return room

    def list(self, owner):
        return [
            {
                "id": r["id"],
                "title": r["title"],
                "status": r["status"],
                "turns": r["turns"],
                "max_turns": r["max_turns"],
                "updated": r["updated"],
            }
            for r in sorted(self.rooms.values(), key=lambda r: r["updated"], reverse=True)
            if r["owner"] == owner
        ]

    def create(self, owner, data):
        identity = checked_id(data["id"])
        if identity in self.rooms:
            raise ValueError("A task room already uses that ID")
        objective, title = data.get("objective"), data.get("title")
        if not isinstance(objective, str) or not 1 <= len(objective.strip()) <= 16000:
            raise ValueError("Enter a task objective of up to 16000 characters")
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 150:
            raise ValueError("Enter a task title of up to 150 characters")
        maximum, timeout = data.get("max_turns", 8), data.get("timeout", 300)
        participants = data.get("participants")
        chat = "chat_seed" in data
        if not isinstance(participants, list) or not (1 if chat else 2) <= len(participants) <= 24:
            raise ValueError("Select between two and 24 agent participants")
        if not isinstance(maximum, int) or not (1 if chat else len(participants)) <= maximum <= 120:
            raise ValueError("Turn limit must cover all participants and be at most 120")
        if not isinstance(timeout, int) or not 5 <= timeout <= 1800:
            raise ValueError("Turn timeout must be between 5 and 1800 seconds")
        validated = []
        used = set()
        for index, item in enumerate(participants, 1):
            pid = item.get("id", "") if chat else f"p{index}"
            if (
                item.get("id") != pid
                or not re.fullmatch(r"p(?:[1-9]|1[0-9]|2[0-4])", pid)
                or pid in used
                or item.get("provider") not in PROVIDERS
                or item.get("mode") not in {"discuss", "work"}
            ):
                raise ValueError("Invalid participant configuration")
            used.add(pid)
            if item.get("room") != identity or item.get("participant") != pid:
                raise ValueError("Participant grant does not match this room")
            checked_id(item["grant"])
            if not isinstance(item.get("token"), str) or not 20 <= len(item["token"]) <= 200:
                raise ValueError("Missing task-scoped runner credential")
            if not isinstance(item.get("fingerprint"), str) or len(bytes.fromhex(item["fingerprint"])) != 32:
                raise ValueError("Invalid host certificate fingerprint")
            if not isinstance(item.get("role"), str) or len(item["role"]) > 1000:
                raise ValueError("Participant role must be at most 1000 characters")
            validated.append(
                {
                    key: item.get(key)
                    for key in [
                        "id",
                        "name",
                        "device_name",
                        "device_id",
                        "provider",
                        "mode",
                        "project",
                        "branch",
                        "role",
                        "grant",
                        "token",
                        "fingerprint",
                        "expires",
                    ]
                }
            )
            validated[-1].update(address=normalize_address(item["address"]), done=False)
        room = {
            "id": identity,
            "owner": owner,
            "title": title.strip(),
            "objective": objective.strip(),
            "participants": validated,
            "max_turns": maximum,
            "timeout": timeout,
            "turns": 0,
            "status": "draft",
            "phase": "discussion",
            "events": [],
            "active": {},
            "queue": [
                {
                    "to": p["id"],
                    "task": "Contribute to the objective in your assigned role. Ask selected teammates for specific follow-up work if useful.",
                }
                for p in validated
            ],
            "created": time.time(),
            "updated": time.time(),
            "pause_requested": False,
        }
        self.rooms[identity] = room
        self._event(room, "message", "user", room["objective"])
        return self.public(room)

    async def start(self, owner, identity, extra_turns=0):
        room = self.get(owner, identity)
        if identity in self.tasks:
            return self.public(room)
        if (
            not isinstance(extra_turns, int)
            or not 0 <= extra_turns <= 40
            or room["max_turns"] + extra_turns > 120
        ):
            raise ValueError("Additional turn budget must be between 0 and 40, at most 120 total")
        if room["status"] == "cancelled":
            raise ValueError("A stopped task room cannot restart. Create a new task.")
        if not room["queue"] and not room["active"] and room["status"] != "paused":
            raise ValueError("Send a new instruction before continuing this room")
        if any(p.get("expires", 0) <= time.time() for p in room["participants"]):
            raise ValueError("Runner credentials have expired. Create a new task room.")
        room["max_turns"] += extra_turns
        room["status"], room["pause_requested"] = "running", False
        room.setdefault("started", time.time())
        self._save(room)
        self.tasks[identity] = asyncio.create_task(self._coordinate(room))
        return self.public(room)

    def message(self, owner, identity, text, to="all"):
        room = self.get(owner, identity)
        ids = {p["id"] for p in room["participants"]}
        if to != "all" and to not in ids:
            raise ValueError("Choose a selected participant or all")
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 16000:
            raise ValueError("Message is empty or too long")
        if room["status"] == "cancelled":
            raise ValueError("This task room was stopped")
        if len(room["queue"]) + len(ids) > 32:
            raise ValueError("The task queue is full; wait for current contributions")
        self._event(room, "message", "user", text, to)
        targets = [p for p in room["participants"] if to in {"all", p["id"]}]
        room["queue"].extend({"to": p["id"], "task": text} for p in targets)
        room["phase"] = "discussion"
        if room["status"] != "running":
            room["status"] = "awaiting_start"
        self._save(room)
        return self.public(room)

    def pause(self, owner, identity):
        room = self.get(owner, identity)
        room["pause_requested"] = True
        if room["status"] != "running":
            room["status"] = "paused"
        self._save(room)
        return self.public(room)

    @staticmethod
    def peer(participant):
        return Remote(
            {
                "id": participant["device_id"],
                "address": participant["address"],
                "token": participant["token"],
                "fingerprint": participant["fingerprint"],
            }
        )

    async def _stop_job(self, participant, run_id):
        remote = self.peer(participant)
        try:
            await remote.request("DELETE", f"/runner/jobs/{run_id}")
        finally:
            await remote.close()

    def _reply(self, room, participant, job):
        reply = job["reply"]
        ids = {p["id"] for p in room["participants"]}
        destination = reply.get("to", "all")
        if destination != "all" and destination not in ids:
            raise ValueError("Agent tried to message a participant not selected for this task")
        requests = reply.get("requests", [])
        for request in requests:
            if request["to"] not in ids:
                raise ValueError("Agent tried to delegate to a participant not selected for this task")
        if len(room["queue"]) + len(requests) > 32:
            raise ValueError("Agent contribution exceeded the pending task limit")
        self._event(
            room,
            "message",
            participant["id"],
            reply["message"],
            destination,
            run=job["id"],
            workspace=job.get("workspace"),
            metadata=job.get("metadata"),
            diagnostics=job.get("diagnostics", ""),
            unstructured=reply.get("unstructured", False),
        )
        participant["done"] = reply.get("done", False)
        participant["last_run"] = job["id"]
        for request in requests:
            room["queue"].append({"to": request["to"], "task": request["task"]})
            self._event(room, "assignment", participant["id"], request["task"], request["to"])
        self._save(room)

    async def _turn(self, room, participant, assignment):
        run_id = uuid.uuid4().hex
        remote = self.peer(participant)
        room["active"][participant["id"]] = {"run": run_id, "assignment": assignment}
        self._event(
            room,
            "status",
            "coordinator",
            f"{participant['name']} started turn {room['turns']} on {participant['device_name']}.",
        )
        try:
            job = await remote.request(
                "POST",
                "/runner/jobs",
                json={
                    "id": run_id,
                    "grant": participant["grant"],
                    "prompt": task_prompt(room, participant, assignment),
                    "timeout": room["timeout"],
                },
            )
            deadline = time.monotonic() + room["timeout"] + 30
            while job["status"] not in {"completed", "failed", "cancelled", "interrupted"}:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Remote participant exceeded its turn deadline")
                job = await remote.request("GET", f"/runner/jobs/{run_id}", params={"wait": "1"})
            if job["status"] != "completed":
                raise ValueError(job.get("error", "Agent turn did not complete"))
            self._reply(room, participant, job)
            return True
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            participant["done"] = False
            self._event(room, "error", participant["id"], str(exc))
            return False
        finally:
            # Idempotent cancellation is safe even when the remote response was lost.
            if room["active"].get(participant["id"], {}).get("run") == run_id:
                with suppress(Exception):
                    await asyncio.wait_for(remote.request("DELETE", f"/runner/jobs/{run_id}"), 8)
                room["active"].pop(participant["id"], None)
                self._save(room)
            await remote.close()

    async def _reconcile(self, room):
        for pid, entry in list(room["active"].items()):
            participant = next(p for p in room["participants"] if p["id"] == pid)
            remote = self.peer(participant)
            try:
                job = await remote.request("GET", f"/runner/jobs/{entry['run']}")
                if job["status"] == "completed":
                    self._reply(room, participant, job)
                else:
                    await remote.request("DELETE", f"/runner/jobs/{entry['run']}")
                    participant["done"] = False
                    self._event(
                        room,
                        "error",
                        pid,
                        "Previous turn interrupted; not repeated automatically. Inspect its worktree, then send a new instruction.",
                    )
            except Exception as exc:
                participant["done"] = False
                self._event(room, "error", pid, f"Could not reconcile previous turn: {exc}")
            finally:
                room["active"].pop(pid, None)
                await remote.close()
        self._save(room)

    async def _coordinate(self, room):
        active = {}
        blocked = False
        try:
            await self._reconcile(room)
            while True:
                if not self.authorized(room["owner"]):
                    raise PermissionError("The controller that authorized this room was revoked")
                if time.time() > room["started"] + 2 * 3600:
                    room["status"] = "time_limit"
                    break
                if not room["pause_requested"] and not blocked:
                    for assignment in list(room["queue"]):
                        pid = assignment["to"]
                        if pid in active or room["turns"] >= room["max_turns"]:
                            continue
                        participant = next(p for p in room["participants"] if p["id"] == pid)
                        room["queue"].remove(assignment)
                        room["turns"] += 1
                        active[pid] = asyncio.create_task(self._turn(room, participant, assignment["task"]))
                        self._save(room)
                if active:
                    done, _ = await asyncio.wait(
                        set(active.values()), timeout=1, return_when=asyncio.FIRST_COMPLETED
                    )
                    for pid, task in list(active.items()):
                        if task in done:
                            if not task.result():
                                blocked = True
                            active.pop(pid)
                    continue
                if room["pause_requested"]:
                    room["status"] = "paused"
                    break
                if blocked:
                    room["status"] = "blocked"
                    break
                if room["turns"] >= room["max_turns"] and room["queue"]:
                    room["status"] = "turn_limit"
                    break
                if room["queue"]:
                    continue
                if not all(p["done"] for p in room["participants"]):
                    room["status"] = "awaiting_input"
                    break
                if room["phase"] == "discussion":
                    room["phase"] = "synthesis"
                    room["queue"].append(
                        {
                            "to": room["participants"][0]["id"],
                            "task": "Provide the final synthesis of this team's contributions. Do not make further edits. State what was actually verified, which branches contain changes, and what remains blocked or needs the user's review.",
                        }
                    )
                    continue
                room["status"] = "finished"
                break
        except asyncio.CancelledError:
            if room["status"] == "running":
                room["status"] = "interrupted"
        except Exception as exc:
            room["status"] = "blocked"
            self._event(room, "error", "coordinator", str(exc))
        finally:
            for task in active.values():
                task.cancel()
            await asyncio.gather(*active.values(), return_exceptions=True)
            self._event(
                room,
                "status",
                "coordinator",
                f"Room {room['status']}. {room['turns']} / {room['max_turns']} turns used.",
            )
            self.tasks.pop(room["id"], None)

    async def stop(self, owner, identity):
        room = self.get(owner, identity)
        room["status"] = "cancelled"
        self._save(room)
        if task := self.tasks.get(identity):
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self.tasks.pop(identity, None)
        for pid, entry in list(room["active"].items()):
            participant = next(p for p in room["participants"] if p["id"] == pid)
            with suppress(Exception):
                await asyncio.wait_for(self._stop_job(participant, entry["run"]), 8)
            room["active"].pop(pid, None)
        self._save(room)
        return self.public(room)

    async def close(self):
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
