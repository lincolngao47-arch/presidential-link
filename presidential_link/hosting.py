"""User-started detached hosts with bounded log display and verified process ownership."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import psutil

from .paths import read_json, write_private


class ManagedHost:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.record = self.directory / "managed-host.json"
        self.log = self.directory / "host-output.log"

    def process(self):
        data = read_json(self.record)
        try:
            process = psutil.Process(data["pid"])
            if (
                abs(process.create_time() - data["created"]) < 0.01
                and process.cmdline() == data["command"]
                and process.status() != psutil.STATUS_ZOMBIE
            ):
                return process
        except (KeyError, psutil.Error):
            pass
        return None

    def start(self, *, listen, port, root, name, extra_listen=()):
        if self.process():
            raise ValueError(
                "Managed host is already running. Stop it before changing settings or renewing pairing."
            )
        root = Path(root).expanduser().resolve()
        if not root.is_dir():
            raise ValueError("Choose an existing shared root folder")
        args = [sys.executable] + (
            ["--agent"] if getattr(sys, "frozen", False) else ["-m", "presidential_link.agent"]
        )
        args += [
            "--listen",
            listen,
            "--port",
            str(port),
            "--root",
            str(root),
            "--name",
            name,
            "--state",
            str(self.directory / "agent"),
            "--pair",
        ]
        for address in extra_listen:
            args += ["--also-listen", address]
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(self.log, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o600)
        options = (
            {"start_new_session": True}
            if os.name != "nt"
            else {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS}
        )
        try:
            with os.fdopen(fd, "wb") as output:
                process = subprocess.Popen(
                    args,
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    cwd=Path(__file__).resolve().parent.parent,
                    **options,
                )
            try:
                created = psutil.Process(process.pid).create_time()
                write_private(self.record, {"pid": process.pid, "created": created, "command": args})
            except BaseException:
                process.terminate()
                raise
        except OSError as exc:
            raise ValueError(f"Could not start host: {exc}") from exc

    def stop(self):
        process = self.process()
        if process:
            # Children include provider jobs/PTYs; stopping a host is explicit cancellation.
            children = process.children(recursive=True)
            for child in reversed(children):
                try:
                    child.terminate()
                except psutil.Error:
                    pass
            try:
                process.terminate()
                _, alive = psutil.wait_procs([*children, process], timeout=2)
                for survivor in alive:
                    survivor.kill()
            except psutil.Error:
                pass
        self.record.unlink(missing_ok=True)

    def output(self):
        if not self.log.exists():
            return "No managed host has been started."
        with self.log.open("rb") as stream:
            stream.seek(max(0, self.log.stat().st_size - 64000))
            return stream.read().decode(errors="replace")
