"""Persistent device teams and explicit capability records, not provider-brand guesses."""

from __future__ import annotations

import copy
import platform
import re
import subprocess
import time
import uuid
from pathlib import Path

from .paths import read_json, write_private
from .workspace import PROVIDERS, resolve_tool, tool_environment

GENERAL = ["plan", "code", "review", "test", "docs"]


def capability_list(value):
    if (
        not isinstance(value, list)
        or len(value) > 32
        or any(not isinstance(tag, str) or not re.fullmatch(r"[a-z][a-z0-9_.:-]{0,63}", tag) for tag in value)
    ):
        raise ValueError("Use up to 32 capability tags, such as code, review, test, gpu or windows")
    return sorted(set(value))


class TeamRegistry:
    def __init__(self, directory: Path, device_id: str, name: str):
        self.path = directory / "team.json"
        self.device_id = device_id
        self.data = read_json(
            self.path,
            {"name": name + " team", "responsibility": "General development", "agents": [], "revision": 0},
        )

    def save(self):
        self.data["revision"] += 1
        write_private(self.path, self.data)

    def inventory(self):
        result = copy.deepcopy(self.data)
        result["device_id"] = self.device_id
        result["platform"] = platform.system()
        for agent in result["agents"]:
            agent["cli_available"] = bool(resolve_tool(agent["provider"]))
            agent["authentication"] = "not checked; verified by actual task execution"
        return result

    def profile(self, data):
        for field in ["name", "responsibility"]:
            value = data.get(field)
            if not isinstance(value, str) or not 1 <= len(value.strip()) <= 1000:
                raise ValueError("Team name and responsibility must be nonempty text (up to 1000 characters)")
            self.data[field] = value.strip()
        self.save()
        return self.inventory()

    def member(self, identity):
        member = next((agent for agent in self.data["agents"] if agent["id"] == identity), None)
        if member is None:
            raise ValueError("Unknown registered agent")
        return member

    def upsert(self, data):
        provider = data.get("provider")
        if provider not in PROVIDERS:
            raise ValueError("Unsupported coding provider")
        for key in ["name", "job"]:
            if not isinstance(data.get(key), str) or not 1 <= len(data[key].strip()) <= 200:
                raise ValueError("Agent name and job must be nonempty text (up to 200 characters)")
        model = data.get("model_profile", "")
        if not isinstance(model, str) or len(model) > 200:
            raise ValueError("Model/profile label must be at most 200 characters")
        caps = capability_list(data.get("capabilities", GENERAL))
        identity = data.get("id") or uuid.uuid4().hex
        if not re.fullmatch(r"[a-f0-9]{32}", identity):
            raise ValueError("Invalid agent identifier")
        previous = next((a for a in self.data["agents"] if a["id"] == identity), None)
        if previous is None and len(self.data["agents"]) >= 32:
            raise ValueError("This device already has 32 registered agents")
        evidence = previous.get("evidence", []) if previous else []
        if previous and (previous["provider"] != provider or previous.get("model_profile", "") != model):
            evidence = []
        value = {
            "id": identity,
            "name": data["name"].strip(),
            "job": data["job"].strip(),
            "provider": provider,
            "model_profile": model,
            "capabilities": caps,
            "evidence": [e for e in evidence if e["capability"] in caps],
            "enabled": bool(data.get("enabled", True)),
            "updated": time.time(),
        }
        self.data["agents"] = [a for a in self.data["agents"] if a["id"] != identity] + [value]
        self.save()
        return self.inventory()

    def check(self, identity):
        member = self.member(identity)
        executable = resolve_tool(member["provider"])
        if executable is None:
            result = {"available": False, "error": "CLI not found", "checked": time.time()}
        else:
            try:
                response = subprocess.run(
                    [executable, "--version"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    env=tool_environment(),
                )
                result = {
                    "available": response.returncode == 0,
                    "version": (response.stdout or response.stderr)[:2000],
                    "checked": time.time(),
                    "authentication": "not checked",
                }
            except (OSError, subprocess.SubprocessError) as exc:
                result = {"available": False, "error": str(exc), "checked": time.time()}
        member["probe"] = result
        gpu = False
        if executable := resolve_tool("nvidia-smi"):
            try:
                report = subprocess.run(
                    [executable, "--query-gpu=name", "--format=csv,noheader"],
                    capture_output=True,
                    text=True,
                    timeout=3,
                    env=tool_environment(),
                )
                gpu = report.returncode == 0 and bool(report.stdout.strip())
            except (OSError, subprocess.SubprocessError):
                pass
        member["probe"]["hardware"] = {"windows": platform.system() == "Windows", "gpu": gpu}
        self.save()
        return self.inventory()

    def record_evidence(self, identity, capabilities, job, note):
        member = self.member(identity)
        caps = capability_list(capabilities)
        if not set(caps).issubset(member["capabilities"]):
            raise ValueError("Evidence must refer to this agent's declared capabilities")
        if job.get("status") != "completed" or job.get("agent_id") != identity:
            raise ValueError("Choose a completed run of this registered agent")
        if job.get("provider") != member["provider"] or job.get("model_profile", "") != member.get(
            "model_profile", ""
        ):
            raise ValueError(
                "That run used a different provider/profile; record evidence from the current configuration"
            )
        if not isinstance(note, str) or not 1 <= len(note.strip()) <= 2000:
            raise ValueError("Describe the checks you reviewed before approving this evidence")
        for cap in caps:
            member["evidence"] = [e for e in member["evidence"] if e["capability"] != cap]
            member["evidence"].append(
                {
                    "capability": cap,
                    "run": job["id"],
                    "note": note.strip(),
                    "approved": time.time(),
                    "kind": "user-reviewed run",
                }
            )
        self.save()
        return self.inventory()
