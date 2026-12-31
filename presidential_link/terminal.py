"""Real PTYs. A terminal survives a controller disconnect until closed or agent exit."""

from __future__ import annotations

import asyncio
import codecs
import os
import shutil
import signal
import subprocess
import sys
import threading
import uuid
from pathlib import Path


class Terminal:
    def __init__(
        self,
        owner: str,
        cwd: Path,
        loop: asyncio.AbstractEventLoop,
        notify,
        launch_codex: bool = False,
        provider: str | None = None,
    ):
        self.id = uuid.uuid4().hex
        self.owner = owner
        self.cwd = str(cwd)
        self.loop = loop
        self.notify = notify
        self.buffer = ""
        self.closed = False
        self.terminated = False
        self.fd = None
        self.lock = threading.Lock()
        self.decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        from .workspace import PROVIDERS, resolve_tool, tool_environment

        self.provider = provider or ("codex" if launch_codex else None)
        if self.provider and self.provider not in PROVIDERS:
            raise ValueError("Unsupported coding tool")
        executable = resolve_tool(self.provider) if self.provider else None
        if self.provider and not executable:
            raise ValueError(
                f"{self.provider} CLI is not on this host's PATH. Use Tools diagnostics, or open its desktop app through Desktop."
            )
        if sys.platform == "win32":
            from winpty import PtyProcess

            command = executable if self.provider else (shutil.which("pwsh") or "powershell.exe")
            self.process = PtyProcess.spawn(
                command, cwd=str(cwd), dimensions=(30, 110), env=tool_environment()
            )
        else:
            import pty

            self.fd, slave = pty.openpty()
            environment = dict(tool_environment(), TERM="xterm-256color", COLORTERM="truecolor")
            command = (
                [executable]
                if self.provider
                else [os.environ.get("SHELL", "/bin/zsh" if sys.platform == "darwin" else "/bin/bash"), "-l"]
            )
            try:
                self.process = subprocess.Popen(
                    command,
                    cwd=cwd,
                    env=environment,
                    stdin=slave,
                    stdout=slave,
                    stderr=slave,
                    start_new_session=True,
                )
            except BaseException:
                os.close(self.fd)
                raise
            finally:
                os.close(slave)
        threading.Thread(target=self._read, daemon=True, name=f"pty-{self.id[:6]}").start()

    def _read(self):
        try:
            while not self.closed:
                data = self.process.read(8192) if sys.platform == "win32" else os.read(self.fd, 8192)
                if not data:
                    break
                text = data if isinstance(data, str) else self.decoder.decode(data)
                with self.lock:
                    self.buffer = (self.buffer + text)[-256_000:]
                self.loop.call_soon_threadsafe(self.notify, self.id, text)
        except (OSError, EOFError):
            pass
        finally:
            self.closed = True
            if not self.loop.is_closed():
                self.loop.call_soon_threadsafe(self.notify, self.id, "\r\n[Session ended]\r\n")

    def write(self, text: str):
        if self.closed:
            raise ValueError("Terminal has exited. Start a new terminal.")
        if sys.platform == "win32":
            self.process.write(text)
        else:
            os.write(self.fd, text.encode("utf-8"))

    def resize(self, cols: int, rows: int):
        cols, rows = max(20, min(300, cols)), max(5, min(100, rows))
        if self.closed:
            return
        if sys.platform == "win32":
            self.process.setwinsize(rows, cols)
        else:
            import fcntl
            import struct
            import termios

            fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def close(self):
        if self.terminated:
            return
        self.terminated = True
        self.closed = True
        if sys.platform == "win32":
            self.process.close(force=True)
        else:
            try:
                os.killpg(self.process.pid, signal.SIGHUP)
            except ProcessLookupError:
                pass
            try:
                os.close(self.fd)
            except OSError:
                pass
