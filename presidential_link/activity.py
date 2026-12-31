"""User-visible provider activity stored with a run."""

from __future__ import annotations

import json
import re

MAX_ITEMS = 80
MAX_OUTPUT = 6000

_CREDENTIAL = re.compile(
    r"(?i)(\b(?:authorization\s*[:=]\s*bearer\s+|"
    r"(?:[a-z0-9_]*(?:token|password|secret|api[_-]?key))\s*[:=]\s*))"
    r"""(?:"[^"\n]*"|'[^'\n]*'|[^\s,;]+)"""
)
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*", re.DOTALL)


def log_text(value, limit=MAX_OUTPUT):
    if not isinstance(value, str):
        return ""
    clean = _CREDENTIAL.sub(r"\1[redacted]", _PRIVATE_KEY.sub("[private key redacted]", value))
    if len(clean) > limit:
        clean = "[Earlier output omitted]\n" + clean[-limit:]
    return clean


class RunActivity:
    def __init__(self, job):
        self.job = job
        self.items = job.setdefault("activity", [])
        self.omitted = 0
        self.by_id = {}
        self.pending = b""
        self.discard_line = False

    def feed(self, chunk):
        if self.job["provider"] != "codex":
            return False
        lines = (self.pending + chunk).split(b"\n")
        self.pending = lines.pop()
        changed = False
        for line in lines:
            if self.discard_line:
                self.discard_line = False
                continue
            changed = self.line(line) or changed
        if len(self.pending) > 512 * 1024:
            self.pending = b""
            self.discard_line = True
        return changed

    def finish(self):
        if not self.discard_line and self.pending:
            self.line(self.pending)
        self.pending = b""

    def line(self, line):
        try:
            event = json.loads(line)
        except (UnicodeDecodeError, ValueError):
            return False
        if not isinstance(event, dict):
            return False
        kind = event.get("type")
        if not isinstance(kind, str):
            return False
        if kind in {"error", "turn.failed"}:
            error = event.get("error", {})
            detail = error.get("message") if isinstance(error, dict) else error
            self.job["provider_error"] = log_text(detail or event.get("message"), 1000)
            return True
        if kind not in {"item.started", "item.updated", "item.completed"}:
            return False
        item = event.get("item")
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            return False
        identity = item["id"][:200]
        status = item.get("status")
        work = {
            "id": identity,
            "kind": item.get("type"),
            "status": status
            if isinstance(status, str) and status in {"in_progress", "completed", "failed", "declined"}
            else ("completed" if kind == "item.completed" else "in_progress"),
        }
        match item.get("type"):
            case "command_execution":
                work.update(
                    command=log_text(item.get("command"), 2000),
                    output=log_text(item.get("aggregated_output")),
                )
                if type(item.get("exit_code")) is int:
                    work["exit_code"] = item["exit_code"]
            case "file_change":
                changes = item.get("changes")
                if not isinstance(changes, list):
                    return False
                work["files"] = [
                    {"path": log_text(change.get("path"), 400), "kind": log_text(change.get("kind"), 40)}
                    for change in changes[:100]
                    if isinstance(change, dict)
                ]
            case "mcp_tool_call":
                work.update(tool=log_text(item.get("tool"), 180), server=log_text(item.get("server"), 180))
            case "web_search":
                work.update(query=log_text(item.get("query"), 240))
            case "todo_list":
                tasks = item.get("items")
                if not isinstance(tasks, list):
                    return False
                work["tasks"] = [
                    {"text": log_text(task.get("text"), 350), "completed": task.get("completed") is True}
                    for task in tasks[:30]
                    if isinstance(task, dict)
                ]
            case _:
                return False
        if previous := self.by_id.get(identity):
            for key in ("command", "output", "tool", "server", "query"):
                if not work.get(key) and previous.get(key):
                    work[key] = previous[key]
            work = {**previous, **work}
            if previous == work:
                return False
            previous.update(work)
        else:
            if len(self.items) >= MAX_ITEMS:
                removed = self.items.pop(0)
                self.by_id.pop(removed["id"], None)
                self.omitted += 1
                self.job["activity_omitted"] = self.omitted
            self.items.append(work)
            self.by_id[identity] = work
        return True
