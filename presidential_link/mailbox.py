"""Durable, ordered, idempotent delivery acknowledgements for task-scoped runners."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from .paths import read_json, write_private
from .runners_ids import identifier


class Mailbox:
    def __init__(self, directory: Path):
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)

    def load(self, grant):
        return read_json(self.directory / f"{identifier(grant['id'])}.json", {"messages": {}, "sequence": 0})

    def save(self, grant, value):
        write_private(self.directory / f"{identifier(grant['id'])}.json", value)

    def receive(self, grant, envelope):
        identity = identifier(envelope["id"])
        if envelope.get("room") != grant["room"] or envelope.get("recipient") != grant["participant"]:
            raise PermissionError("Message is outside this task grant")
        sequence = envelope.get("sequence")
        if not isinstance(sequence, int) or not 1 <= sequence <= 10000:
            raise ValueError("Invalid message sequence")
        if envelope.get("kind") not in {"message", "assignment", "notice"}:
            raise ValueError("Invalid message kind")
        if not isinstance(envelope.get("text"), str) or len(envelope["text"]) > 32000:
            raise ValueError("Message must be text of at most 32000 characters")
        if not isinstance(envelope.get("expires"), (int, float)):
            raise ValueError("Invalid message expiry")
        digest = hashlib.sha256(json.dumps(envelope, sort_keys=True).encode()).hexdigest()
        mailbox = self.load(grant)
        previous = mailbox["messages"].get(identity)
        if previous:
            if previous["hash"] != digest:
                raise ValueError("Message ID already has different content")
            return self.receipt(previous)
        if any(m["envelope"]["sequence"] == sequence for m in mailbox["messages"].values()):
            raise ValueError("Sequence already belongs to a different message")
        if len(mailbox["messages"]) >= 4096 or sequence > mailbox["sequence"] + 128:
            raise ValueError("Mailbox delivery limit exceeded")
        item = {"envelope": envelope, "hash": digest, "status": "queued", "received": time.time()}
        mailbox["messages"][identity] = item
        while next_message := next(
            (m for m in mailbox["messages"].values() if m["envelope"]["sequence"] == mailbox["sequence"] + 1),
            None,
        ):
            next_message["status"] = (
                "delivered" if next_message["envelope"]["expires"] > time.time() else "expired"
            )
            next_message["acknowledged"] = time.time()
            mailbox["sequence"] += 1
        self.save(grant, mailbox)
        return self.receipt(item)

    @staticmethod
    def receipt(item):
        return {
            "id": item["envelope"]["id"],
            "sequence": item["envelope"]["sequence"],
            "status": item["status"],
            "acknowledged": item.get("acknowledged"),
            "run": item.get("run"),
        }

    def get(self, grant, identity):
        item = self.load(grant)["messages"].get(identifier(identity))
        if not item:
            raise ValueError("Message was not delivered to this task grant")
        return item

    def begin(self, grant, identity, run):
        mailbox = self.load(grant)
        item = mailbox["messages"].get(identifier(identity))
        if (
            not item
            or item["envelope"]["kind"] != "assignment"
            or item["status"] not in {"delivered", "processing"}
        ):
            raise ValueError("Assignment must be acknowledged before execution")
        if item["envelope"]["expires"] <= time.time():
            raise ValueError("Assignment expired")
        if item.get("run") and item["run"] != run:
            raise ValueError("Assignment is already bound to a different run")
        item.update(run=run, status="processing")
        self.save(grant, mailbox)

    def finish(self, grant, identity, status):
        mailbox = self.load(grant)
        if item := mailbox["messages"].get(identity):
            item["status"] = "answered" if status == "completed" else status
            self.save(grant, mailbox)
