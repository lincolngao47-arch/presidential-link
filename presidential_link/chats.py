"""Durable conversations that delegate bounded requests to the existing room engine."""

from __future__ import annotations

import copy
import re

from .activity import log_text
from .paths import read_json, write_private
from .providers import codex_model
from .runners_ids import identifier as checked_id

MENTION = re.compile(r"(?<![\w@])@([a-zA-Z0-9_-]{1,64})\b")
CONTEXT_LIMIT = 8000
LIVE_REQUESTS = {"preparing", "draft", "running", "waiting_network"}
PROGRESS_PRIORITY = {"": 0, "Done": 1, "Queued": 2, "Waiting": 3, "Needs you later": 4,
                     "Needs you": 5, "Working": 6}


def chat_progress(requests, quiet=False):
    """Summarize known run states without returning messages or work logs."""
    status, agents = "", {}

    def record(state, recipients=()):
        nonlocal status
        if PROGRESS_PRIORITY[state] > PROGRESS_PRIORITY[status]:
            status = state
        for identity in recipients:
            if identity and PROGRESS_PRIORITY[state] > PROGRESS_PRIORITY[agents.get(identity, "")]:
                agents[identity] = state

    for request in requests:
        room = request.get("room") or {}
        state = request["status"]
        if state in {"running", "waiting_network"}:
            active = room.get("active", {})
            actors = [p.get("agent_id") for p in room.get("participants", []) if p["id"] in active]
            record("Working" if state == "running" else "Waiting", actors)
        elif state in {"preparing", "draft"}:
            record("Queued", request.get("targets", ()))
        elif state == "finished":
            record("Done")
        elif state in {"turn_limit", "paused", "interrupted"}:
            record("Needs you later" if quiet else "Needs you")
        pending = [step["agent_id"] for step in request["attention"] if not step.get("decision")]
        if pending:
            record("Needs you later" if quiet else "Needs you", pending)
    return {"status": status, "agent_status": agents}


def clean(value, maximum, field):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= maximum:
        raise ValueError(f"Enter {field} of up to {maximum} characters")
    return value.strip()


class Chats:
    def __init__(self, directory, rooms):
        self.directory = directory
        self.rooms = rooms

    def save(self, chat):
        write_private(self.directory / f"{chat['id']}.json", chat)

    def get(self, owner, identity):
        chat = read_json(self.directory / f"{checked_id(identity)}.json")
        if not chat or chat["owner"] != owner:
            raise PermissionError("Conversation is unavailable for this controller")
        return chat

    def list(self, owner):
        chats = []
        for path in self.directory.glob("*.json"):
            chat = read_json(path)
            if chat["owner"] == owner:
                signals = (
                    self.request_progress(chat, request) for request in chat["requests"].values()
                )
                chats.append({
                    **{key: chat[key] for key in ("id", "title", "primary", "quiet")},
                    **chat_progress(signals, chat["quiet"]),
                })
        return sorted(chats, key=lambda item: not item["primary"])

    @staticmethod
    def settings(data):
        raw = data.get("members")
        if not isinstance(raw, list) or not 1 <= len(raw) <= 24:
            raise ValueError("Choose between one and 24 registered agents")
        members, aliases = [], set()
        for item in raw:
            agent = {
                "id": checked_id(item["id"]),
                "device_id": checked_id(item["device_id"]),
                **{
                    key: clean(item.get(key), limit, key)
                    for key, limit in (
                        ("name", 200),
                        ("device", 200),
                        ("provider", 30),
                        ("job", 200),
                        ("team", 200),
                        ("handle", 64),
                        ("team_handle", 64),
                    )
                },
                "project": str(item.get("project", ""))[:1000].strip(),
                "representative": bool(item.get("representative")),
            }
            if any(
                not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", agent[key]) or agent[key].casefold() == "everyone"
                for key in ("handle", "team_handle")
            ):
                raise ValueError("Use letters, numbers, underscores, or a dash for chat handles")
            if agent["handle"].casefold() in aliases:
                raise ValueError("Give each agent a unique chat handle")
            aliases.add(agent["handle"].casefold())
            members.append(agent)
        ids = {member["id"] for member in members}
        if len(ids) != len(members) or data.get("lead") not in ids:
            raise ValueError("Choose a team lead from distinct registered agents")
        reps = [member["device_id"] for member in members if member["representative"]]
        if len(reps) != len(set(reps)):
            raise ValueError("Choose one representative per device")
        return {"members": members, "lead": data["lead"]}

    def create(self, owner, data):
        identity = checked_id(data["id"])
        listed = self.list(owner)
        existing = next(
            (item for item in listed if item["id"] == identity or item["primary"] and data.get("primary")),
            None,
        )
        if existing:
            return self.view(self.get(owner, existing["id"]))
        if (self.directory / f"{identity}.json").exists():
            raise PermissionError("This conversation ID is already in use")
        chat = {
            "id": identity,
            "owner": owner,
            "title": clean(data.get("title"), 150, "a chat title"),
            "primary": bool(data.get("primary")),
            "quiet": False,
            **self.settings(data),
            "requests": {},
            "decisions": {},
        }
        self.save(chat)
        return self.view(chat)

    def config(self, chat, data):
        if "notes" in data:
            notes = data["notes"]
            if not isinstance(notes, str) or len(notes) > CONTEXT_LIMIT:
                raise ValueError(f"Shared context must be {CONTEXT_LIMIT:,} characters or fewer.")
            chat["notes"] = notes.strip()
        if "model" in data:
            chat["model"] = codex_model(data["model"])
        if "quiet" in data:
            if type(data["quiet"]) is not bool:
                raise ValueError("Do Not Disturb must be on or off")
            chat["quiet"] = data["quiet"]
        if "members" in data:
            chat.update(self.settings(data))
        if data.get("title"):
            chat["title"] = clean(data["title"], 150, "a chat title")
        self.save(chat)

    def room(self, chat, request):
        room = self.rooms.rooms.get(request["id"])
        if room and room["owner"] == chat["owner"] and room.get("chat_request"):
            return room
        return None

    def request_progress(self, chat, request):
        room = self.room(chat, request)
        return {
            "status": room["status"] if room else "blocked" if request["unavailable"] else "preparing",
            "room": room,
            "targets": request["targets"],
            "attention": [
                {**step, "decision": chat["decisions"].get(step["id"])}
                for step in self.attention(chat, request)
            ],
        }

    @staticmethod
    def targets(chat, text, author=None):
        members = chat["members"]
        by_alias = {m["handle"].casefold(): m["id"] for m in members}
        for m in sorted(members, key=lambda member: member["representative"]):
            by_alias.setdefault(m["team_handle"].casefold(), m["id"])
            if m["representative"] and m["team_handle"].casefold() not in {
                peer["handle"].casefold() for peer in members
            }:
                by_alias[m["team_handle"].casefold()] = m["id"]
        handles = [match.casefold() for match in MENTION.findall(text)]
        if "everyone" in handles:
            return [m["id"] for m in members]
        unknown = [handle for handle in handles if handle not in by_alias]
        if unknown:
            raise ValueError(f"Unknown mention @{unknown[0]}. Choose an agent or team from the suggestions.")
        return list(dict.fromkeys(by_alias[handle] for handle in handles)) or [
            author if author in {m["id"] for m in members} else chat["lead"]
        ]

    def history(self, chat, member, source_id):
        messages = []
        requests_before = []
        for earlier in chat["requests"].values():
            if earlier["id"] == source_id:
                break
            requests_before.append(earlier)
        for earlier in reversed(requests_before):
            if member in earlier["targets"]:
                messages.append({"speaker": "You", "text": earlier["text"][:1500]})
            if room := self.room(chat, earlier):
                for event in reversed(room["events"]):
                    author = next((p for p in room["participants"] if p["id"] == event["sender"]), None)
                    if event["kind"] == "message" and author and author.get("agent_id") == member:
                        messages.append({"speaker": author["name"], "text": event["text"][:1500]})
                        break
            if len(messages) >= 6:
                break
        return list(reversed(messages[:6]))

    def send(self, chat, data):
        identity = checked_id(data["id"])
        text = clean(data.get("text"), 12000, "a message")
        reply_to = data.get("reply_to")
        if previous := chat["requests"].get(identity):
            if previous["text"] != text or previous.get("reply_to") != reply_to:
                raise ValueError("Message ID is already used by a different request")
            return
        reply = self.find_message(chat, reply_to) if reply_to else None
        targets = self.targets(chat, text, reply["agent_id"] if reply else None)
        chat["requests"][identity] = {
            "id": identity,
            "text": text,
            "targets": targets,
            "reply_to": reply_to,
            "quote": reply["text"][:2500] if reply else "",
            "members": copy.deepcopy(chat["members"]),
            "lead": chat["lead"],
            "notes": chat.get("notes", ""),
            "model": chat.get("model", ""),
            "unavailable": {},
            "approved": False,
        }
        if reply and reply["question"] and reply_to not in chat["decisions"]:
            chat["decisions"][reply_to] = {"decision": "reply", "run_id": identity}
        self.save(chat)

    def find_message(self, chat, identity):
        for request in chat["requests"].values():
            if room := self.room(chat, request):
                for event in room["events"]:
                    if event["id"] != identity or event["kind"] != "message":
                        continue
                    member = next((p for p in room["participants"] if p["id"] == event["sender"]), None)
                    if member:
                        question = (event.get("attention") or {}).get("kind") == "question"
                        return {
                            "agent_id": member.get("agent_id"),
                            "question": question,
                            "text": event["attention"]["text"] if question else event["text"],
                        }
        raise ValueError("That reply is no longer available in this chat")

    def request(self, chat, identity):
        if request := chat["requests"].get(checked_id(identity)):
            return request
        raise ValueError("Unknown chat request")

    def plan(self, chat, request):
        return {
            **{key: request[key] for key in ("id", "approved", "text", "targets", "members")},
            "model": request.get("model", ""),
        }

    async def launch(self, chat, data):
        request = self.request(chat, data["id"])
        owner = chat["owner"]
        if room := self.room(chat, request):
            if room["status"] == "draft":
                await self.rooms.start(owner, request["id"])
            return
        if any(r["id"] != request["id"] and r["id"] in self.rooms.tasks for r in chat["requests"].values()):
            return
        members = {m["id"]: m for m in request["members"]}
        candidates = data.get("participants")
        if not isinstance(candidates, list) or len(candidates) > len(members):
            raise ValueError("Invalid runner list")
        unavailable = data.get("unavailable", {})
        if not isinstance(unavailable, dict) or any(key not in members for key in unavailable):
            raise ValueError("Invalid unavailable agent")
        request["unavailable"] = {
            key: str(reason)[:600] for key, reason in unavailable.items() if key in request["targets"]
        }
        self.save(chat)
        seen, roster, recipients, history = set(), [], [], {}
        for candidate in candidates:
            member = members.get(candidate.get("agent_id"))
            if not member or member["id"] in seen:
                raise ValueError("Grant must belong to a distinct selected agent")
            if request["approved"] and member["id"] not in request["targets"]:
                raise PermissionError("Approval is limited to the selected agent")
            if request["approved"] and candidate.get("single_run") != request["id"]:
                raise PermissionError("Editing requires a grant for this exact run")
            expected_model = request.get("model", "") if member["provider"] == "codex" else ""
            if candidate.get("model", "") != expected_model:
                raise PermissionError("Update the controller and worker to use the selected Codex model.")
            seen.add(member["id"])
            pid = candidate["participant"]
            roster.append(
                {
                    **candidate,
                    "id": pid,
                    "name": member["name"],
                    "role": member["job"],
                    "mode": "work" if request["approved"] else "discuss",
                    "device_id": member["device_id"],
                    "device_name": member["device"],
                    "provider": member["provider"],
                }
            )
            if member["id"] in request["targets"]:
                recipients.append(pid)
            history[pid] = self.history(chat, member["id"], request["id"])
        if not recipients:
            return
        groups = []
        for device in dict.fromkeys(p["device_id"] for p in roster):
            group = [p for p in roster if p["device_id"] == device]
            representative = next((p for p in group if members[p["agent_id"]]["representative"]), group[0])
            groups.append(
                {
                    "device_id": device,
                    "name": members[group[0]["agent_id"]]["team"],
                    "representative": representative["id"],
                }
            )
        objective = request["text"]
        if request["quote"]:
            objective += "\n\nUser is replying to this earlier message:\n" + request["quote"]
        self.rooms.create(
            owner,
            {
                "id": request["id"],
                "title": chat["title"],
                "objective": objective,
                "participants": roster,
                "groups": groups,
                "max_turns": 1 if request["approved"] else 4,
                "concurrency": 1,
                "context_chars": 12000,
                "chat_seed": {
                    "lead": next(
                        (p["id"] for p in roster if p["agent_id"] == request["lead"]), recipients[0]
                    ),
                    "recipients": recipients,
                    "history": history,
                    "notes": request.get("notes", ""),
                    "model": request.get("model", ""),
                    "approved_run": request["id"] if request["approved"] else None,
                },
            },
        )
        await self.rooms.start(owner, request["id"])

    def attention(self, chat, request):
        for member_id, reason in request["unavailable"].items():
            yield {
                "id": f"{request['id']}:{member_id}",
                "kind": "offline",
                "agent_id": member_id,
                "text": reason,
                "request": request["id"],
                "affected": [],
            }
        if not (room := self.room(chat, request)):
            return
        for event in room["events"]:
            member = next((p for p in room["participants"] if p["id"] == event["sender"]), None)
            if not member:
                continue
            if info := event.get("attention"):
                yield {
                    **info,
                    "id": event["id"],
                    "agent_id": member["agent_id"],
                    "request": request["id"],
                    "affected": [
                        {"id": f"{event['id']}:{index}", "text": text}
                        for index, text in enumerate(info.get("blocked_steps", []))
                    ],
                }
            elif event["kind"] == "error" and (delivery := event.get("delivery")):
                sign_in = re.search(r"sign[ -]in|log[ -]in|authentication", event["text"], re.IGNORECASE)
                yield {
                    "id": event["id"],
                    "agent_id": member["agent_id"],
                    "request": request["id"],
                    "kind": "sign_in" if sign_in else "blocked",
                    "text": "Sign in to this provider on the device, then retry."
                    if sign_in
                    else "This agent could not finish. Open Details for the cause.",
                    "delivery": delivery,
                    "affected": self.dependents(room, delivery),
                }

    @staticmethod
    def dependents(room, source):
        blocked = {source}
        for delivery in room["deliveries"].values():
            if blocked.intersection(delivery["depends_on"]):
                blocked.add(delivery["id"])
        return [
            {"id": identity, "text": room["deliveries"][identity]["text"]}
            for identity in room["deliveries"]
            if identity != source and identity in blocked
        ]

    def decide(self, chat, data):
        identity, action = data["step"], data["decision"]
        if action not in {"allow", "deny", "skip"}:
            raise ValueError("Unknown decision")
        if prior := chat["decisions"].get(identity):
            if prior["decision"] != action:
                raise ValueError("A decision was already recorded")
            return prior
        step, request = next(
            (
                (step, request)
                for request in chat["requests"].values()
                for step in self.attention(chat, request)
                if step["id"] == identity
            ),
            (None, None),
        )
        if not step:
            raise ValueError("This step is unavailable")
        result = {"decision": action}
        if action == "allow":
            if step["kind"] not in {"edit", "major"}:
                raise ValueError("This step does not request edit permission")
            if step["kind"] == "major" and data.get("major_confirmed") is not True:
                raise ValueError("Review and explicitly approve the major change")
            member = next(m for m in request["members"] if m["id"] == step["agent_id"])
            if not member["project"]:
                raise ValueError("Set a project folder for this agent first")
            approval = checked_id(data["run_id"])
            if approval in chat["requests"] or approval in self.rooms.rooms:
                raise ValueError("Run ID is already in use")
            chat["requests"][approval] = {
                "id": approval,
                "text": step["text"],
                "targets": [member["id"]],
                "quote": "",
                "members": [member],
                "lead": member["id"],
                "unavailable": {},
                "approved": True,
                "reply_to": identity,
                "model": request.get("model", ""),
            }
            result["run_id"] = approval
        elif action == "deny" and step["kind"] not in {"edit", "major"}:
            raise ValueError("Use Skip this step for a blocker")
        elif action == "skip":
            if sorted(data.get("affected", [])) != sorted(item["id"] for item in step["affected"]):
                raise ValueError("Dependent work changed. Review the updated list before skipping.")
            if step.get("delivery"):
                room = self.room(chat, request)
                self.rooms.skip_chat_step(chat["owner"], room["id"], step["delivery"], step["affected"])
        chat["decisions"][identity] = result
        self.save(chat)
        return result

    def retry(self, chat, data):
        identity = checked_id(data["id"])
        if identity in chat["requests"]:
            return
        for request in chat["requests"].values():
            step = next((item for item in self.attention(chat, request) if item["id"] == data["step"]), None)
            if (
                step
                and request["approved"]
                and not self.room(chat, request)
                and not chat["decisions"].get(step["id"])
            ):
                request["unavailable"] = {}
                self.save(chat)
                return
            if step and not request["approved"] and step["kind"] in {"offline", "sign_in", "blocked"}:
                chat["requests"][identity] = {
                    **request,
                    "id": identity,
                    "targets": [step["agent_id"]],
                    "lead": step["agent_id"],
                    "unavailable": {},
                }
                chat["decisions"][step["id"]] = {"decision": "retry", "run_id": identity}
                self.save(chat)
                return
        raise ValueError("This step needs a new chat instruction before it can run again")

    async def artifact(self, chat, data):
        request = self.request(chat, data["id"])
        room = self.room(chat, request)
        if not request["approved"] or not room or room["status"] != "finished":
            raise ValueError("Wait for the approved edit to finish")
        remote = self.rooms.peer(room["participants"][0])
        try:
            result = await remote.request("GET", f"/runner/jobs/{request['id']}/artifact")
        finally:
            await remote.close()
        return {key: result[key] for key in ("preview", "files", "sha256")}

    async def continue_request(self, chat, data):
        request = self.request(chat, data["id"])
        room = self.room(chat, request)
        if not room or room.get("approved_run"):
            raise ValueError("An approved edit is limited to its original run")
        if room["status"] not in {"turn_limit", "interrupted", "paused"}:
            raise ValueError("This request is not ready to continue")
        if any(r["id"] != request["id"] and r["id"] in self.rooms.tasks for r in chat["requests"].values()):
            raise ValueError("Wait for the current chat request to finish")
        await self.rooms.start(chat["owner"], room["id"], 4 if room["status"] == "turn_limit" else 0)

    def view(self, chat):
        value = {key: chat[key] for key in ("id", "title", "quiet", "primary", "members", "lead")}
        value.update(notes=chat.get("notes", ""), model=chat.get("model", ""))
        requests = []
        for request in chat["requests"].values():
            progress = self.request_progress(chat, request)
            room = progress["room"]
            requests.append(
                {
                    **self.plan(chat, request),
                    **progress,
                    "quote": request["quote"],
                    "room": self.rooms.public(room) if room else None,
                }
            )
        value["requests"] = requests
        return value

    def work(self, chat, identity):
        request = self.request(chat, identity)
        room = self.room(chat, request)
        result = {
            "status": room["status"] if room else "preparing",
            "turns": room["turns"] if room else 0,
            "runs": [],
            "unavailable": {key: log_text(reason, 800) for key, reason in request["unavailable"].items()},
        }
        if room is None:
            return result
        participants = {member["id"]: member for member in room["participants"]}
        for delivery in room["deliveries"].values():
            if delivery["kind"] != "assignment":
                continue
            member = participants[delivery["recipient"]]
            work = delivery.get("work", {})
            metadata = work.get("metadata") or {}
            workspace = work.get("workspace") or {}
            result["runs"].append(
                {
                    "agent": member["name"],
                    "device": member["device_name"],
                    "provider": member["provider"],
                    "model": work.get("model") or (request.get("model") if member["provider"] == "codex" else None),
                    "session_id": log_text(metadata.get("session_id"), 80),
                    "status": delivery["status"],
                    "provider_status": work.get("status"),
                    "started": work.get("created"),
                    "finished": work.get("finished"),
                    "branch": work.get("branch") or member["branch"],
                    "scope": log_text(delivery["text"], 1600),
                    "activity": work.get("activity"),
                    "omitted": work.get("activity_omitted", 0),
                    "usage": metadata.get("usage"),
                    "changed_files": workspace.get("changes", []),
                    "error": log_text(work.get("error") or delivery.get("error"), 1600),
                    "diagnostics": log_text(work.get("diagnostics"), 4000),
                }
            )
        return result
