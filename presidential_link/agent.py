from __future__ import annotations

import argparse
import asyncio
import json
import logging
import platform
import secrets
import socket
import time
from contextlib import ExitStack
from pathlib import Path

from aiohttp import WSMsgType, web
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription

from . import __version__
from .chats import Chats
from .collaboration import Rooms
from .diagnostics import network_report, preview_ports
from .paths import contained_path, read_json, sha256_file, state_dir, write_private
from .providers import codex_models
from .runners import Runners
from .security import Trust, pretty_fingerprint, tls_identity
from .system import capabilities, snapshot
from .teams import TeamRegistry
from .terminal import Terminal
from .transfers import Uploads
from .workspace import SkillSync, create_worktree, doctor, handoff, inspect_project, skill_requirements

log = logging.getLogger(__name__)


@web.middleware
async def boundary(request, handler):
    if request.headers.get("Origin"):
        raise web.HTTPForbidden(text="Native clients only")
    service: Agent = request.app["agent"]
    if request.path != "/pair":
        scheme, _, token = request.headers.get("Authorization", "").partition(" ")
        owner = service.trust.authenticate(token) if scheme == "Bearer" else None
        if not owner and (
            request.path.startswith("/runner/jobs")
            or request.path.startswith("/runner/messages")
            or request.path == "/runner/artifacts"
        ):
            grant = service.runners.authenticate(token) if scheme == "Bearer" else None
            if grant:
                owner = grant["owner"]
                request["runner_grant"] = grant
        if not owner:
            return web.json_response({"error": "Pair this controller or renew its authorization"}, status=401)
        request["owner"] = owner
    try:
        if request.path.startswith("/rooms/") and request.method == "POST" and "id" in request.match_info:
            room = service.rooms.get(request["owner"], request.match_info["id"])
            if room.get("chat_request"):
                raise PermissionError("Manage this request from its team chat")
        return await handler(request)
    except web.HTTPException:
        raise
    except PermissionError as exc:
        return web.json_response({"error": str(exc)}, status=403)
    except FileNotFoundError:
        return web.json_response({"error": "File or directory was not found"}, status=404)
    except FileExistsError as exc:
        return web.json_response({"error": str(exc)}, status=409)
    except (ValueError, KeyError, TypeError, NotADirectoryError, IsADirectoryError) as exc:
        return web.json_response({"error": str(exc)}, status=400)
    except OSError as exc:
        return web.json_response({"error": str(exc)}, status=400)


class Agent:
    def __init__(self, directory: Path, root: Path, name: str | None = None):
        self.directory, self.root = directory, root.resolve()
        self.name = name or platform.node()
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.trust = Trust(directory)

        def authorized(owner):
            return owner in read_json(self.trust.path)

        settings = read_json(directory / "identity.json")
        if not settings:
            settings = {"id": secrets.token_hex(16)}
            write_private(directory / "identity.json", settings)
        self.id = settings["id"]
        self.team = TeamRegistry(directory, self.id, self.name)
        self.runners = Runners(directory / "runners", self.root, authorized, self.team)
        self.rooms = Rooms(directory / "rooms", authorized)
        self.chats = Chats(directory / "chats", self.rooms)
        self.ssl_context, self.fingerprint = tls_identity(directory, self.name)
        self.uploads = Uploads(directory / "uploads", self.root)
        self.skills = SkillSync(self.root)
        self.terminals: dict[str, Terminal] = {}
        self.sessions: dict[str, dict] = {}
        self.desktop_owner: str | None = None
        self.pcs: dict[str, dict] = {}
        self.app = web.Application(middlewares=[boundary], client_max_size=2 * 1024 * 1024)
        self.app["agent"] = self
        self.app.add_routes(
            [
                web.post("/pair", self.pair),
                web.get("/info", self.info),
                web.get("/metrics", self.metrics),
                web.get("/files", self.files),
                web.post("/folders", self.folder),
                web.get("/file/info", self.file_info),
                web.get("/file", self.download),
                web.post("/uploads", self.upload_begin),
                web.put("/uploads/{id}", self.upload_chunk),
                web.post("/uploads/{id}/commit", self.upload_commit),
                web.get("/events", self.events),
                web.post("/desktop", self.desktop),
                web.delete("/desktop/{session}", self.desktop_stop),
                web.get("/tunnel", self.tunnel),
                web.get("/controllers", self.controllers),
                web.delete("/controllers/{id}", self.revoke),
                web.get("/clipboard", self.clipboard_get),
                web.post("/clipboard", self.clipboard_set),
                web.post("/workspace/inspect", self.workspace_inspect),
                web.post("/workspace/worktree", self.workspace_worktree),
                web.post("/workspace/handoff", self.workspace_handoff),
                web.get("/tools/doctor", self.tools_doctor),
                web.get("/tools/codex/models", self.tools_codex_models),
                web.get("/network/doctor", self.network_doctor),
                web.get("/workspace/previews", self.workspace_previews),
                web.post("/skills/check", self.skills_check),
                web.post("/skills/export", self.skills_export),
                web.post("/skills/preview", self.skills_preview),
                web.post("/skills/apply", self.skills_apply),
                web.post("/runner/grants", self.runner_grant),
                web.delete("/runner/grants/{id}", self.runner_revoke),
                web.post("/runner/jobs", self.runner_start),
                web.get("/runner/jobs/{id}", self.runner_get),
                web.delete("/runner/jobs/{id}", self.runner_cancel),
                web.get("/rooms", self.room_list),
                web.post("/rooms", self.room_create),
                web.get("/rooms/{id}", self.room_get),
                web.post("/rooms/{id}/start", self.room_start),
                web.post("/rooms/{id}/pause", self.room_pause),
                web.post("/rooms/{id}/stop", self.room_stop),
                web.post("/rooms/{id}/messages", self.room_message),
                web.post("/rooms/{id}/control", self.room_control),
                web.post("/rooms/{id}/representative", self.room_representative),
                web.post("/runner/messages", self.runner_message),
                web.get("/runner/messages/{id}", self.runner_receipt),
                web.get("/runner/jobs/{id}/artifact", self.runner_artifact),
                web.post("/runner/artifacts", self.runner_apply_artifact),
                web.post("/rooms/{id}/patch/preview", self.room_patch_preview),
                web.post("/rooms/{id}/patch/apply", self.room_patch_apply),
                web.post("/rooms/{id}/move", self.room_move),
                web.post("/room-import", self.room_import),
                web.get("/chats", self.chat_list),
                web.post("/chats", self.chat_create),
                web.get("/chats/{id}", self.chat_get),
                web.post("/chats/{id}/{action}", self.chat_action),
                web.get("/team", self.team_get),
                web.post("/team", self.team_profile),
                web.post("/team/agents", self.team_member),
                web.post("/team/agents/{id}/check", self.team_check),
                web.post("/team/agents/{id}/evidence", self.team_evidence),
                web.get("/team/agents/{id}/jobs", self.team_jobs),
            ]
        )
        self.app.on_cleanup.append(self.cleanup)
        self.app.on_shutdown.append(self.shutdown)

    async def pair(self, request):
        data = await request.json()
        paired = self.trust.pair(
            str(data.get("code", "")), str(data.get("name", "Controller")), request.remote or "unknown"
        )
        return web.json_response({**paired, "id": self.id, "name": self.name})

    async def info(self, request):
        return web.json_response(
            {
                "id": self.id,
                "name": self.name,
                "version": __version__,
                "root": str(self.root),
                "capabilities": capabilities(),
                "protocol": 3,
                "collaboration": True,
                "device_teams": True,
                "usage_controls": True,
                "team_chat": 1,
                "work_log": 1,
                "chat_context": 1,
                "codex_model_selection": 1,
                "single_run_edit": True,
            }
        )

    async def metrics(self, request):
        return web.json_response(await asyncio.to_thread(snapshot, self.root))

    async def files(self, request):
        relative = request.query.get("path", ".")
        path = contained_path(self.root, relative)

        def listing():
            result = []
            for child in path.iterdir():
                try:
                    resolved = contained_path(self.root, str(child.relative_to(self.root)))
                    stat = resolved.stat()
                    result.append(
                        {
                            "name": child.name,
                            "directory": resolved.is_dir(),
                            "size": stat.st_size,
                            "modified": stat.st_mtime,
                            "path": child.relative_to(self.root).as_posix(),
                        }
                    )
                except (PermissionError, FileNotFoundError, ValueError, OSError):
                    continue
            result.sort(key=lambda item: (not item["directory"], item["name"].casefold()))
            return result

        return web.json_response(
            {"path": path.relative_to(self.root).as_posix(), "entries": await asyncio.to_thread(listing)}
        )

    async def folder(self, request):
        data = await request.json()
        path = contained_path(self.root, data["path"])
        await asyncio.to_thread(path.mkdir, parents=False, exist_ok=False)
        return web.json_response({"path": path.relative_to(self.root).as_posix()})

    async def file_info(self, request):
        path = contained_path(self.root, request.query["path"])
        if not path.is_file():
            raise ValueError("Select a regular file")
        before = path.stat()
        digest = await asyncio.to_thread(sha256_file, path)
        after = path.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise ValueError("File changed while calculating integrity. Try again.")
        return web.json_response({"size": after.st_size, "sha256": digest})

    async def download(self, request):
        path = contained_path(self.root, request.query["path"])
        if not path.is_file():
            raise ValueError("Select a regular file")
        return web.FileResponse(path)

    async def upload_begin(self, request):
        data = await request.json()
        result = await asyncio.to_thread(
            self.uploads.begin,
            request["owner"],
            data["path"],
            data["size"],
            data["sha256"],
            data.get("overwrite", False),
        )
        return web.json_response(result)

    async def upload_chunk(self, request):
        identity = request.match_info["id"]
        async with self.uploads.locks.setdefault(identity, asyncio.Lock()):
            data = await request.read()
            offset = await asyncio.to_thread(
                self.uploads.append,
                identity,
                request["owner"],
                int(request.headers.get("Upload-Offset", "-1")),
                data,
            )
        return web.json_response({"offset": offset})

    async def upload_commit(self, request):
        identity = request.match_info["id"]
        async with self.uploads.locks.setdefault(identity, asyncio.Lock()):
            result = await asyncio.to_thread(self.uploads.commit, identity, request["owner"])
        return web.json_response(result)

    def terminal_notify(self, terminal_id: str, text: str):
        for session in list(self.sessions.values()):
            if terminal_id in session["attached"]:
                queue = session["queue"]
                if queue.full():
                    asyncio.create_task(
                        session["ws"].close(code=1013, message=b"Controller too slow; reconnect to recover")
                    )
                else:
                    queue.put_nowait({"event": "terminal", "id": terminal_id, "text": text})

    async def command(self, session: dict, data: dict):
        operation = data.get("op")
        if operation == "ping":
            return {"time": data.get("time")}
        if operation == "terminal.list":
            return [
                {"id": term.id, "cwd": term.cwd, "closed": term.closed, "provider": term.provider}
                for term in self.terminals.values()
                if term.owner == session["owner"]
            ]
        if operation == "terminal.open":
            if len([t for t in self.terminals.values() if t.owner == session["owner"]]) >= 8:
                raise ValueError("Close an existing terminal before opening another (maximum 8)")
            cwd = contained_path(self.root, str(data.get("cwd", ".")))
            if not cwd.is_dir():
                raise ValueError("Project folder does not exist")
            terminal = Terminal(
                session["owner"],
                cwd,
                asyncio.get_running_loop(),
                self.terminal_notify,
                bool(data.get("codex")),
                data.get("provider"),
            )
            self.terminals[terminal.id] = terminal
            session["attached"].add(terminal.id)
            return {"id": terminal.id, "cwd": terminal.cwd, "buffer": terminal.buffer}
        identity = str(data.get("terminal", ""))
        terminal = self.terminals.get(identity)
        if not terminal or terminal.owner != session["owner"]:
            raise PermissionError("Terminal belongs to another controller or has ended")
        if operation == "terminal.attach":
            session["attached"].add(identity)
            return {"id": identity, "cwd": terminal.cwd, "buffer": terminal.buffer}
        if operation == "terminal.input":
            terminal.write(str(data.get("text", ""))[:65536])
        elif operation == "terminal.resize":
            terminal.resize(int(data["cols"]), int(data["rows"]))
        elif operation == "terminal.close":
            terminal.close()
            self.terminals.pop(identity)
        else:
            raise ValueError("Unknown command")
        return {}

    async def events(self, request):
        ws = web.WebSocketResponse(heartbeat=15, max_msg_size=128 * 1024)
        await ws.prepare(request)
        identity = secrets.token_hex(16)
        session = {
            "owner": request["owner"],
            "ws": ws,
            "attached": set(),
            "queue": asyncio.Queue(maxsize=256),
        }
        self.sessions[identity] = session
        await ws.send_json({"event": "connected", "session": identity})

        async def writer():
            while True:
                await ws.send_json(await session["queue"].get())

        async def monitor():
            while True:
                if not self.trust.authenticate(request.headers["Authorization"][7:]):
                    await ws.close(code=1008, message=b"Controller authorization revoked")
                    return
                metrics = await asyncio.to_thread(snapshot, self.root)
                await session["queue"].put({"event": "metrics", "data": metrics})
                await asyncio.sleep(3)

        tasks = [asyncio.create_task(writer()), asyncio.create_task(monitor())]
        try:
            async for message in ws:
                if message.type != WSMsgType.TEXT:
                    continue
                req_id = None
                try:
                    data = json.loads(message.data)
                    req_id = data.get("request")
                    if not self.trust.authenticate(request.headers["Authorization"][7:]):
                        raise PermissionError("Authorization revoked")
                    result = await self.command(session, data)
                    await session["queue"].put({"reply": req_id, "data": result})
                except (ValueError, PermissionError, OSError, KeyError, TypeError) as exc:
                    await session["queue"].put({"reply": req_id, "error": str(exc)})
        finally:
            self.sessions.pop(identity, None)
            await self.stop_desktop(identity)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        return ws

    async def desktop(self, request):
        from .screen import InputController, ScreenTrack

        data = await request.json()
        identity = str(data["session"])
        session = self.sessions.get(identity)
        if not session or session["owner"] != request["owner"]:
            raise PermissionError("Open a session before requesting the desktop")
        if not capabilities()["screen"]:
            raise PermissionError(
                "Enable Screen Recording for the agent's Python/terminal in macOS System Settings, then restart the agent"
            )
        if self.desktop_owner and self.desktop_owner != identity:
            raise PermissionError("Another controller is viewing this desktop. Disconnect it first.")
        await self.stop_desktop(identity)
        self.desktop_owner = identity
        pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        track = ScreenTrack(
            int(data.get("monitor", 1)), int(data.get("width", 1920)), int(data.get("fps", 30))
        )
        control = InputController(track)
        self.pcs[identity] = {"pc": pc, "track": track, "control": control}

        @pc.on("datachannel")
        def channel_open(channel):
            @channel.on("message")
            def on_message(raw):
                try:
                    if isinstance(raw, str) and len(raw) < 65536:
                        control.apply(raw)
                        if channel.readyState == "open":
                            channel.send(json.dumps({"type": "ack", "time": time.time()}))
                except Exception as exc:
                    if channel.readyState == "open":
                        channel.send(json.dumps({"error": str(exc)}))

            @channel.on("close")
            def on_close():
                control.release_all()

        @pc.on("connectionstatechange")
        async def changed():
            if pc.connectionState in {"failed", "closed"} and self.pcs.get(identity, {}).get("pc") is pc:
                await self.stop_desktop(identity)

        try:
            await track.prepare()
            pc.addTrack(track)
            await pc.setRemoteDescription(RTCSessionDescription(sdp=data["sdp"], type=data["type"]))
            await pc.setLocalDescription(await pc.createAnswer())
            import mss

            def displays():
                with mss.mss() as capture:
                    return [
                        {"id": i, "width": m["width"], "height": m["height"]}
                        for i, m in enumerate(capture.monitors)
                        if i
                    ]

            return web.json_response(
                {
                    "sdp": pc.localDescription.sdp,
                    "type": pc.localDescription.type,
                    "displays": await asyncio.to_thread(displays),
                    "positioned_buttons": True,
                }
            )
        except BaseException:
            await self.stop_desktop(identity)
            raise

    async def stop_desktop(self, identity: str):
        entry = self.pcs.pop(identity, None)
        if entry:
            entry["control"].release_all()
            entry["track"].stop()
            await entry["pc"].close()
        if self.desktop_owner == identity:
            self.desktop_owner = None

    async def desktop_stop(self, request):
        identity = request.match_info["session"]
        session = self.sessions.get(identity)
        if not session or session["owner"] != request["owner"]:
            raise PermissionError("Session belongs to another controller")
        await self.stop_desktop(identity)
        return web.json_response({"stopped": True})

    async def tunnel(self, request):
        port = int(request.query["port"])
        if not 1024 <= port <= 65535:
            raise ValueError("Preview port must be between 1024 and 65535")
        reader, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), timeout=5)
        ws = web.WebSocketResponse(heartbeat=15, max_msg_size=1024 * 1024)
        await ws.prepare(request)

        async def receive():
            while chunk := await reader.read(65536):
                await ws.send_bytes(chunk)
            await ws.close()

        task = asyncio.create_task(receive())
        try:
            async for message in ws:
                if not self.trust.authenticate(request.headers["Authorization"][7:]):
                    break
                if message.type == WSMsgType.BINARY:
                    writer.write(message.data)
                    await writer.drain()
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            writer.close()
            await writer.wait_closed()
        return ws

    async def controllers(self, request):
        return web.json_response(
            [
                {
                    "id": identity,
                    "name": value["name"],
                    "created": value["created"],
                    "current": identity == request["owner"],
                }
                for identity, value in self.trust.records.items()
            ]
        )

    async def clipboard_get(self, request):
        import pyperclip

        return web.json_response({"text": (await asyncio.to_thread(pyperclip.paste))[:1000000]})

    async def clipboard_set(self, request):
        import pyperclip

        data = await request.json()
        text = data.get("text")
        if not isinstance(text, str) or len(text) > 1000000:
            raise ValueError("Clipboard must contain less than 1 MB of text")
        await asyncio.to_thread(pyperclip.copy, text)
        return web.json_response({"copied": True})

    async def workspace_inspect(self, request):
        data = await request.json()
        return web.json_response(
            await asyncio.to_thread(inspect_project, contained_path(self.root, data["project"]))
        )

    async def workspace_worktree(self, request):
        data = await request.json()
        return web.json_response(
            await asyncio.to_thread(
                create_worktree, self.root, data["project"], data["destination"], data["branch"]
            )
        )

    async def workspace_handoff(self, request):
        data = await request.json()
        return web.json_response(
            await asyncio.to_thread(
                handoff,
                contained_path(self.root, data["project"]),
                str(data["title"]),
                str(data["provider"]),
                str(data["notes"]),
            )
        )

    async def tools_doctor(self, request):
        return web.json_response(await asyncio.to_thread(doctor))

    async def tools_codex_models(self, request):
        return web.json_response(await codex_models())

    async def network_doctor(self, request):
        return web.json_response(await asyncio.to_thread(network_report))

    async def workspace_previews(self, request):
        return web.json_response(await asyncio.to_thread(preview_ports))

    async def skills_check(self, request):
        data = await request.json()
        return web.json_response(
            await asyncio.to_thread(skill_requirements, contained_path(self.root, data["project"]))
        )

    async def skills_export(self, request):
        data = await request.json()
        return web.json_response(await asyncio.to_thread(self.skills.export, data["project"]))

    async def skills_preview(self, request):
        data = await request.json()
        return web.json_response(
            await asyncio.to_thread(
                self.skills.preview,
                request["owner"],
                data["project"],
                data["bundle"],
                bool(data.get("claude")),
            )
        )

    async def skills_apply(self, request):
        data = await request.json()
        return web.json_response(await asyncio.to_thread(self.skills.apply, request["owner"], data["plan"]))

    async def revoke(self, request):
        identity = request.match_info["id"]
        self.trust.revoke(identity)
        for room in list(self.rooms.rooms.values()):
            if room["owner"] == identity and room["status"] not in {"finished", "cancelled"}:
                await self.rooms.stop(identity, room["id"])
        await self.runners.revoke_owner(identity)
        for session in list(self.sessions.values()):
            if session["owner"] == identity:
                await session["ws"].close(code=1008, message=b"Authorization revoked")
        for terminal in list(self.terminals.values()):
            if terminal.owner == identity:
                terminal.close()
                self.terminals.pop(terminal.id, None)
        return web.json_response({"revoked": identity})

    async def shutdown(self, app):
        await self.rooms.close()
        await self.runners.close()
        for session in list(self.sessions.values()):
            await session["ws"].close()

    async def runner_grant(self, request):
        return web.json_response(await self.runners.grant(request["owner"], await request.json()))

    async def runner_revoke(self, request):
        await self.runners.revoke(request["owner"], request.match_info["id"])
        return web.json_response({"revoked": request.match_info["id"]})

    async def runner_start(self, request):
        return web.json_response(
            await self.runners.start(request["owner"], await request.json(), request.get("runner_grant"))
        )

    async def runner_get(self, request):
        identity = request.match_info["id"]
        self.runners.get(request["owner"], identity, request.get("runner_grant"))
        if request.query.get("wait") == "1" and (task := self.runners.tasks.get(identity)):
            await asyncio.wait({task}, timeout=1)
        return web.json_response(self.runners.get(request["owner"], identity, request.get("runner_grant")))

    async def runner_cancel(self, request):
        return web.json_response(
            await self.runners.cancel(request["owner"], request.match_info["id"], request.get("runner_grant"))
        )

    async def room_list(self, request):
        return web.json_response(
            [
                item
                for item in self.rooms.list(request["owner"])
                if not self.rooms.rooms[item["id"]].get("chat_request")
            ]
        )

    async def room_create(self, request):
        data = await request.json()
        if "chat_seed" in data:
            raise ValueError("Create team chat requests from the chat API")
        return web.json_response(self.rooms.create(request["owner"], data))

    async def room_get(self, request):
        return web.json_response(
            self.rooms.public(self.rooms.get(request["owner"], request.match_info["id"]))
        )

    async def chat_list(self, request):
        return web.json_response(self.chats.list(request["owner"]))

    async def chat_create(self, request):
        return web.json_response(self.chats.create(request["owner"], await request.json()))

    async def chat_get(self, request):
        chat = self.chats.get(request["owner"], request.match_info["id"])
        return web.json_response(self.chats.view(chat))

    async def chat_action(self, request):
        data = await request.json()
        chat = self.chats.get(request["owner"], request.match_info["id"])
        match request.match_info["action"]:
            case "settings":
                self.chats.config(chat, data)
            case "send":
                self.chats.send(chat, data)
            case "launch":
                await self.chats.launch(chat, data)
            case "decision":
                self.chats.decide(chat, data)
            case "continue":
                await self.chats.continue_request(chat, data)
            case "retry":
                self.chats.retry(chat, data)
            case "artifact":
                return web.json_response(await self.chats.artifact(chat, data))
            case "work":
                return web.json_response(self.chats.work(chat, data["id"]))
            case _:
                raise web.HTTPNotFound()
        return web.json_response(self.chats.view(chat))

    async def room_start(self, request):
        data = await request.json()
        return web.json_response(
            await self.rooms.start(request["owner"], request.match_info["id"], data.get("extra_turns", 0))
        )

    async def room_pause(self, request):
        return web.json_response(self.rooms.pause(request["owner"], request.match_info["id"]))

    async def room_stop(self, request):
        return web.json_response(await self.rooms.stop(request["owner"], request.match_info["id"]))

    async def room_message(self, request):
        data = await request.json()
        return web.json_response(
            self.rooms.message(
                request["owner"],
                request.match_info["id"],
                data["text"],
                data.get("to", "all"),
                data.get("requires"),
                data.get("evidence_required", False),
                data.get("broadcast", False),
                data.get("depends_on"),
            )
        )

    async def room_control(self, request):
        data = await request.json()
        return web.json_response(
            await self.rooms.control(
                request["owner"], request.match_info["id"], data["target"], data["operation"]
            )
        )

    async def room_representative(self, request):
        data = await request.json()
        return web.json_response(
            self.rooms.representative(
                request["owner"], request.match_info["id"], data["group"], data["member"]
            )
        )

    async def runner_message(self, request):
        data = await request.json()
        grant = self.runners.permission(request["owner"], data["grant"], request.get("runner_grant"))
        return web.json_response(self.runners.mailbox.receive(grant, data["envelope"]))

    async def runner_artifact(self, request):
        return web.json_response(
            await self.runners.artifact(
                request["owner"], request.match_info["id"], request.get("runner_grant")
            )
        )

    async def runner_apply_artifact(self, request):
        return web.json_response(
            await self.runners.apply_artifact(
                request["owner"], await request.json(), request.get("runner_grant")
            )
        )

    async def room_patch_preview(self, request):
        data = await request.json()
        return web.json_response(
            await self.rooms.patch_preview(
                request["owner"], request.match_info["id"], data["run"], data["target"]
            )
        )

    async def room_patch_apply(self, request):
        data = await request.json()
        return web.json_response(
            await self.rooms.patch_apply(request["owner"], request.match_info["id"], data["plan"])
        )

    async def room_move(self, request):
        data = await request.json()
        if data["destination"] == self.id:
            raise ValueError("Choose a different coordinator device")
        return web.json_response(
            self.rooms.prepare_move(request["owner"], request.match_info["id"], data["destination"])
        )

    async def room_import(self, request):
        return web.json_response(self.rooms.import_move(request["owner"], await request.json(), self.id))

    async def runner_receipt(self, request):
        scoped = request.get("runner_grant")
        identity = scoped["id"] if scoped else request.query["grant"]
        grant = self.runners.permission(request["owner"], identity, scoped)
        return web.json_response(
            self.runners.mailbox.receipt(self.runners.mailbox.get(grant, request.match_info["id"]))
        )

    async def team_get(self, request):
        return web.json_response(self.team.inventory())

    async def team_profile(self, request):
        return web.json_response(self.team.profile(await request.json()))

    async def team_member(self, request):
        return web.json_response(self.team.upsert(await request.json()))

    async def team_check(self, request):
        return web.json_response(await asyncio.to_thread(self.team.check, request.match_info["id"]))

    async def team_jobs(self, request):
        self.team.member(request.match_info["id"])
        return web.json_response(
            [
                self.runners.public(job)
                for job in self.runners.jobs.values()
                if job.get("agent_id") == request.match_info["id"] and job["owner"] == request["owner"]
            ]
        )

    async def team_evidence(self, request):
        data = await request.json()
        job = self.runners.get(request["owner"], data["run"])
        return web.json_response(
            self.team.record_evidence(request.match_info["id"], data["capabilities"], job, data["note"])
        )

    async def cleanup(self, app):
        for identity in list(self.pcs):
            await self.stop_desktop(identity)
        for terminal in self.terminals.values():
            terminal.close()
        self.terminals.clear()


def main():
    parser = argparse.ArgumentParser(description="Presidential Link personal device agent")
    parser.add_argument(
        "--listen", default="127.0.0.1", help="Bind address; use your Tailscale IP for remote access"
    )
    parser.add_argument(
        "--also-listen",
        action="append",
        default=[],
        help="Additional private interface IP; repeat for Tailscale and ZeroTier",
    )
    parser.add_argument("--port", type=int, default=9417)
    parser.add_argument("--root", type=Path, default=Path.home(), help="Shared file and project root")
    parser.add_argument("--name", default=platform.node())
    parser.add_argument("--state", type=Path, default=state_dir() / "agent")
    parser.add_argument("--pair", action="store_true", help="Open a one-use pairing window for 10 minutes")
    parser.add_argument(
        "--revoke-all", action="store_true", help="Revoke saved controller credentials and exit"
    )
    args = parser.parse_args()
    if not args.root.is_dir():
        parser.error("Shared root must be an existing directory")
    if args.revoke_all:
        Trust(args.state).revoke_all()
        print("All controller credentials revoked.", flush=True)
        return
    # Reserve the actual listener before loading state or recovering jobs. A second
    # launch must not emit a dead pairing code or disturb a running host's state.
    with ExitStack() as sockets:
        listeners = []
        try:
            for address in dict.fromkeys([args.listen, *args.also_listen]):
                listeners.append(
                    sockets.enter_context(
                        socket.create_server(
                            (address, args.port), family=socket.AF_INET6 if ":" in address else socket.AF_INET
                        )
                    )
                )
        except OSError as exc:
            parser.exit(
                1,
                f"Host did not start: cannot bind requested interface: {exc}\nNo pairing code was created; stop only verified existing hosts before retrying.\n",
            )
        agent = Agent(args.state, args.root, args.name)
        print(
            f"\nPresidential Link agent {__version__}\nDevice: {agent.name}\nShared root: {agent.root}",
            flush=True,
        )
        print(f"Certificate SHA-256:\n{pretty_fingerprint(agent.fingerprint)}", flush=True)
        if args.pair or not agent.trust.records:
            print(
                f"\nPairing code (one use, expires in 10 minutes):\n{agent.trust.open_pairing()}\n",
                flush=True,
            )
        print(
            f"Listening: https://{args.listen}:{args.port}\nKeep this process running. Ctrl+C stops the agent.",
            flush=True,
        )
        logging.basicConfig(level=logging.WARNING)
        web.run_app(
            agent.app,
            sock=listeners,
            ssl_context=agent.ssl_context,
            access_log=None,
            print=None,
            shutdown_timeout=3,
        )


if __name__ == "__main__":
    main()
