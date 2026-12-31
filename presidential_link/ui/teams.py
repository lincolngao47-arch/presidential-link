from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QInputDialog,
    QLineEdit,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..client import Remote
from ..teams import GENERAL
from .components import button, label, row, table


class TeamsPanel(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window, self.worker = window, window.worker
        self.client = None
        self.host_id = None
        self.inventory = None
        layout = QVBoxLayout(self)
        self.devices = QComboBox()
        self.devices.currentIndexChanged.connect(self.change_host)
        layout.addLayout(
            row(
                label("Device team", "section"),
                self.devices,
                button("Refresh", self.refresh),
                button("Team responsibility", self.profile),
                stretch=True,
            )
        )
        self.summary = label("Pair a host to configure its agent team.", "muted", True)
        layout.addWidget(self.summary)
        self.members = table(
            [
                "Agent",
                "Provider / profile",
                "Primary job",
                "Declared capabilities",
                "CLI",
                "Reviewed evidence",
            ]
        )
        layout.addWidget(self.members, 1)
        layout.addLayout(
            row(
                button("Add agent", self.add, True),
                button("Edit selected", self.edit),
                button("Check CLI / hardware", self.check),
                button("Record capability evidence", self.evidence),
                stretch=True,
            )
        )
        self.note = label(
            "Capabilities are declarations until supported by reviewed run evidence. A CLI version check does not test sign-in or model skill. Disabling a registered agent invalidates its task grants. GPU eligibility requires a successful hardware probe.",
            "muted",
            True,
        )
        layout.addWidget(self.note)

    def refresh_devices(self):
        selected = self.devices.currentData()
        self.devices.blockSignals(True)
        self.devices.clear()
        for device in self.window.store.data["devices"]:
            self.devices.addItem(device.get("label") or device["name"], device["id"])
        self.devices.setCurrentIndex(max(0, self.devices.findData(selected or self.window.active_id)))
        self.devices.blockSignals(False)
        if self.devices.currentData() != self.host_id:
            self.change_host()

    def change_host(self):
        if self.client:
            self.worker.submit(self.client.close(), failure=self.window.notice)
        self.host_id = self.devices.currentData()
        self.inventory = None
        self.members.setRowCount(0)
        device = self.window.store.device(self.host_id)
        self.client = Remote(dict(device)) if device else None
        self.refresh()

    def refresh(self):
        if self.client:
            identity = self.host_id
            self.worker.submit(
                self.client.request("GET", "/team"),
                lambda data: self.render(data) if identity == self.host_id else None,
                lambda error: self.summary.setText("Team registry unavailable; host needs v0.3: " + error),
            )

    def render(self, data):
        self.inventory = data
        self.summary.setText(data["name"] + " · " + data["responsibility"])
        self.members.setRowCount(len(data["agents"]))
        for index, agent in enumerate(data["agents"]):
            for column, value in enumerate(
                [
                    agent["name"] + (" (disabled)" if not agent["enabled"] else ""),
                    agent["provider"]
                    + (" / " + agent["model_profile"] if agent["model_profile"] else " / existing default"),
                    agent["job"],
                    ", ".join(agent["capabilities"]),
                    "Found" if agent["cli_available"] else "Missing",
                    ", ".join(e["capability"] for e in agent["evidence"]) or "Not recorded",
                ]
            ):
                self.members.setItem(index, column, QTableWidgetItem(value))

    def selected(self):
        index = self.members.currentRow()
        if self.inventory and 0 <= index < len(self.inventory["agents"]):
            return self.inventory["agents"][index]
        return None

    def request(self, path, data=None):
        if not self.client:
            return self.window.notice("Select a paired host first")
        identity = self.host_id
        self.worker.submit(
            self.client.request("POST", path, json=data or {}),
            lambda value: self.render(value) if identity == self.host_id else None,
            self.window.error,
        )

    def profile(self):
        if not self.inventory:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Device team's responsibility")
        form = QFormLayout(dialog)
        name = QLineEdit(self.inventory["name"])
        responsibility = QLineEdit(self.inventory["responsibility"])
        responsibility.setMinimumWidth(450)
        form.addRow("Team name", name)
        form.addRow("Primary responsibility", responsibility)
        controls = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        controls.accepted.connect(dialog.accept)
        controls.rejected.connect(dialog.reject)
        form.addRow(controls)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.request("/team", {"name": name.text(), "responsibility": responsibility.text()})

    def add(self):
        self.editor(None)

    def edit(self):
        if agent := self.selected():
            self.editor(agent)

    def editor(self, previous):
        if not self.client:
            return self.window.notice("Select a paired host first")
        data = previous or {}
        dialog = QDialog(self)
        dialog.setWindowTitle("Agent identity and capability declaration")
        form = QFormLayout(dialog)
        name, job = QLineEdit(data.get("name", "")), QLineEdit(data.get("job", ""))
        provider = QComboBox()
        for title in ["codex", "gemini", "antigravity", "claude"]:
            provider.addItem(title, title)
        provider.setCurrentIndex(max(0, provider.findData(data.get("provider", "codex"))))
        profile = QLineEdit(data.get("model_profile", ""))
        profile.setPlaceholderText("Label of the host CLI's configured profile; does not override the model")
        caps = QLineEdit(", ".join(data.get("capabilities", GENERAL)))
        caps.setMinimumWidth(520)
        enabled = QCheckBox("Enabled for new and existing task grants")
        enabled.setChecked(data.get("enabled", True))
        for title, widget in [
            ("Agent name", name),
            ("Provider", provider),
            ("Primary job", job),
            ("Model/profile label", profile),
            ("Capability tags", caps),
            ("Availability", enabled),
        ]:
            form.addRow(title, widget)
        form.addRow(
            label(
                "Examples: plan, code, review, test, docs, gpu, windows.\nChanging the provider or profile label clears old capability evidence.",
                "muted",
                True,
            )
        )
        controls = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        controls.accepted.connect(dialog.accept)
        controls.rejected.connect(dialog.reject)
        form.addRow(controls)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            value = {
                "name": name.text(),
                "job": job.text(),
                "provider": provider.currentData(),
                "model_profile": profile.text(),
                "capabilities": [s.strip() for s in caps.text().split(",") if s.strip()],
                "enabled": enabled.isChecked(),
            }
            if previous:
                value["id"] = previous["id"]
            self.request("/team/agents", value)

    def check(self):
        if agent := self.selected():
            self.request(f"/team/agents/{agent['id']}/check")

    def evidence(self):
        agent = self.selected()
        if not agent:
            return

        def loaded(jobs):
            completed = [j for j in jobs if j["status"] == "completed"]
            if not completed:
                return self.window.notice("Run this registered agent on a task first, then review its output")
            identity, ok = QInputDialog.getItem(
                self,
                "Reviewed run evidence",
                "Choose a completed run whose checks you reviewed",
                [j["id"] for j in completed],
                editable=False,
            )
            if not ok:
                return
            caps, ok = QInputDialog.getText(
                self,
                "Capabilities supported by this run",
                "Comma-separated declared capabilities",
                text=", ".join(agent["capabilities"]),
            )
            if not ok:
                return
            note, ok = QInputDialog.getMultiLineText(
                self,
                "Evidence review",
                "What concrete output/checks did you inspect? An agent claiming success alone is not evidence.",
            )
            if ok:
                self.request(
                    f"/team/agents/{agent['id']}/evidence",
                    {
                        "run": identity,
                        "capabilities": [s.strip() for s in caps.split(",") if s.strip()],
                        "note": note,
                    },
                )

        self.worker.submit(
            self.client.request("GET", f"/team/agents/{agent['id']}/jobs"), loaded, self.window.error
        )

    async def shutdown(self):
        if self.client:
            await self.client.close()
