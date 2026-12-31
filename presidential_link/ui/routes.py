"""Explicit route comparison; identity and authorization must match before saving."""

import asyncio
import statistics
import time

from PySide6.QtWidgets import QDialog, QInputDialog, QTableWidgetItem, QVBoxLayout

from ..client import Remote, normalize_address
from .components import button, label, row, table


class RoutesDialog(QDialog):
    def __init__(self, window, device):
        super().__init__(window)
        self.window, self.device = window, device
        self.routes = [
            dict(r)
            for r in device.get("routes", [{"name": "Original / Tailscale", "address": device["address"]}])
        ]
        if not any(r["address"] == device["address"] for r in self.routes):
            self.routes.append({"name": "Current", "address": device["address"]})
        self.setWindowTitle("Tailscale / ZeroTier routes · " + device["name"])
        self.resize(900, 500)
        layout = QVBoxLayout(self)
        layout.addWidget(
            label(
                "Keep both routes. New addresses must present the existing certificate and authenticate as the same device. Tests measure control RTT, not video latency. The host must listen on each interface.",
                "muted",
                True,
            )
        )
        self.list = table(["Network", "Address", "Result"])
        layout.addWidget(self.list)
        self.busy = False
        layout.addLayout(
            row(
                button("Add & verify address", self.add),
                button("Compare routes", self.compare),
                button("Use selected route", self.use),
            )
        )
        self.refresh()

    def refresh(self):
        self.list.setRowCount(len(self.routes))
        for i, route in enumerate(self.routes):
            for c, text in enumerate(
                [
                    route["name"],
                    route["address"],
                    route.get("result", "Not tested")
                    + (" · current" if route["address"] == self.device["address"] else ""),
                ]
            ):
                self.list.setItem(i, c, QTableWidgetItem(text))

    async def probe(self, route):
        remote = Remote({**self.device, "address": route["address"]})
        try:
            info = await remote.connect()
            if info["id"] != self.device["id"]:
                raise ValueError("Different device identity")
            samples = []
            for _ in range(3):
                started = time.monotonic()
                await remote.rpc("ping")
                samples.append((time.monotonic() - started) * 1000)
            return {
                **route,
                "result": f"Verified · {statistics.median(samples):.0f} ms median",
                "verified": True,
            }
        finally:
            await remote.close()

    def add(self):
        if self.busy:
            return
        address, ok = QInputDialog.getText(
            self, "Additional private route", "ZeroTier/LAN HTTPS address, including port 9417"
        )
        if not ok:
            return
        try:
            address = normalize_address(address)
        except ValueError as exc:
            return self.window.error(str(exc))
        if any(r["address"] == address for r in self.routes):
            return self.window.notice("Address already saved; compare routes to retest")
        name, ok = QInputDialog.getText(self, "Network label", "For example ZeroTier", text="ZeroTier")
        if not ok:
            return
        self.busy = True

        def done(route):
            self.busy = False
            self.routes.append(route)
            self.save()

        def failed(error):
            self.busy = False
            self.window.error("Route not saved: " + error)

        self.window.worker.submit(
            self.probe({"name": name[:80] or "Private route", "address": address}), done, failed
        )

    def save(self):
        self.device["routes"] = self.routes
        self.window.store.save()
        self.refresh()

    def compare(self):
        if self.busy:
            return
        self.busy = True

        async def check():
            async def one(route):
                try:
                    return await self.probe(route)
                except Exception as exc:
                    return {**route, "verified": False, "result": str(exc)[:160]}

            return await asyncio.gather(*(one(r) for r in self.routes))

        def done(routes):
            self.busy = False
            self.routes = routes
            self.save()

        self.window.worker.submit(
            check(), done, lambda e: (setattr(self, "busy", False), self.window.error(e))
        )

    def use(self):
        index = self.list.currentRow()
        if self.busy or index < 0:
            return
        if any(not job.done() for job in self.window.jobs.values()):
            return self.window.error("Finish or cancel transfers before switching routes")
        route = self.routes[index]
        self.busy = True

        def done(verified):
            self.busy = False
            self.window.disconnect_device()
            self.routes[index] = verified
            self.device["address"] = verified["address"]
            self.save()
            self.window.refresh_devices()
            self.window.connect_device(self.device["id"])
            self.accept()

        self.window.worker.submit(
            self.probe(route), done, lambda e: (setattr(self, "busy", False), self.window.error(e))
        )
