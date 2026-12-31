from __future__ import annotations

import asyncio
import hashlib
import json
import platform
import secrets
import ssl
import time
from contextlib import suppress
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp
from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription

from .paths import contained_path, read_json, sha256_file, write_private


def normalize_address(address: str) -> str:
    address = address.strip()
    if "://" not in address:
        address = "https://" + address
    parts = urlsplit(address)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username
        or parts.password
        or parts.path not in {"", "/"}
        or parts.query
        or parts.fragment
    ):
        raise ValueError("Enter an HTTPS agent address, for example https://100.80.1.2:9417")
    try:
        port = parts.port or 9417
    except ValueError as exc:
        raise ValueError("Invalid port") from exc
    if not 1 <= port <= 65535:
        raise ValueError("Invalid port")
    host = f"[{parts.hostname}]" if ":" in parts.hostname else parts.hostname
    return f"https://{host}:{port}"


async def probe_certificate(address: str) -> str:
    parts = urlsplit(normalize_address(address))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    # No code, token, HTTP request or other credentials are sent during discovery.
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(parts.hostname, parts.port, ssl=context), 8
    )
    try:
        certificate = writer.get_extra_info("ssl_object").getpeercert(binary_form=True)
        return hashlib.sha256(certificate).hexdigest()
    finally:
        writer.close()
        with suppress(Exception):
            await writer.wait_closed()


class RemoteError(Exception):
    pass


class BandwidthLimiter:
    def __init__(self, kib_per_second=0):
        self.kib_per_second = kib_per_second
        self.lock = asyncio.Lock()

    async def pace(self, size):
        if self.kib_per_second <= 0:
            await asyncio.sleep(0.025)
            return
        async with self.lock:
            await asyncio.sleep(size / (self.kib_per_second * 1024))


class Remote:
    def __init__(self, device: dict, notify=lambda *args: None):
        self.device = device
        self.address = normalize_address(device["address"])
        self.fingerprint = aiohttp.Fingerprint(bytes.fromhex(device["fingerprint"]))
        self.token = device.get("token", "")
        self.notify = notify
        self.http: aiohttp.ClientSession | None = None
        self.ws = None
        self.session_id = None
        self.pending = {}
        self.reader_task = None
        self.ping_task = None
        self.pc = None
        self.channel = None
        self.positioned_buttons = False
        self.video_task = None
        self.tunnels = []
        self.closed = False
        self.connected = False
        self.bandwidth = BandwidthLimiter()

    async def start_http(self):
        if self.http is None or self.http.closed:
            self.http = aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(ssl=self.fingerprint, limit=12),
                headers={"Authorization": "Bearer " + self.token},
                timeout=aiohttp.ClientTimeout(total=30, connect=8, sock_read=20),
            )

    async def request(self, method: str, path: str, **kwargs):
        await self.start_http()
        async with self.http.request(method, self.address + path, **kwargs) as response:
            if response.status >= 400:
                try:
                    message = (await response.json()).get("error", f"Agent returned {response.status}")
                except (ValueError, aiohttp.ContentTypeError):
                    message = f"Agent returned HTTP {response.status}"
                raise RemoteError(message)
            return await response.json()

    async def pair(self, code: str) -> dict:
        result = await self.request("POST", "/pair", json={"code": code, "name": platform.node()})
        self.token = result["token"]
        await self.http.close()
        self.http = None
        self.device.update(result)
        return self.device

    async def connect(self):
        self.closed = False
        await self.start_http()
        info = await self.request("GET", "/info")
        self.ws = await self.http.ws_connect(self.address + "/events", heartbeat=15, max_msg_size=1024 * 1024)
        first = await asyncio.wait_for(self.ws.receive_json(), 10)
        self.session_id = first["session"]
        self.connected = True
        self.reader_task = asyncio.create_task(self._read())
        self.ping_task = asyncio.create_task(self._ping())
        self.notify("connected", info)
        return info

    async def _read(self):
        try:
            async for message in self.ws:
                if message.type != aiohttp.WSMsgType.TEXT:
                    continue
                data = json.loads(message.data)
                if "reply" in data:
                    future = self.pending.pop(data["reply"], None)
                    if future and not future.done():
                        if "error" in data:
                            future.set_exception(RemoteError(data["error"]))
                        else:
                            future.set_result(data.get("data"))
                else:
                    self.notify(data.get("event", "unknown"), data.get("data", data))
        except (aiohttp.ClientError, ValueError) as exc:
            self.notify("warning", str(exc))
        finally:
            self.connected = False
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(RemoteError("Connection lost; reconnect to resume"))
            self.pending.clear()
            if not self.closed:
                self.notify("disconnected", "Connection lost. Reconnecting…")

    async def _ping(self):
        while self.connected:
            start = time.perf_counter()
            try:
                await self.rpc("ping", time=start)
                self.notify("latency", round((time.perf_counter() - start) * 1000, 1))
            except Exception:
                break
            await asyncio.sleep(3)

    async def rpc(self, operation: str, **data):
        if not self.connected:
            raise RemoteError("Connect to the device first")
        identity = secrets.token_hex(8)
        future = asyncio.get_running_loop().create_future()
        self.pending[identity] = future
        try:
            await self.ws.send_json({"request": identity, "op": operation, **data})
            return await asyncio.wait_for(future, 15)
        finally:
            self.pending.pop(identity, None)

    async def desktop(self, monitor=1, width=1920, fps=30):
        await self.stop_desktop()
        pc = self.pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        transceiver = pc.addTransceiver("video", direction="recvonly")
        if width >= 2560:
            from aiortc import RTCRtpReceiver

            codecs = RTCRtpReceiver.getCapabilities("video").codecs
            # Prefer H.264 for the text presets. Keep VP8 and retransmission available.
            transceiver.setCodecPreferences(sorted(codecs, key=lambda codec: codec.mimeType != "video/H264"))
        channel = self.channel = pc.createDataChannel("input", ordered=True)

        @channel.on("open")
        def input_open():
            if self.channel is channel:
                self.notify("desktop_input_ready", True)

        @channel.on("close")
        def input_closed():
            if self.channel is channel:
                self.notify("desktop_input_ready", False)

        @self.channel.on("message")
        def message(raw):
            try:
                data = json.loads(raw)
                if "error" in data:
                    self.notify("warning", data["error"])
            except ValueError:
                pass

        @pc.on("track")
        def track_received(track):
            async def receive():
                try:
                    while True:
                        frame = await track.recv()
                        # Copy here; Qt receives the newest RGB bytes with no AV frame lifetime dependency.
                        image = await asyncio.to_thread(frame.to_image)
                        self.notify("frame", (image.tobytes(), image.width, image.height))
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    if not self.closed and self.pc is pc:
                        self.notify("desktop_stopped", str(exc) or "Desktop stream ended")

            self.video_task = asyncio.create_task(receive())

        @pc.on("connectionstatechange")
        def state_changed():
            if self.pc is pc:
                self.notify("desktop_state", pc.connectionState)

        try:
            await pc.setLocalDescription(await pc.createOffer())
            answer = await self.request(
                "POST",
                "/desktop",
                json={
                    "session": self.session_id,
                    "sdp": pc.localDescription.sdp,
                    "type": pc.localDescription.type,
                    "monitor": monitor,
                    "width": width,
                    "fps": fps,
                },
            )
            self.positioned_buttons = bool(answer.get("positioned_buttons"))
            await pc.setRemoteDescription(RTCSessionDescription(sdp=answer["sdp"], type=answer["type"]))
            self.notify("displays", answer["displays"])
        except BaseException:
            await self.stop_desktop()
            raise

    def send_input(self, data: dict):
        channel = self.channel
        if not channel or channel.readyState != "open":
            return
        if data["type"] == "move" and channel.bufferedAmount >= 1024:
            return
        if not self.positioned_buttons and data["type"] == "button" and "x" in data and "y" in data:
            # Keep position and click together on the ordered channel, including on older hosts.
            channel.send(json.dumps({"type": "move", "x": data["x"], "y": data["y"]}))
        channel.send(json.dumps(data))

    async def stop_desktop(self):
        if self.pc:
            pc, self.pc = self.pc, None
            self.send_input({"type": "release"})
            self.channel = None
            self.notify("desktop_input_ready", False)
            if self.video_task:
                self.video_task.cancel()
                await asyncio.gather(self.video_task, return_exceptions=True)
                self.video_task = None
            await pc.close()
            if self.session_id and self.connected:
                with suppress(Exception):
                    await self.request("DELETE", f"/desktop/{self.session_id}")

    async def upload(self, source: Path, remote_path: str, progress, overwrite=False):
        before = source.stat()
        digest = await asyncio.to_thread(sha256_file, source)
        result = await self.request(
            "POST",
            "/uploads",
            json={"path": remote_path, "size": before.st_size, "sha256": digest, "overwrite": overwrite},
        )
        offset, identity = result["offset"], result["id"]
        progress(offset, before.st_size)
        with source.open("rb") as file:
            file.seek(offset)
            while chunk := await asyncio.to_thread(file.read, 512 * 1024):
                await self.bandwidth.pace(len(chunk))
                response = await self.request(
                    "PUT", f"/uploads/{identity}", data=chunk, headers={"Upload-Offset": str(offset)}
                )
                offset = response["offset"]
                progress(offset, before.st_size)
        if (source.stat().st_mtime_ns, source.stat().st_size) != (before.st_mtime_ns, before.st_size):
            raise RemoteError("Local file changed during transfer. Retry with the new file.")
        await self.request("POST", f"/uploads/{identity}/commit")

    async def download(self, remote_path: str, destination: Path, progress, overwrite=False):
        if destination.exists() and not overwrite:
            raise FileExistsError("Local destination already exists")
        info = await self.request(
            "GET", "/file/info", params={"path": remote_path}, timeout=aiohttp.ClientTimeout(total=600)
        )
        part = destination.with_name(destination.name + ".presidential-part")
        meta_path = destination.with_name(destination.name + ".presidential-resume.json")
        expected = {"device": self.device["id"], "path": remote_path, **info}
        previous = read_json(meta_path)
        if previous != expected or not part.exists() or part.stat().st_size > info["size"]:
            part.touch(mode=0o600)
            with part.open("wb"):
                pass
            write_private(meta_path, expected)
        offset = part.stat().st_size
        if offset < info["size"]:
            await self.start_http()
            async with self.http.get(
                self.address + "/file",
                params={"path": remote_path},
                headers={"Range": f"bytes={offset}-"},
                timeout=aiohttp.ClientTimeout(total=None, sock_read=30),
            ) as response:
                if response.status not in {200, 206}:
                    raise RemoteError(f"Download failed: HTTP {response.status}")
                if response.status == 200 and offset:
                    offset = 0
                with part.open("ab" if offset else "wb") as out:
                    async for chunk in response.content.iter_chunked(512 * 1024):
                        await self.bandwidth.pace(len(chunk))
                        await asyncio.to_thread(out.write, chunk)
                        offset += len(chunk)
                        progress(offset, info["size"])
        if (
            part.stat().st_size != info["size"]
            or await asyncio.to_thread(sha256_file, part) != info["sha256"]
        ):
            raise RemoteError("Download failed SHA-256 verification; the source may have changed. Retry.")
        if overwrite:
            part.replace(destination)
        else:
            import os

            os.link(part, destination)
            part.unlink()
        meta_path.unlink(missing_ok=True)
        progress(info["size"], info["size"])

    async def upload_tree(self, source: Path, remote_path: str, progress):
        if source.is_symlink():
            raise RemoteError("Symbolic links are not included in folder transfers")
        if source.is_file():
            try:
                listing = await self.request("GET", "/file/info", params={"path": remote_path})
            except RemoteError:
                listing = None
            if (
                listing
                and listing["size"] == source.stat().st_size
                and listing["sha256"] == await asyncio.to_thread(sha256_file, source)
            ):
                progress(listing["size"], listing["size"])
                return
            return await self.upload(source, remote_path, progress)
        try:
            await self.request("POST", "/folders", json={"path": remote_path})
        except RemoteError:
            listing = await self.request("GET", "/files", params={"path": remote_path})
            if not isinstance(listing.get("entries"), list):
                raise
        for child in sorted(source.iterdir()):
            await self.upload_tree(child, remote_path.rstrip("/") + "/" + child.name, progress)

    async def download_tree(self, remote_path: str, destination: Path, progress):
        listing = await self.request("GET", "/files", params={"path": remote_path})
        destination.mkdir(parents=True, exist_ok=True)
        for entry in listing["entries"]:
            target = contained_path(destination, entry["name"])
            if entry["directory"]:
                await self.download_tree(entry["path"], target, progress)
            else:
                if target.is_file():
                    info = await self.request("GET", "/file/info", params={"path": entry["path"]})
                    if info["sha256"] == await asyncio.to_thread(sha256_file, target):
                        progress(info["size"], info["size"])
                        continue
                await self.download(entry["path"], target, progress)

    async def preview(self, remote_port: int) -> int:
        if not 1024 <= remote_port <= 65535:
            raise ValueError("Choose a development port between 1024 and 65535")
        # Validate the destination before announcing a usable preview.
        await self.start_http()
        ws = await self.http.ws_connect(self.address + f"/tunnel?port={remote_port}", heartbeat=15)
        await ws.close()

        async def connected(reader, writer):
            try:
                async with self.http.ws_connect(
                    self.address + f"/tunnel?port={remote_port}", heartbeat=15
                ) as ws:

                    async def local_to_remote():
                        while chunk := await reader.read(65536):
                            await ws.send_bytes(chunk)
                        await ws.close()

                    task = asyncio.create_task(local_to_remote())
                    try:
                        async for message in ws:
                            if message.type == aiohttp.WSMsgType.BINARY:
                                writer.write(message.data)
                                await writer.drain()
                    finally:
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
            except Exception as exc:
                self.notify("warning", f"Preview connection: {exc}")
            finally:
                writer.close()
                with suppress(Exception):
                    await writer.wait_closed()

        server = await asyncio.start_server(connected, "127.0.0.1", 0)
        self.tunnels.append(server)
        return server.sockets[0].getsockname()[1]

    async def close(self):
        self.closed = True
        self.connected = False
        for server in self.tunnels:
            server.close()
            await server.wait_closed()
        self.tunnels.clear()
        await self.stop_desktop()
        if self.ws:
            await self.ws.close()
        for task in [self.reader_task, self.ping_task]:
            if task and task is not asyncio.current_task():
                task.cancel()
        await asyncio.gather(
            *(t for t in [self.reader_task, self.ping_task] if t and t is not asyncio.current_task()),
            return_exceptions=True,
        )
        if self.http:
            await self.http.close()


class Store:
    def __init__(self, directory: Path):
        self.path = directory / "workspace.json"
        self.data = read_json(self.path, {"devices": [], "projects": [], "transfers": [], "activity": []})
        for key in ("devices", "projects", "transfers", "activity"):
            self.data.setdefault(key, [])

    def save(self):
        write_private(self.path, self.data)

    def device(self, identity):
        return next((item for item in self.data["devices"] if item["id"] == identity), None)

    def add_device(self, device):
        self.data["devices"] = [item for item in self.data["devices"] if item["id"] != device["id"]] + [
            device
        ]
        self.save()

    def activity(self, message):
        self.data["activity"].insert(0, {"message": message, "time": time.time()})
        self.data["activity"] = self.data["activity"][:200]
        self.save()

    def map_project(self, name, device, path):
        name = name.strip()
        if not name or len(name) > 150 or not self.device(device):
            raise ValueError("Choose a paired device and a project name up to 150 characters")
        # A shared logical name links clones; paths remain explicit and local to each host.
        existing = next(
            (
                p
                for p in self.data["projects"]
                if p["device"] == device and p["name"].casefold() == name.casefold()
            ),
            None,
        )
        item = existing or {"id": secrets.token_hex(16), "name": name, "device": device}
        item["path"] = path.strip() or "."
        if not existing:
            self.data["projects"].append(item)
        self.save()
        return item

    def project_mapping(self, name):
        return {
            p["device"]: p["path"] for p in self.data["projects"] if p["name"].casefold() == name.casefold()
        }
