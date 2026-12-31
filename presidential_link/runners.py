"""Task-scoped, idempotent coding-tool jobs on a device agent."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import platform
import re
import secrets
import signal
import sys
import time
from contextlib import suppress
from pathlib import Path

import psutil

from .activity import RunActivity, log_text
from .artifacts import apply_patch as apply_git_patch
from .artifacts import patch_for
from .mailbox import Mailbox
from .paths import contained_path, read_json, write_private
from .providers import codex_model, extract_reply, invocation, room_reply
from .teams import GENERAL, capability_list
from .workspace import PROVIDERS, create_worktree, inspect_project, resolve_tool, tool_environment

ACTIVE = {"queued", "running"}
FINAL = {"completed", "failed", "cancelled", "interrupted"}


def checked_id(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{32}", value):
        raise ValueError("Invalid task identifier")
    return value


class Runners:
    def __init__(self, directory: Path, root: Path, authorized, registry=None):
        self.directory, self.root, self.authorized = directory, root, authorized
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.grant_path = directory / "grants.json"
        self.grants = read_json(self.grant_path)
        self.jobs = {}
        self.tasks = {}
        self.processes = {}
        self.registry = registry
        self.mailbox = Mailbox(directory / "inbox")
        self.approval_lock = asyncio.Lock()
        for file in directory.glob("job-*.json"):
            job = read_json(file)
            if job.get("status") in ACTIVE:
                self._recover_process(job)
                job.update(status="interrupted", error="Host restarted; previous turn was interrupted")
                write_private(file, job)
            self.jobs[job["id"]] = job

    @staticmethod
    def _recover_process(job):
        try:
            process = psutil.Process(job["pid"])
            if abs(process.create_time() - job["process_started"]) < 0.01:
                for child in process.children(recursive=True):
                    child.kill()
                process.kill()
        except (KeyError, psutil.Error):
            pass

    def _save(self, job):
        write_private(self.directory / f"job-{checked_id(job['id'])}.json", job)

    async def grant(self, owner: str, data: dict) -> dict:
        if "single_run" not in data:
            return await self._grant(owner, data)
        run_id = checked_id(data["single_run"])
        scope = data.get("scope")
        if data.get("mode") != "work" or not isinstance(scope, str) or not 1 <= len(scope) <= 12000:
            raise ValueError("An approved run needs a bounded edit scope")
        requested = {
            key: data.get(key) for key in ("room", "participant", "provider", "project", "agent_id", "scope")
        }
        if data.get("model"):
            requested["model"] = codex_model(data["model"])
        async with self.approval_lock:
            secret_path = self.directory / "approval-secret.json"
            saved = read_json(secret_path)
            if not saved:
                saved = {"key": secrets.token_hex(32)}
                write_private(secret_path, saved)
            token = hmac.new(bytes.fromhex(saved["key"]), f"{owner}:{run_id}".encode(), "sha256").hexdigest()
            if existing := self.grants.get(run_id):
                if existing["owner"] != owner or existing.get("approved") != requested:
                    raise PermissionError("This approval already belongs to a different edit")
                if not self.valid(existing):
                    raise PermissionError("This edit approval has expired or was revoked")
                return self.grant_response(existing, token)
            return await self._grant(owner, data, run_id, token, requested)

    async def _grant(self, owner, data, identity=None, token=None, approved=None):
        room = checked_id(data["room"])
        participant = data["participant"]
        if not isinstance(participant, str) or not re.fullmatch(r"p(?:[1-9]|1[0-9]|2[0-4])", participant):
            raise ValueError("Invalid participant ID")
        provider, mode = data["provider"], data.get("mode", "discuss")
        if provider not in PROVIDERS or mode not in {"discuss", "work"}:
            raise ValueError("Unsupported provider or task mode")
        model = codex_model(data.get("model", ""))
        if model and provider != "codex":
            raise ValueError("This model choice is only for Codex")
        executable = resolve_tool(provider)
        if not executable:
            raise ValueError(
                f"{provider} CLI is not available on this host's PATH. Run Tools diagnostics first."
            )
        agent_id = data.get("agent_id")
        member = self.registry.member(agent_id) if agent_id and self.registry else None
        if member and (not member["enabled"] or member["provider"] != provider):
            raise ValueError("Registered agent is disabled or does not match the selected provider")
        caps = list(member["capabilities"] if member else GENERAL)
        if platform.system() != "Windows":
            caps = [cap for cap in caps if cap != "windows"]
        if not member or not member.get("probe", {}).get("hardware", {}).get("gpu"):
            caps = [cap for cap in caps if cap != "gpu"]
        caps = [cap for cap in caps if cap != "edit"] + (["edit"] if mode == "work" else [])
        verified = [e["capability"] for e in member.get("evidence", [])] if member else []
        relative = data["project"]
        project = contained_path(self.root, relative)
        if not project.is_dir():
            raise ValueError("Project folder does not exist")
        branch = None
        if mode == "work":
            if project == self.root.resolve():
                raise ValueError("For isolated worktrees, share a parent folder above the repository")
            relative = f".presidential-worktrees/{room}/{participant}"
            branch = f"link/{room[:12]}/{participant}"
            await asyncio.to_thread(create_worktree, self.root, data["project"], relative, branch)
        token, identity = token or secrets.token_urlsafe(32), identity or secrets.token_hex(16)
        self.grants[identity] = {
            "id": identity,
            "owner": owner,
            "room": room,
            "participant": participant,
            "provider": provider,
            "mode": mode,
            "project": relative,
            "branch": branch,
            "executable": executable,
            "hash": hashlib.sha256(token.encode()).hexdigest(),
            "expires": time.time() + 12 * 3600,
            "agent_id": agent_id,
            "capabilities": sorted(set(caps)),
            "verified_capabilities": verified,
            "model_profile": member.get("model_profile", "") if member else "",
            "model": model,
        }
        if approved:
            self.grants[identity]["approved"] = approved
        write_private(self.grant_path, self.grants)
        return self.grant_response(self.grants[identity], token)

    @staticmethod
    def grant_response(grant, token):
        return {
            "grant": grant["id"],
            "token": token,
            "model": grant.get("model", ""),
            **{
                key: grant[key]
                for key in (
                    "project",
                    "branch",
                    "room",
                    "participant",
                    "expires",
                    "agent_id",
                    "capabilities",
                    "verified_capabilities",
                    "model_profile",
                )
            },
            **({"single_run": grant["id"]} if grant.get("approved") else {}),
        }

    def valid(self, grant: dict) -> bool:
        if self.registry and grant.get("agent_id"):
            try:
                member = self.registry.member(grant["agent_id"])
                if (
                    not member["enabled"]
                    or member["provider"] != grant["provider"]
                    or member.get("model_profile", "") != grant.get("model_profile", "")
                ):
                    return False
            except ValueError:
                return False
        return (
            grant["id"] in self.grants and grant["expires"] > time.time() and self.authorized(grant["owner"])
        )

    def authenticate(self, token: str) -> dict | None:
        digest = hashlib.sha256(token.encode()).hexdigest()
        for grant in self.grants.values():
            if self.valid(grant) and hmac.compare_digest(grant["hash"], digest):
                return grant
        return None

    def permission(self, owner: str, grant_id: str, scoped=None) -> dict:
        grant = self.grants.get(checked_id(grant_id))
        if (
            not grant
            or grant["owner"] != owner
            or not self.valid(grant)
            or scoped is not None
            and scoped["id"] != grant_id
        ):
            raise PermissionError("Task grant is expired, revoked, or belongs to another controller")
        return grant

    async def start(self, owner: str, data: dict, scoped=None) -> dict:
        grant = self.permission(owner, data["grant"], scoped)
        identity = checked_id(data["id"])
        prompt = data["prompt"]
        if approval := grant.get("approved"):
            if identity != grant["id"]:
                raise PermissionError("This approval permits exactly one run")
            prompt = (
                "Make only the change in the user-approved scope below, inside this isolated worktree. "
                "If the scope must expand, stop and propose the broader scope for approval. "
                "Do not merge, push, publish, share secrets, or change credentials. "
                "Report changed files, exact tests and results, and remaining blockers. "
                'For a major scope change include "attention":{"kind":"major","text":"new scope",'
                '"why":"reason","impact":"risk","rollback":"recovery"}. '
                'Reply as JSON {"message":"result","to":"all","done":true,"requests":[]}.\n'
                f"User-approved scope:\n{approval['scope']}"
            )
        if not isinstance(prompt, str) or not 1 <= len(prompt) <= 160000:
            raise ValueError("Task prompt is empty or too long")
        digest = hashlib.sha256(prompt.encode()).hexdigest()
        model = grant.get("model", "")
        if data.get("model", "") != model:
            raise PermissionError("Run model must match its authorization")
        if existing := self.jobs.get(identity):
            if (existing["grant"] != grant["id"] or existing["prompt_hash"] != digest
                    or existing.get("model", "") != model):
                raise PermissionError("Run ID already belongs to a different request")
            return self.public(existing)
        if any(j["grant"] == grant["id"] and j["status"] in ACTIVE for j in self.jobs.values()):
            raise ValueError("This participant already has an active turn")
        if sum(j["status"] in ACTIVE for j in self.jobs.values()) >= 4:
            raise ValueError("This host already has four active coding turns")
        timeout = data.get("timeout", 300)
        if not isinstance(timeout, int) or not 5 <= timeout <= 1800:
            raise ValueError("Turn timeout must be between 5 and 1800 seconds")
        requires = capability_list(data.get("requires", []))
        if not set(requires).issubset(grant.get("capabilities", GENERAL)):
            raise PermissionError("This runner grant lacks the assignment's required capabilities")
        if data.get("evidence_required") and not set(requires).issubset(
            grant.get("verified_capabilities", [])
        ):
            raise PermissionError("This assignment requires capability evidence not present on the grant")
        if data.get("delivery"):
            self.mailbox.begin(grant, data["delivery"], identity)
        job = {
            "id": identity,
            "grant": grant["id"],
            "room": grant["room"],
            "participant": grant["participant"],
            "provider": grant["provider"],
            "project": grant["project"],
            "branch": grant["branch"],
            "owner": owner,
            "status": "queued",
            "created": time.time(),
            "prompt_hash": digest,
            "timeout": timeout,
            "agent_id": grant.get("agent_id"),
            "model_profile": grant.get("model_profile", ""),
            "model": model,
            "delivery": data.get("delivery"),
        }
        self.jobs[identity] = job
        self._save(job)
        self.tasks[identity] = asyncio.create_task(self._run(job, grant, prompt))
        return self.public(job)

    @staticmethod
    def public(job):
        return {
            key: value
            for key, value in job.items()
            if key not in {"owner", "prompt_hash", "pid", "process_started"}
        }

    def get(self, owner: str, identity: str, scoped=None):
        job = self.jobs.get(checked_id(identity))
        if not job or job["owner"] != owner:
            raise PermissionError("Run belongs to another controller or is unavailable")
        self.permission(owner, job["grant"], scoped)
        return self.public(job)

    async def _terminate(self, process):
        if process.returncode is not None:
            return
        if sys.platform == "win32":
            killer = await asyncio.create_subprocess_exec(
                "taskkill",
                "/PID",
                str(process.pid),
                "/T",
                "/F",
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await killer.wait()
        else:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGTERM)
        try:
            await asyncio.wait_for(process.wait(), 3)
        except asyncio.TimeoutError:
            with suppress(ProcessLookupError):
                if sys.platform == "win32":
                    process.kill()
                else:
                    os.killpg(process.pid, signal.SIGKILL)
            await process.wait()

    async def _run(self, job, grant, prompt):
        process = None
        io_task = None
        try:
            if not self.valid(grant):
                raise PermissionError("Task authorization was revoked")
            model = job.get("model")
            command, stdin = invocation(
                grant["provider"], grant["executable"], grant["mode"], prompt, *([model] if model else [])
            )
            cwd = contained_path(self.root, grant["project"])
            options = (
                {"creationflags": 0x00000200} if sys.platform == "win32" else {"start_new_session": True}
            )
            process = await asyncio.create_subprocess_exec(
                *command,
                cwd=cwd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=tool_environment(),
                **options,
            )
            self.processes[job["id"]] = process
            job.update(status="running", pid=process.pid)
            with suppress(psutil.NoSuchProcess):
                job["process_started"] = psutil.Process(process.pid).create_time()
            self._save(job)
            activity = RunActivity(job)

            async def collect(stream, limit, track=False):
                data = bytearray()
                checkpoint = time.monotonic()
                dirty = False
                while chunk := await stream.read(65536):
                    data.extend(chunk)
                    if len(data) > limit:
                        raise ValueError("Provider output exceeded the bounded run log limit")
                    if track:
                        dirty = activity.feed(chunk) or dirty
                        if dirty and time.monotonic() - checkpoint >= 1:
                            self._save(job)
                            checkpoint = time.monotonic()
                            dirty = False
                return data.decode("utf-8", errors="replace")

            async def communicate():
                out = asyncio.create_task(collect(process.stdout, 4 * 1024 * 1024, track=True))
                err = asyncio.create_task(collect(process.stderr, 512 * 1024))
                try:
                    with suppress(BrokenPipeError, ConnectionResetError):
                        process.stdin.write(stdin)
                        await process.stdin.drain()
                        process.stdin.close()
                    stdout, stderr, _ = await asyncio.gather(out, err, process.wait())
                    return stdout, stderr
                finally:
                    for task in (out, err):
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(out, err, return_exceptions=True)

            io_task = asyncio.create_task(communicate())
            deadline = time.monotonic() + job["timeout"]
            while not io_task.done():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(
                        "Turn timed out. Open the tool interactively to resolve prompts or retry with a longer timeout."
                    )
                if not self.valid(grant):
                    raise PermissionError("Task authorization expired or was revoked")
                await asyncio.wait({io_task}, timeout=min(1, remaining))
            stdout, stderr = await io_task
            activity.finish()
            job["diagnostics"] = log_text(stderr, 8000)
            if process.returncode:
                detail = job["diagnostics"] or job.get("provider_error") or "No error details were reported."
                raise ValueError(f"{grant['provider']} exited with code {process.returncode}: {detail}")
            if not self.valid(grant):
                raise PermissionError("Task authorization was revoked before completion")
            text, metadata = extract_reply(grant["provider"], stdout)
            job.update(status="completed", reply=room_reply(text), metadata=metadata)
            if grant["mode"] == "work":
                job["workspace"] = await asyncio.to_thread(inspect_project, cwd)
        except asyncio.CancelledError:
            job.update(status="cancelled", error="Turn cancelled")
        except Exception as exc:
            job.update(status="failed", error=str(exc)[:10000])
        finally:
            if process:
                await self._terminate(process)
            if io_task and not io_task.done():
                io_task.cancel()
                await asyncio.gather(io_task, return_exceptions=True)
            self.processes.pop(job["id"], None)
            job["finished"] = time.time()
            if job.get("delivery"):
                self.mailbox.finish(grant, job["delivery"], job["status"])
            self._save(job)
            self.tasks.pop(job["id"], None)

    async def cancel(self, owner, identity, scoped=None):
        self.get(owner, identity, scoped)
        task = self.tasks.get(identity)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            # A task cancelled before its coroutine starts still needs a checkpoint.
            if self.jobs[identity]["status"] in ACTIVE:
                self.jobs[identity].update(status="cancelled", error="Turn cancelled", finished=time.time())
                self._save(self.jobs[identity])
        return self.public(self.jobs[identity])

    async def revoke(self, owner, identity):
        grant = self.grants.get(checked_id(identity))
        if not grant or grant["owner"] != owner:
            raise PermissionError("Grant belongs to another controller")
        for job in list(self.jobs.values()):
            if job["grant"] == identity and job["id"] in self.tasks:
                await self.cancel(owner, job["id"])
        self.grants.pop(identity, None)
        write_private(self.grant_path, self.grants)

    async def close(self):
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def revoke_owner(self, owner):
        tasks = [
            self.tasks[j["id"]] for j in self.jobs.values() if j["owner"] == owner and j["id"] in self.tasks
        ]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.grants = {identity: grant for identity, grant in self.grants.items() if grant["owner"] != owner}
        write_private(self.grant_path, self.grants)

    async def artifact(self, owner, identity, scoped=None):
        job = self.get(owner, identity, scoped)
        grant = self.permission(owner, job["grant"], scoped)
        if job["status"] != "completed" or grant["mode"] != "work":
            raise ValueError("Choose a completed editing agent run")
        if any(j["grant"] == grant["id"] and j["status"] in ACTIVE for j in self.jobs.values()):
            raise ValueError("Wait for this participant's active turn to finish")
        return await asyncio.to_thread(patch_for, contained_path(self.root, grant["project"]))

    async def apply_artifact(self, owner, data, scoped=None):
        grant = self.permission(owner, data["grant"], scoped)
        if scoped and grant.get("approved"):
            raise PermissionError("A one-time edit grant cannot apply exchanged patches")
        if grant["mode"] != "work":
            raise PermissionError("Patch application requires this task's isolated worktree grant")
        if any(j["grant"] == grant["id"] and j["status"] in ACTIVE for j in self.jobs.values()):
            raise ValueError("Pause and finish this agent's active turn before applying changes")
        path = self.directory / f"patches-{grant['id']}.json"
        applied = read_json(path)
        artifact = data["artifact"]
        if artifact["sha256"] in applied:
            return {"applied": True, "already_applied": True, "sha256": artifact["sha256"]}
        result = await asyncio.to_thread(
            apply_git_patch, contained_path(self.root, grant["project"]), artifact
        )
        applied[artifact["sha256"]] = time.time()
        write_private(path, applied)
        return result
