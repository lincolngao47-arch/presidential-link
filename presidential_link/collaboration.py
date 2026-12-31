"""Device teams, capability-aware routing and durable outbox/job reconciliation."""

from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import json
import time
import uuid
import zlib
from contextlib import contextmanager, suppress

import aiohttp

from .legacy_rooms import Rooms as LegacyRooms
from .providers import task_prompt
from .teams import GENERAL, capability_list

DELIVERED = {"delivered", "processing", "answered"}
TERMINAL = {"answered", "failed", "expired", "cancelled"}


class Rooms(LegacyRooms):
    def __init__(self, directory, authorized):
        self._batches = {}
        super().__init__(directory, authorized)
        self.wakes = {}
        for room in self.rooms.values():
            if room["status"] == "waiting_network":
                room["status"] = "interrupted"
                self._save(room)
            if room.get("schema", 0) < 3:
                self._upgrade(room)

    def _save(self, room):
        if not self._batches.get(room["id"]):
            super()._save(room)

    @staticmethod
    def _restore(target, previous):
        # Keep dictionaries referenced by concurrent in-flight turns alive on rollback.
        if isinstance(target, dict) and isinstance(previous, dict):
            for key in set(target) - set(previous):
                del target[key]
            for key, value in previous.items():
                if key in target and isinstance(value, (dict, list)) and isinstance(target[key], type(value)):
                    Rooms._restore(target[key], value)
                else:
                    target[key] = copy.deepcopy(value)
        elif isinstance(target, list) and isinstance(previous, list):
            for index, value in enumerate(previous):
                if (
                    index < len(target)
                    and isinstance(value, (dict, list))
                    and isinstance(target[index], type(value))
                ):
                    Rooms._restore(target[index], value)
                elif index < len(target):
                    target[index] = copy.deepcopy(value)
                else:
                    target.append(copy.deepcopy(value))
            del target[len(previous) :]

    @contextmanager
    def _transaction(self, room):
        previous = copy.deepcopy(room)
        self._batches[room["id"]] = self._batches.get(room["id"], 0) + 1
        try:
            yield
        except BaseException:
            self._restore(room, previous)
            raise
        finally:
            self._batches[room["id"]] -= 1
            if not self._batches[room["id"]]:
                self._save(room)

    @staticmethod
    def member(room, pid):
        member = next((p for p in room["participants"] if p["id"] == pid), None)
        if member is None:
            raise ValueError("Agent is not selected for this task")
        return member

    @staticmethod
    def group(room, gid):
        group = next((g for g in room["groups"] if g["id"] == gid), None)
        if group is None:
            raise ValueError("Group is not selected for this task")
        return group

    def _groups(self, room, configured=None):
        groups = []
        devices = list(dict.fromkeys(p["device_id"] for p in room["participants"]))
        if configured is not None and (not isinstance(configured, list) or len(configured) != len(devices)):
            raise ValueError("Configure exactly one team per selected device")
        for index, device in enumerate(devices, 1):
            members = [p for p in room["participants"] if p["device_id"] == device]
            settings = next((g for g in configured or [] if g.get("device_id") == device), None)
            if configured is not None and settings is None:
                raise ValueError("Missing selected device team")
            settings = settings or {}
            gid = f"g{index}"
            representative = settings.get("representative", members[0]["id"])
            if representative not in {p["id"] for p in members}:
                raise ValueError("Representative must belong to that device team")
            groups.append(
                {
                    "id": gid,
                    "device_id": device,
                    "name": str(settings.get("name") or members[0]["device_name"] + " team")[:200],
                    "responsibility": str(settings.get("responsibility") or "General development")[:1000],
                    "representative": representative,
                    "members": [p["id"] for p in members],
                    "status": "active",
                }
            )
            for p in members:
                p["group"] = gid
                p.setdefault("status", "active")
                p.setdefault("capabilities", GENERAL + (["edit"] if p["mode"] == "work" else []))
                p.setdefault("verified_capabilities", [])
                p.setdefault("model_profile", "")
        room["groups"] = groups

    def _upgrade(self, room):
        old_queue = room.get("queue", [])
        self._groups(room)
        room.update(schema=3, hierarchical=False, deliveries={}, sequences={}, message_ttl=900)
        room["queue"] = []
        for assignment in old_queue:
            self._route(room, "user", assignment["to"], assignment["task"], "assignment", notify=False)
        for pid, entry in list(room["active"].items()):
            self._route(
                room,
                "user",
                pid,
                entry.get("assignment", "Reconcile the previous contribution"),
                "assignment",
                notify=False,
            )
            delivery = room["deliveries"][room["queue"][-1]]
            delivery.update(run=entry["run"], status="processing", counted=True)
        room["active"] = {}
        self._save(room)

    def create(self, owner, data):
        concurrency = data.get("concurrency", 1)
        context_chars = data.get("context_chars", 12000)
        acceptance = data.get("acceptance", "")
        if not isinstance(acceptance, str) or len(acceptance) > 2000:
            raise ValueError("Acceptance checks must be at most 2000 characters")
        if type(concurrency) is not int or not 1 <= concurrency <= 4:
            raise ValueError("Choose one to four concurrent contributions per room")
        if type(context_chars) is not int or not 4000 <= context_chars <= 70000:
            raise ValueError("History context must be 4000–70000 characters")
        value = super().create(owner, data)
        room = self.rooms[value["id"]]
        try:
            self._groups(room, data.get("groups"))
            for p, supplied in zip(room["participants"], data["participants"]):
                p["capabilities"] = capability_list(supplied.get("capabilities", p["capabilities"]))
                p["verified_capabilities"] = capability_list(supplied.get("verified_capabilities", []))
                p["agent_id"] = supplied.get("agent_id")
                p["model_profile"] = str(supplied.get("model_profile", ""))[:200]
            ttl = data.get("message_ttl", 900)
            if not isinstance(ttl, int) or not 30 <= ttl <= 7200:
                raise ValueError("Delivery lifetime must be 30–7200 seconds")
            room.update(
                schema=3,
                hierarchical=data.get("groups") is not None,
                deliveries={},
                sequences={},
                queue=[],
                message_ttl=ttl,
                concurrency=concurrency,
                context_chars=context_chars,
                acceptance=acceptance,
            )
            seed = data.get("chat_seed")
            if seed is not None:
                room["chat_request"] = True
                room["chat_lead"] = seed["lead"]
                room["chat_history"] = seed.get("history", {})
                room["chat_notes"] = seed.get("notes", "")
                room["codex_model"] = seed.get("model", "")
                room["approved_run"] = seed.get("approved_run")
            for p in room["participants"]:
                if seed is not None and p["id"] not in seed["recipients"]:
                    continue
                self._route(
                    room,
                    "user",
                    p["id"],
                    "Answer the user's message. Hand off focused work only when useful."
                    if seed is not None
                    else "Contribute to the objective in your assigned role. Coordinate through your representative by default; ask eligible teammates for concrete follow-up work.",
                    "assignment",
                    notify=False,
                )
            self._save(room)
            return self.public(room)
        except BaseException:
            self.rooms.pop(room["id"], None)
            (self.directory / f"{room['id']}.json").unlink(missing_ok=True)
            raise

    def _event(self, room, kind, sender, text, to="all", **extra):
        extra.setdefault("sequence", len(room["events"]) + 1)
        if room.get("groups"):
            extra.setdefault(
                "sender_group", next((p["group"] for p in room["participants"] if p["id"] == sender), None)
            )
        return super()._event(room, kind, sender, text, to, **extra)

    def _eligible(self, room, p, requires, verified):
        return (
            p["status"] != "stopped"
            and self.group(room, p["group"])["status"] != "stopped"
            and set(requires).issubset(p["capabilities"])
            and (not verified or set(requires).issubset(p["verified_capabilities"]))
        )

    def _recipients(self, room, sender, destination, kind, requires, verified, broadcast=False):
        source = self.member(room, sender) if sender != "user" and sender != "coordinator" else None
        if destination == "all":
            candidates = (
                room["participants"]
                if kind != "assignment" or broadcast or not room["hierarchical"]
                else [
                    self.member(room, g["representative"]) for g in room["groups"] if g["status"] != "stopped"
                ]
            )
        elif destination.startswith("g"):
            group = self.group(room, destination)
            candidates = [self.member(room, pid) for pid in group["members"]]
            if kind == "assignment":
                candidates = [p for p in candidates if self._eligible(room, p, requires, verified)]
                candidates.sort(
                    key=lambda p: (
                        p["id"] != group["representative"],
                        sum(
                            d["recipient"] == p["id"]
                            and d["kind"] == "assignment"
                            and d["status"] not in TERMINAL
                            for d in room["deliveries"].values()
                        ),
                    )
                )
                candidates = candidates[:1]
            elif not broadcast and (source is None or source["group"] != destination):
                candidates = [self.member(room, group["representative"])]
        else:
            candidates = [self.member(room, destination)]
        if kind == "assignment":
            candidates = [p for p in candidates if self._eligible(room, p, requires, verified)]
        else:
            candidates = [p for p in candidates if p["status"] != "stopped"]
        if not candidates:
            raise ValueError(
                "No eligible selected agent can accept this request; check capability evidence, access, and team status"
            )
        return candidates

    def _route(
        self,
        room,
        sender,
        destination,
        text,
        kind,
        requires=None,
        verified=False,
        depends_on=None,
        parent=None,
        broadcast=False,
        notify=True,
    ):
        requires = capability_list(requires or [])
        dependencies = depends_on or []
        if not isinstance(text, str) or not 1 <= len(text) <= 32000:
            raise ValueError("Message is empty or exceeds 32000 characters")
        if (
            not isinstance(dependencies, list)
            or len(dependencies) > 16
            or any(d not in room["deliveries"] for d in dependencies)
        ):
            raise ValueError("Dependencies must refer to existing deliveries in this room")
        if any(room["deliveries"][key]["kind"] != "assignment" for key in dependencies):
            raise ValueError("Dependencies must refer to assignment results, not plain messages")
        cycle_key = hashlib.sha256(
            (sender + "\n" + destination + "\n" + " ".join(text.casefold().split())).encode()
        ).hexdigest()
        if (
            kind == "assignment"
            and sender.startswith("p")
            and room.get("request_cycles", {}).get(cycle_key, 0) >= 3
        ):
            raise ValueError(
                "Repeated delegation cycle detected; send a new user instruction to reset the cycle limit"
            )
        targets = self._recipients(room, sender, destination, kind, requires, verified, broadcast)
        if len(room["deliveries"]) + len(targets) > 4096:
            raise ValueError("This task reached its durable delivery limit")
        if (
            kind == "assignment"
            and sum(
                d["kind"] == "assignment" and d["status"] not in TERMINAL for d in room["deliveries"].values()
            )
            + len(targets)
            > 128
        ):
            raise ValueError("Pending assignment limit reached")
        event_id, created = uuid.uuid4().hex, []
        for p in targets:
            identity = uuid.uuid4().hex
            sequence = room["sequences"].get(p["id"], 0) + 1
            room["sequences"][p["id"]] = sequence
            d = {
                "id": identity,
                "event": event_id,
                "room": room["id"],
                "sender": sender,
                "sender_group": next((a["group"] for a in room["participants"] if a["id"] == sender), None),
                "to": destination,
                "recipient": p["id"],
                "group": p["group"],
                "sequence": sequence,
                "kind": kind,
                "text": text,
                "requires": requires,
                "evidence_required": bool(verified),
                "depends_on": dependencies,
                "parent": parent,
                "created": time.time(),
                "expires": time.time() + room["message_ttl"],
                "status": "queued",
                "attempts": 0,
                "retry_at": 0,
            }
            room["deliveries"][identity] = d
            if kind == "assignment":
                room["queue"].append(identity)
                p["done"] = False
            created.append(identity)
        if notify:
            self._event(
                room,
                kind,
                sender,
                text,
                destination,
                message=event_id,
                audience=[p["id"] for p in targets],
                deliveries=created,
                parent=parent,
            )
            source = next((p for p in room["participants"] if p["id"] == sender), None)
            if source and destination.startswith("p") and targets[0]["group"] != source["group"]:
                reps = {
                    self.group(room, source["group"])["representative"],
                    self.group(room, targets[0]["group"])["representative"],
                } - {sender, targets[0]["id"]}
                for rep in reps:
                    notice = f"Coordination record: {sender} sent a {kind} to {destination}. Reference {event_id}. Direct content remains with its recipients."
                    notice_ids = self._route(
                        room, "coordinator", rep, notice, "notice", parent=event_id, notify=False
                    )
                    self._event(
                        room,
                        "notice",
                        "coordinator",
                        notice,
                        rep,
                        audience=[rep],
                        deliveries=notice_ids,
                        parent=event_id,
                    )
        if kind == "assignment" and sender.startswith("p"):
            room.setdefault("request_cycles", {})[cycle_key] = (
                room.get("request_cycles", {}).get(cycle_key, 0) + 1
            )
        self._save(room)
        if wake := self.wakes.get(room["id"]):
            wake.set()
        return created

    def _message(
        self,
        owner,
        identity,
        text,
        to="all",
        requires=None,
        evidence_required=False,
        broadcast=False,
        depends_on=None,
    ):
        room = self.get(owner, identity)
        if room.get("migrated_to") or room["status"] in {"cancelled", "migrated", "migrating"}:
            raise ValueError("This room cannot dispatch further work")
        self._route(
            room, "user", to, text, "assignment", requires, evidence_required, depends_on, broadcast=broadcast
        )
        room["request_cycles"] = {}
        for d in room["deliveries"].values():
            if d["status"] == "failed":
                d["blocking"] = False
        room["phase"] = "discussion"
        if room["status"] not in {"running", "waiting_network"}:
            room["status"] = "awaiting_start"
        self._save(room)
        return self.public(room)

    def message(self, owner, identity, *args, **kwargs):
        room = self.get(owner, identity)
        with self._transaction(room):
            self._message(owner, identity, *args, **kwargs)
        return self.public(room)

    async def start(self, owner, identity, extra_turns=0):
        room = self.get(owner, identity)
        if identity in self.tasks:
            return self.public(room)
        if room.get("migrated_to") or room["status"] in {"cancelled", "migrated", "migrating"}:
            raise ValueError("This task is stopped or its coordinator has moved")
        if (
            not isinstance(extra_turns, int)
            or not 0 <= extra_turns <= 120
            or room["max_turns"] + extra_turns > 500
        ):
            raise ValueError("Add up to 120 turns at a time, at most 500 total")
        if any(p["expires"] <= time.time() for p in room["participants"] if p["status"] != "stopped"):
            raise ValueError("Runner credentials expired; create a new room")
        room["max_turns"] += extra_turns
        room["status"], room["pause_requested"] = "running", False
        room.setdefault("started", time.time())
        room["active"] = {}
        self._save(room)
        self.tasks[identity] = asyncio.create_task(self._coordinate(room))
        return self.public(room)

    def _envelope(self, d):
        return {
            k: d[k]
            for k in [
                "id",
                "room",
                "sender",
                "sender_group",
                "recipient",
                "sequence",
                "kind",
                "text",
                "expires",
                "parent",
            ]
        }

    async def _deliver(self, room, pid):
        p = self.member(room, pid)
        remote = self.peer(p)
        try:
            messages = sorted(
                (
                    d
                    for d in room["deliveries"].values()
                    if d["recipient"] == pid and (d["status"] == "queued" or d.get("needs_ack"))
                ),
                key=lambda d: d["sequence"],
            )
            for d in messages:
                if d["retry_at"] > time.time():
                    break
                d["attempts"] += 1
                try:
                    receipt = await asyncio.wait_for(
                        remote.request(
                            "POST",
                            "/runner/messages",
                            json={"grant": p["grant"], "envelope": self._envelope(d)},
                        ),
                        8,
                    )
                    d.update(receipt=receipt, needs_ack=False, retry_at=0, error=None)
                    if receipt["status"] in DELIVERED | {"expired"}:
                        d["status"] = receipt["status"]
                    if (
                        d["kind"] == "assignment"
                        and receipt.get("run")
                        and receipt["status"] in {"answered", "failed", "cancelled", "interrupted"}
                        and not d.get("reply_applied")
                    ):
                        d.update(status="processing", run=receipt["run"])
                    self._save(room)
                except (aiohttp.ClientConnectionError, TimeoutError) as exc:
                    d.update(
                        error=str(exc) or "Host unavailable",
                        retry_at=time.time() + min(30, 2 ** min(d["attempts"], 5)),
                        needs_ack=True,
                    )
                    self._save(room)
                    break
                except Exception as exc:
                    d.update(status="failed", error=str(exc), needs_ack=False)
                    self._event(room, "error", pid, f"Delivery failed: {exc}", delivery=d["id"])
                    break
        finally:
            await remote.close()

    def _apply_reply(self, room, p, d, job):
        with self._transaction(room):
            return self._apply_reply_batch(room, p, d, job)

    def _apply_reply_batch(self, room, p, d, job):
        if d.get("reply_applied"):
            return
        reply = job["reply"]
        # Validate routing/capabilities before persisting any delegated side effect.
        self._recipients(room, p["id"], reply.get("to", "all"), "message", [], False)
        requests = (
            [] if room.get("approved_run") or room["phase"] == "chat_summary" else reply.get("requests", [])
        )
        for request in requests:
            self._recipients(
                room,
                p["id"],
                request["to"],
                "assignment",
                capability_list(request.get("requires", [])),
                request.get("evidence_required", False),
            )
            if request.get("as_group") and self.group(room, p["group"])["representative"] != p["id"]:
                raise ValueError("Only the group's representative may speak for that group")
            dependencies = request.get("depends_on", [])
            if (
                not isinstance(dependencies, list)
                or len(dependencies) > 16
                or any(dep not in room["deliveries"] for dep in dependencies)
            ):
                raise ValueError("Delegation depends on an unknown delivery")
        ids = self._route(
            room, p["id"], reply.get("to", "all"), reply["message"], "message", parent=d["event"]
        )
        event = next(
            event for event in room["events"] if event.get("message") == room["deliveries"][ids[0]]["event"]
        )
        event.update(
            run=job["id"],
            workspace=job.get("workspace"),
            metadata=job.get("metadata"),
            diagnostics=job.get("diagnostics", ""),
            phase=room["phase"],
        )
        if room.get("chat_request") and reply.get("attention"):
            event["attention"] = reply["attention"]
        for request in requests:
            self._route(
                room,
                p["id"],
                request["to"],
                request["task"],
                "assignment",
                request.get("requires"),
                request.get("evidence_required", False),
                request.get("depends_on"),
                parent=d["event"],
            )
        d.update(status="answered", reply_applied=True, answered=time.time(), response_deliveries=ids)
        p.update(done=reply.get("done", False), last_run=job["id"])
        self._save(room)

    async def _turn(self, room, p, d):
        remote = self.peer(p)
        try:
            room["active"][p["id"]] = {"run": d.get("run"), "delivery": d["id"]}
            if not d.get("run"):
                d["run"] = room.get("approved_run") or uuid.uuid4().hex
                d["prompt"] = task_prompt(room, p, d["text"])
                d["prompt_chars"] = len(d["prompt"])
                d["provider"] = p["provider"]
            room["active"][p["id"]] = {"run": d["run"], "delivery": d["id"]}
            self._save(room)
            data = {
                "id": d["run"],
                "grant": p["grant"],
                "prompt": d["prompt"],
                "timeout": room["timeout"],
                "delivery": d["id"],
                "requires": d["requires"],
                "evidence_required": d["evidence_required"],
            }
            if p["provider"] == "codex" and room.get("codex_model"):
                data["model"] = room["codex_model"]
            job = await remote.request("POST", "/runner/jobs", json=data)
            if "model" in data and job.get("model") != data["model"]:
                raise ValueError("Update this worker before using a selected Codex model.")
            d["status"] = "processing"
            self._save(room)
            deadline = time.monotonic() + room["timeout"] + 30
            while True:
                work = {
                    key: job[key]
                    for key in (
                        "status",
                        "created",
                        "finished",
                        "activity",
                        "activity_omitted",
                        "diagnostics",
                        "metadata",
                        "workspace",
                        "error",
                        "branch",
                        "model",
                    )
                    if key in job
                }
                if work != d.get("work"):
                    d["work"] = work
                    self._save(room)
                if job["status"] in {"completed", "failed", "cancelled", "interrupted"}:
                    break
                if time.monotonic() > deadline:
                    raise ValueError("Participant exceeded its recorded deadline; inspect the run")
                job = await remote.request("GET", f"/runner/jobs/{d['run']}", params={"wait": "1"})
            if job["status"] != "completed":
                raise ValueError(job.get("error", "Participant turn did not finish"))
            if p["status"] == "stopped" or self.group(room, p["group"])["status"] == "stopped":
                d["status"] = "cancelled"
            else:
                self._apply_reply(room, p, d, job)
        except asyncio.CancelledError:
            raise
        except (aiohttp.ClientConnectionError, TimeoutError) as exc:
            d.update(
                status="processing", retry_at=time.time() + 3, error=str(exc) or "Awaiting host reconnection"
            )
        except Exception as exc:
            d.update(status="failed", error=str(exc))
            p["done"] = False
            self._event(room, "error", p["id"], str(exc), delivery=d["id"])
        finally:
            room["active"].pop(p["id"], None)
            self._save(room)
            await remote.close()

    def _schedule_synthesis(self, room):
        with self._transaction(room):
            if room["phase"] == "discussion" and room["hierarchical"]:
                room["phase"] = "group_synthesis"
                for group in room["groups"]:
                    if group["status"] == "active":
                        self._route(
                            room,
                            "coordinator",
                            group["representative"],
                            "Summarize your device team's contributions and evidence. Do not edit files or invent other teams' results.",
                            "assignment",
                        )
                return True
            room["phase"] = "synthesis"
            lead = next((g["representative"] for g in room["groups"] if g["status"] == "active"), None)
            if lead:
                self._route(
                    room,
                    "coordinator",
                    lead,
                    "Provide the final synthesis of this team's contributions. Do not make further edits. Distinguish verified results, branch/artifact evidence, and unresolved work.",
                    "assignment",
                )
                return True
            return False

    async def _coordinate(self, room):
        jobs, sends = {}, {}
        wake = self.wakes[room["id"]] = asyncio.Event()
        try:
            while True:
                if not self.authorized(room["owner"]):
                    raise PermissionError("Controller authorization revoked")
                now = time.time()
                if now > room["started"] + 7200:
                    room["status"] = "time_limit"
                    break
                for d in room["deliveries"].values():
                    if d["status"] in {"queued", "delivered"} and d["expires"] <= now:
                        d.update(status="expired", needs_ack="receipt" not in d)
                    if (
                        d["kind"] == "assignment"
                        and d["status"] == "delivered"
                        and any(
                            room["deliveries"][dep]["status"] in {"failed", "cancelled", "expired"}
                            for dep in d["depends_on"]
                        )
                    ):
                        d.update(status="failed", error="A required dependency did not succeed")
                if not room["pause_requested"]:
                    for p in room["participants"]:
                        pid = p["id"]
                        if p["status"] == "stopped":
                            continue
                        if pid not in sends and any(
                            d["recipient"] == pid
                            and (d["status"] == "queued" or d.get("needs_ack"))
                            and d["retry_at"] <= now
                            for d in room["deliveries"].values()
                        ):
                            sends[pid] = asyncio.create_task(self._deliver(room, pid))
                        if (
                            pid in jobs
                            or len(jobs) >= room.get("concurrency", 4)
                            or p["status"] != "active"
                            or self.group(room, p["group"])["status"] != "active"
                        ):
                            continue
                        if (
                            sum(self.member(room, other)["device_id"] == p["device_id"] for other in jobs)
                            >= 4
                        ):
                            continue
                        assignments = [
                            room["deliveries"][key]
                            for key in room["queue"]
                            if key in room["deliveries"]
                            and room["deliveries"][key]["recipient"] == pid
                            and room["deliveries"][key]["status"] not in TERMINAL
                        ][:1]
                        for d in assignments:
                            if (
                                d["recipient"] != pid
                                or d["status"] not in {"delivered", "processing"}
                                or d["retry_at"] > now
                            ):
                                continue
                            if any(
                                room["deliveries"][dep]["status"] != "answered" for dep in d["depends_on"]
                            ):
                                continue
                            # A new prompt includes only acknowledged messages. Wait for this
                            # participant's inbox before freezing it, even during a delivery retry.
                            if not d.get("run") and any(
                                incoming["recipient"] == pid
                                and incoming["kind"] in {"message", "notice"}
                                and incoming["status"] == "queued"
                                for incoming in room["deliveries"].values()
                            ):
                                continue
                            if not d.get("counted"):
                                if room["turns"] >= room["max_turns"]:
                                    break
                                room["turns"] += 1
                                d["counted"] = True
                            jobs[pid] = asyncio.create_task(self._turn(room, p, d))
                            break
                pending = [
                    d
                    for d in room["deliveries"].values()
                    if d["kind"] == "assignment" and d["status"] not in TERMINAL
                ]
                if not jobs and not sends:
                    if room["pause_requested"]:
                        room["status"] = "paused"
                        break
                    if any(
                        d["status"] == "failed" and d.get("blocking", True)
                        for d in room["deliveries"].values()
                        if d["kind"] == "assignment"
                    ):
                        room["status"] = "blocked"
                        break
                    if pending and all(
                        self.member(room, d["recipient"])["status"] != "active"
                        or self.group(room, d["group"])["status"] != "active"
                        for d in pending
                    ):
                        room["status"] = "paused"
                        break
                    if (
                        pending
                        and room["turns"] >= room["max_turns"]
                        and not any(d.get("counted") for d in pending)
                    ):
                        room["status"] = "turn_limit"
                        break
                    live_messages = [d for d in room["deliveries"].values() if d["status"] == "queued"]
                    if not pending and not live_messages:
                        if room.get("chat_request"):
                            delegated = any(
                                d["kind"] == "assignment" and d["sender"].startswith("p")
                                for d in room["deliveries"].values()
                            )
                            if (
                                delegated
                                and room["phase"] == "discussion"
                                and room["turns"] < room["max_turns"]
                            ):
                                room["phase"] = "chat_summary"
                                self._route(
                                    room,
                                    "coordinator",
                                    room["chat_lead"],
                                    "Summarize the replies and evidence for the user. Distinguish verified results and unresolved work.",
                                    "assignment",
                                )
                                continue
                            room["status"] = "finished"
                            break
                        active_members = [
                            p
                            for p in room["participants"]
                            if p["status"] != "stopped"
                            and self.group(room, p["group"])["status"] != "stopped"
                        ]
                        if any(not p["done"] for p in active_members):
                            room["status"] = "awaiting_input"
                            break
                        if room["phase"] in {"discussion", "group_synthesis"} and self._schedule_synthesis(
                            room
                        ):
                            continue
                        room["status"] = "finished"
                        break
                room["status"] = (
                    "waiting_network"
                    if pending and not jobs and any(d["error"] if "error" in d else False for d in pending)
                    else "running"
                )
                self._save(room)
                sleeper = asyncio.create_task(wake.wait())
                waiting = set(jobs.values()) | set(sends.values()) | {sleeper}
                done, _ = await asyncio.wait(waiting, timeout=1, return_when=asyncio.FIRST_COMPLETED)
                if not sleeper.done():
                    sleeper.cancel()
                await asyncio.gather(sleeper, return_exceptions=True)
                wake.clear()
                for mapping in [jobs, sends]:
                    for pid, task in list(mapping.items()):
                        if task in done:
                            task.result()
                            mapping.pop(pid)
        except asyncio.CancelledError:
            if room["status"] in {"running", "waiting_network"}:
                room["status"] = "interrupted"
        except Exception as exc:
            room["status"] = "blocked"
            self._event(room, "error", "coordinator", str(exc))
        finally:
            for task in [*jobs.values(), *sends.values()]:
                task.cancel()
            await asyncio.gather(*jobs.values(), *sends.values(), return_exceptions=True)
            self.wakes.pop(room["id"], None)
            self._event(
                room,
                "status",
                "coordinator",
                f"Room {room['status']}; {room['turns']}/{room['max_turns']} turns.",
            )
            self.tasks.pop(room["id"], None)

    async def control(self, owner, identity, target, operation):
        room = self.get(owner, identity)
        if operation not in {"pause", "resume", "stop"}:
            raise ValueError("Choose pause, resume or stop")
        group = self.group(room, target) if target.startswith("g") else None
        members = (
            [self.member(room, pid) for pid in group["members"]] if group else [self.member(room, target)]
        )
        status = {"pause": "paused", "resume": "active", "stop": "stopped"}[operation]
        if group:
            if group["status"] == "stopped" and operation != "stop":
                raise ValueError("A stopped team cannot resume in this room")
            group["status"] = status
        else:
            if members[0]["status"] == "stopped" and operation != "stop":
                raise ValueError("A stopped agent cannot resume in this room")
            members[0]["status"] = status
        if operation == "stop":
            for p in members:
                p["status"] = "stopped"
                for d in room["deliveries"].values():
                    if (
                        d["recipient"] == p["id"]
                        and d["kind"] == "assignment"
                        and d["status"] not in TERMINAL
                    ):
                        if d.get("run"):
                            with suppress(Exception):
                                await asyncio.wait_for(self._stop_job(p, d["run"]), 8)
                        d["status"] = "cancelled"
        self._event(room, "status", "user", f"{target}: {operation}")
        if wake := self.wakes.get(identity):
            wake.set()
        if (
            operation == "resume"
            and room["status"] == "paused"
            and not room["pause_requested"]
            and identity not in self.tasks
        ):
            await self.start(owner, identity)
        return self.public(room)

    def representative(self, owner, identity, group, member):
        room = self.get(owner, identity)
        g = self.group(room, group)
        if member not in g["members"] or self.member(room, member)["status"] != "active":
            raise ValueError("Choose an active member of this team")
        g["representative"] = member
        self._event(room, "status", "user", f"{member} now represents {group}")
        return self.public(room)

    async def stop(self, owner, identity):
        room = self.get(owner, identity)
        room["status"] = "cancelled"
        task = self.tasks.get(identity)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        cancellations = []
        for d in room["deliveries"].values():
            if d["status"] not in TERMINAL:
                if d.get("run"):
                    cancellations.append(self._stop_job(self.member(room, d["recipient"]), d["run"]))
                d["status"] = "cancelled"
        if cancellations:
            await asyncio.gather(*(asyncio.wait_for(c, 8) for c in cancellations), return_exceptions=True)
        self._save(room)
        return self.public(room)

    def skip_chat_step(self, owner, identity, delivery, affected):
        room = self.get(owner, identity)
        if not room.get("chat_request"):
            raise ValueError("Only chat steps support skipping")
        keys = [delivery, *(item["id"] for item in affected)]
        if any(room["deliveries"][key]["status"] == "processing" for key in keys):
            raise ValueError("Wait for active work to settle before skipping this step")
        if all(room["deliveries"][key].get("error") == "Skipped by you" for key in keys):
            return
        with self._transaction(room):
            for key in keys:
                item = room["deliveries"][key]
                if item["status"] != "answered":
                    item.update(status="cancelled", blocking=False, error="Skipped by you")
            self._event(
                room, "status", "user", f"Skipped a blocked step and {len(affected)} dependent steps."
            )
        if wake := self.wakes.get(identity):
            wake.set()

    @staticmethod
    def public(room):
        deliveries = {
            identity: {key: value for key, value in delivery.items() if key not in {"work", "prompt"}}
            for identity, delivery in room.get("deliveries", {}).items()
        }
        value = LegacyRooms.public({**room, "deliveries": deliveries})
        value["usage_observation"] = {
            "prepared_runs": sum(bool(d.get("run")) for d in room.get("deliveries", {}).values()),
            "codex_prompt_chars": sum(
                d.get("prompt_chars", 0)
                for d in room.get("deliveries", {}).values()
                if d.get("provider") == "codex"
            ),
            "note": "Prepared prompt characters, not billed tokens, account quota, or dollars. CLI internal context/tools and output are excluded. Retries reuse the same run ID.",
        }
        value.pop("patch_plans", None)
        value.pop("migration_checkpoint", None)
        value.pop("chat_history", None)
        value.pop("chat_notes", None)
        return value

    async def patch_preview(self, owner, identity, source_run, destination):
        room = self.get(owner, identity)
        source = next(
            (
                d
                for d in room["deliveries"].values()
                if d.get("run") == source_run and d["status"] == "answered"
            ),
            None,
        )
        target = self.member(room, destination)
        if source is None or target["mode"] != "work":
            raise ValueError("Choose a completed source run and an editing participant's isolated worktree")
        remote = self.peer(self.member(room, source["recipient"]))
        try:
            artifact = await remote.request("GET", f"/runner/jobs/{source_run}/artifact")
        finally:
            await remote.close()
        plan = uuid.uuid4().hex
        room.setdefault("patch_plans", {})[plan] = {
            "artifact": artifact,
            "target": destination,
            "source": source["recipient"],
            "expires": time.time() + 300,
        }
        self._save(room)
        return {
            "plan": plan,
            "target": destination,
            **{k: artifact[k] for k in ["files", "sha256", "preview"]},
        }

    async def patch_apply(self, owner, identity, plan):
        room = self.get(owner, identity)
        proposal = room.get("patch_plans", {}).get(plan)
        if proposal and proposal.get("result"):
            return proposal["result"]
        if proposal is None or proposal["expires"] < time.time():
            raise ValueError("Patch preview expired; review the changes again")
        target = self.member(room, proposal["target"])
        remote = self.peer(target)
        try:
            result = await remote.request(
                "POST", "/runner/artifacts", json={"grant": target["grant"], "artifact": proposal["artifact"]}
            )
        finally:
            await remote.close()
        proposal["result"] = result
        self._route(
            room,
            "user",
            target["id"],
            f"Reviewed patch {proposal['artifact']['sha256']} from {proposal['source']} applied to your isolated worktree. Inspect these files before using them: {', '.join(proposal['artifact']['files'])}",
            "notice",
        )
        self._save(room)
        return result

    def prepare_move(self, owner, identity, destination):
        from .runners_ids import identifier

        room = self.get(owner, identity)
        identifier(destination)
        if room.get("migration_checkpoint"):
            if room["migration_checkpoint"]["destination"] != destination:
                raise ValueError("Retry the recorded destination to avoid two dispatchers")
            return copy.deepcopy(room["migration_checkpoint"])
        if (
            identity in self.tasks
            or room["status"] not in {"paused", "draft", "awaiting_input", "turn_limit", "finished"}
            or any(d["status"] == "processing" for d in room["deliveries"].values())
        ):
            raise ValueError("Pause and settle all active or uncertain runs before moving the coordinator")
        checkpoint_room = copy.deepcopy(room)
        checkpoint_room.pop("patch_plans", None)
        for delivery in checkpoint_room["deliveries"].values():
            if delivery["status"] in TERMINAL:
                delivery.pop("prompt", None)
        checkpoint_room.update(status="paused", active={}, pause_requested=True)
        raw = json.dumps(checkpoint_room).encode()
        if len(raw) > 16 * 1024 * 1024:
            raise ValueError(
                "Room exceeds the 16 MB checkpoint limit; export its summary and start a new task"
            )
        encoded = base64.b64encode(zlib.compress(raw)).decode()
        if len(encoded) > 1500000:
            raise ValueError("Compressed checkpoint exceeds the transfer limit")
        checkpoint = {"id": uuid.uuid4().hex, "destination": destination, "data": encoded}
        checkpoint["sha256"] = hashlib.sha256(json.dumps(checkpoint, sort_keys=True).encode()).hexdigest()
        # Relinquish dispatch before credentials leave this coordinator; no unsafe rollback.
        room.update(status="migrated", migrated_to=destination, migration_checkpoint=checkpoint)
        self._save(room)
        return copy.deepcopy(checkpoint)

    def import_move(self, owner, checkpoint, this_device):
        if checkpoint.get("destination") != this_device:
            raise PermissionError("Coordinator checkpoint is bound to a different destination device")
        signed = {key: value for key, value in checkpoint.items() if key != "sha256"}
        if hashlib.sha256(json.dumps(signed, sort_keys=True).encode()).hexdigest() != checkpoint.get(
            "sha256"
        ):
            raise ValueError("Coordinator checkpoint integrity check failed")
        decoder = zlib.decompressobj()
        raw = decoder.decompress(base64.b64decode(checkpoint["data"], validate=True), 16 * 1024 * 1024 + 1)
        if len(raw) > 16 * 1024 * 1024 or decoder.unconsumed_tail or decoder.unused_data or not decoder.eof:
            raise ValueError("Invalid or oversized checkpoint")
        room = json.loads(raw)
        from .runners_ids import identifier

        identifier(room["id"])
        if existing := self.rooms.get(room["id"]):
            if existing.get("imported_checkpoint") == checkpoint["id"] and existing["owner"] == owner:
                return self.public(existing)
            prior = existing.get("migration_checkpoint", {}).get("id")
            if room["id"] in self.tasks or not prior or prior not in room.get("coordinator_lineage", []):
                raise ValueError("A different room already uses this ID on the destination")
        room = copy.deepcopy(room)
        room.update(
            owner=owner,
            imported_checkpoint=checkpoint["id"],
            status="paused",
            active={},
            pause_requested=True,
        )
        room.setdefault("coordinator_lineage", []).append(checkpoint["id"])
        self.rooms[room["id"]] = room
        self._save(room)
        return self.public(room)
