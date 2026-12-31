from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime
from html import escape
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QPlainTextEdit,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..client import Remote
from .components import button, label, row, table

PROVIDER_NAMES = [
    ("Codex", "codex"),
    ("Gemini CLI", "gemini"),
    ("Antigravity CLI", "antigravity"),
    ("Claude Code", "claude"),
]


class NewTask(QDialog):
    def __init__(self, devices, coordinator, project, parent=None, inventories=None, project_paths=None):
        super().__init__(parent)
        self.devices = devices
        self.coordinator = coordinator
        self.project = project
        self.inventories = inventories
        self.project_paths = project_paths or {}
        self.setWindowTitle("New agent conversation")
        self.resize(1200, 740)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.title = QLineEdit()
        self.title.setPlaceholderText("Optional. Uses the first line of your message by default.")
        self.objective = QPlainTextEdit()
        self.objective.setPlaceholderText("Ask a question or describe what you want the agents to do…")
        self.objective.setMaximumHeight(150)
        form.addRow("Conversation name", self.title)
        form.addRow("First message", self.objective)
        self.acceptance = QLineEdit()
        self.acceptance.setMaxLength(2000)
        self.acceptance.setPlaceholderText(
            "For example: tests pass; reviewer checks the exact diff; report unresolved issues"
        )
        layout.addLayout(form)
        layout.addWidget(label("Choose who should join the conversation", "section"))
        self.participants = QTableWidget(0, 7)
        self.participants.setHorizontalHeaderLabels(
            ["Device", "Agent", "Job", "Project folder", "Access", "Capabilities", "Team lead"]
        )
        self.participants.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.participants.verticalHeader().hide()
        self.participants.verticalHeader().setDefaultSectionSize(48)
        self.participants.horizontalHeader().setStretchLastSection(True)
        for column, width in enumerate([205, 145, 150, 235]):
            self.participants.setColumnWidth(column, width)
        layout.addWidget(self.participants, 1)
        layout.addLayout(
            row(button("+ Add agent", self.add), button("Remove last agent", self.remove), stretch=True)
        )
        advanced = QWidget()
        limits = QFormLayout(advanced)
        limits.addRow("Acceptance checks", self.acceptance)
        self.maximum = QSpinBox()
        self.maximum.setRange(2, 40)
        self.maximum.setMaximum(120)
        self.maximum.setValue(12)
        self.concurrency = QSpinBox()
        self.concurrency.setRange(1, 4)
        self.concurrency.setValue(1)
        self.context_chars = QSpinBox()
        self.context_chars.setRange(4000, 70000)
        self.context_chars.setSingleStep(2000)
        self.context_chars.setValue(12000)
        self.timeout = QSpinBox()
        self.timeout.setRange(30, 1800)
        self.timeout.setSingleStep(30)
        self.timeout.setValue(300)
        self.timeout.setSuffix(" seconds per turn")
        limits.addRow("Maximum agent turns", self.maximum)
        limits.addRow("Turn timeout", self.timeout)
        limits.addRow("Concurrent contributions (this room)", self.concurrency)
        limits.addRow("History characters per contribution", self.context_chars)
        limits.addRow(
            label(
                "Plus: all devices share your account allowance. Turns and characters are not a monetary cap.",
                "muted",
                True,
            )
        )
        advanced.hide()
        options = button("Task options")
        options.setCheckable(True)
        options.toggled.connect(advanced.setVisible)
        layout.addLayout(row(options, stretch=True))
        layout.addWidget(advanced)
        layout.addWidget(
            label(
                "Creating a task prepares task-scoped runner access and creates isolated Git worktrees for Work participants. Start the task separately to use the selected providers. Each device needs its own installed, signed-in CLI. A worktree isolates Git changes; it does not replace the provider's permissions or an OS sandbox.",
                "muted",
                True,
            )
        )
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Create conversation")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.add()
        self.add()

    def add(self):
        index = self.participants.rowCount()
        if index >= 24:
            return
        self.participants.insertRow(index)
        device = QComboBox()
        for item in self.devices:
            device.addItem(item.get("label") or item["name"], item["id"])
        device.setCurrentIndex(max(0, device.findData(self.coordinator)))
        provider = QComboBox()
        for title, key in PROVIDER_NAMES:
            provider.addItem(title, key)
        provider.setCurrentIndex(index % len(PROVIDER_NAMES))
        role = QLineEdit(
            "Implementer / lead" if index == 0 else "Reviewer" if index == 1 else "Test specialist"
        )
        project = QLineEdit(self.project_paths.get(device.currentData(), self.project))
        project.setPlaceholderText("Relative to this device's shared root")
        mode = QComboBox()
        mode.addItem("Discuss / review", "discuss")
        mode.addItem("Work in isolated branch", "work")
        for column, widget in enumerate([device, provider, role, project, mode]):
            self.participants.setCellWidget(index, column, widget)
        self.participants.setCellWidget(index, 5, label("Provider declarations", "muted", True))
        representative = QCheckBox()
        representative.setChecked(index == 0)
        self.participants.setCellWidget(index, 6, representative)
        device.currentIndexChanged.connect(lambda _, i=index: self.mapped_project(i))
        if self.inventories is not None:
            device.currentIndexChanged.connect(lambda _, i=index: self.populate_agent(i))
            provider.currentIndexChanged.connect(lambda _, i=index: self.show_agent(i))
            self.populate_agent(index)
        self.maximum.setMinimum(self.participants.rowCount())

    def remove(self):
        if self.participants.rowCount() > 2:
            self.participants.removeRow(self.participants.rowCount() - 1)
            self.maximum.setMinimum(self.participants.rowCount())

    def configuration(self):
        items = []
        selected = set()
        representatives = {}
        for index in range(self.participants.rowCount()):
            widgets = [self.participants.cellWidget(index, column) for column in range(5)]
            if not widgets[3].text().strip():
                raise ValueError(
                    "Enter and verify a project path for every selected host; unmapped paths are not inferred"
                )
            device = next(item for item in self.devices if item["id"] == widgets[0].currentData())
            agent = widgets[1].currentData()
            if self.inventories is not None:
                if not isinstance(agent, dict):
                    raise ValueError("Register agents under Device teams before selecting them")
                key = (device["id"], agent["id"])
                if key in selected:
                    raise ValueError(
                        "Choose distinct registered agents; register separate role identities for multiple instances"
                    )
                selected.add(key)
            is_rep = self.participants.cellWidget(index, 6).isChecked()
            if is_rep and device["id"] in representatives:
                raise ValueError("Choose only one representative per device")
            if is_rep:
                representatives[device["id"]] = f"p{index + 1}"
            items.append(
                {
                    "id": f"p{index + 1}",
                    "device": dict(device),
                    "provider": agent["provider"] if isinstance(agent, dict) else agent,
                    "name": agent["name"] if isinstance(agent, dict) else widgets[1].currentText(),
                    "agent_id": agent["id"] if isinstance(agent, dict) else None,
                    "role": widgets[2].text().strip(),
                    "project": widgets[3].text().strip() or ".",
                    "mode": widgets[4].currentData(),
                }
            )
        groups = []
        for device_id in dict.fromkeys(item["device"]["id"] for item in items):
            members = [p for p in items if p["device"]["id"] == device_id]
            inventory = (self.inventories or {}).get(device_id, {})
            groups.append(
                {
                    "device_id": device_id,
                    "name": inventory.get("name", members[0]["device"]["name"] + " team"),
                    "responsibility": inventory.get(
                        "responsibility", members[0]["device"].get("role", "General development")
                    ),
                    "representative": representatives.get(device_id, members[0]["id"]),
                }
            )
        return {
            "id": uuid.uuid4().hex,
            "title": self.title.text().strip(),
            "objective": self.objective.toPlainText().strip(),
            "acceptance": self.acceptance.text().strip(),
            "participants": items,
            "max_turns": self.maximum.value(),
            "timeout": self.timeout.value(),
            "groups": groups,
            "concurrency": self.concurrency.value(),
            "context_chars": self.context_chars.value(),
        }

    def mapped_project(self, index):
        device_id = self.participants.cellWidget(index, 0).currentData()
        self.participants.cellWidget(index, 3).setText(self.project_paths.get(device_id, ""))
        self.participants.cellWidget(index, 3).setPlaceholderText(
            "No mapped clone: enter and verify this host's project path"
        )

    def populate_agent(self, index):
        device = self.participants.cellWidget(index, 0)
        provider = self.participants.cellWidget(index, 1)
        provider.blockSignals(True)
        provider.clear()
        agents = [a for a in self.inventories.get(device.currentData(), {}).get("agents", []) if a["enabled"]]
        for agent in agents:
            provider.addItem(
                agent["name"] + (" (CLI missing)" if not agent.get("cli_available") else ""), agent
            )
        if not agents:
            provider.addItem("Register an agent first", None)
        provider.setCurrentIndex(min(index, max(0, len(agents) - 1)))
        provider.blockSignals(False)
        self.show_agent(index)

    def show_agent(self, index):
        agent = self.participants.cellWidget(index, 1).currentData()
        if isinstance(agent, dict):
            self.participants.cellWidget(index, 2).setText(agent["job"])
            self.participants.cellWidget(index, 5).setText(", ".join(agent["capabilities"]))


class RoomsPanel(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.worker = window.worker
        self.client = None
        self.host_id = None
        self.room = None
        self.entries = []
        self.sending = False
        self.drafts = {}
        self.polling = False
        self.requested_room = None
        self.creating = False
        self.last_signature = None
        self.setMinimumHeight(350)
        layout = QVBoxLayout(self)
        self.host_picker = QComboBox()
        self.host_picker.setMinimumWidth(220)
        self.host_picker.currentIndexChanged.connect(self.change_host)
        layout.addLayout(
            row(
                label("Hosted on", "muted"),
                self.host_picker,
                button("New conversation", self.new_task, True),
                button("Refresh", self.refresh),
                stretch=True,
            )
        )
        split = QSplitter(Qt.Orientation.Horizontal)
        self.task_list = table(["Conversation", "Status"])
        self.task_list.setMinimumWidth(230)
        self.task_list.itemSelectionChanged.connect(self.select_room)
        split.addWidget(self.task_list)
        detail = QWidget()
        body = QVBoxLayout(detail)
        body.setContentsMargins(8, 0, 0, 0)
        self.summary = label("Start a conversation with your agents", "section", True)
        body.addWidget(self.summary)
        controls = QHBoxLayout()
        self.extra = QSpinBox()
        self.extra.setRange(0, 40)
        self.extra.setPrefix("+ ")
        self.extra.setSuffix(" turns")
        self.run_button = button("Start agents", self.start, True)
        self.run_button.setEnabled(False)
        self.pause_button = button("Pause after turn", self.pause)
        self.pause_button.setEnabled(False)
        controls.addWidget(self.run_button)
        controls.addWidget(self.pause_button)
        controls.addStretch()
        body.addLayout(controls)
        self.conversation = QTextBrowser()
        self.conversation.setOpenExternalLinks(False)
        self.conversation.setPlaceholderText("Choose a conversation to see its messages and agent replies.")
        self.details = QTabWidget()
        self.details.addTab(self.conversation, "Conversation")
        team_page = QWidget()
        team_layout = QVBoxLayout(team_page)
        self.team = label("", "muted", True)
        team_layout.addWidget(self.team)
        self.team_map = QTreeWidget()
        self.team_map.setHeaderLabels(["Team / agent", "Job / responsibility", "Capabilities", "State"])
        team_layout.addWidget(self.team_map, 1)
        self.control_target = QComboBox()
        team_layout.addLayout(
            row(
                self.control_target,
                button("Pause", lambda: self.target_control("pause")),
                button("Resume", lambda: self.target_control("resume")),
                button("Stop", lambda: self.target_control("stop")),
            )
        )
        team_layout.addLayout(
            row(
                button("Change representative", self.change_representative),
                button("Review code exchange", self.exchange_patch),
                button("Move coordinator", self.move_coordinator),
                stretch=True,
            )
        )
        self.details.addTab(team_page, "Teams & jobs")
        delivery_page = QWidget()
        delivery_layout = QVBoxLayout(delivery_page)
        self.deliveries = table(["Delivery ID", "Route", "Recipient", "State", "Attempts / detail"])
        delivery_layout.addWidget(self.deliveries, 1)
        delivery_layout.addWidget(button("Require selected result for next instruction", self.use_dependency))
        self.details.addTab(delivery_page, "Delivery receipts")
        settings = QWidget()
        settings_layout = QVBoxLayout(settings)
        settings_layout.addLayout(
            row(self.extra, button("Continue with extra turns", self.start), button("Stop agents", self.stop))
        )
        settings_layout.addWidget(button("Export conversation", self.export))
        self.requirements = QLineEdit()
        self.requirements.setPlaceholderText("Required capabilities for next message")
        self.evidence_required = QCheckBox("Require reviewed evidence")
        self.dependencies = QLineEdit()
        self.dependencies.setPlaceholderText("Required delivery IDs for next message")
        settings_layout.addLayout(row(self.requirements, self.evidence_required))
        settings_layout.addWidget(self.dependencies)
        settings_layout.addStretch()
        self.details.addTab(settings, "Run settings")
        body.addWidget(self.details, 1)
        self.recipient = QComboBox()
        self.recipient.addItem("Team representatives", "all")
        self.message = QPlainTextEdit()
        self.message.setPlaceholderText("Ask a question or give the agents their next instruction…")
        self.message.setMaximumHeight(85)
        self.send_button = button("Send & run", self.send, True)
        self.send_button.setToolTip("Send and run the selected agents using this conversation's turn limit")
        self.send_button.setEnabled(False)
        self.message.setEnabled(False)
        shortcut = QShortcut(QKeySequence("Ctrl+Return"), self.message)
        shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
        shortcut.activated.connect(self.send_button.click)
        body.addLayout(row(label("To", "muted"), self.recipient, stretch=True))
        body.addWidget(self.message)
        send_row = QHBoxLayout()
        send_row.addStretch()
        send_row.addWidget(self.send_button)
        body.addLayout(send_row)
        split.addWidget(detail)
        split.setStretchFactor(1, 3)
        layout.addWidget(split, 1)
        self.note = label("Pair a computer to start a conversation.", "muted", True)
        layout.addWidget(self.note)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(2000)

    def refresh_devices(self):
        selected = self.host_picker.currentData()
        self.host_picker.blockSignals(True)
        self.host_picker.clear()
        for device in self.window.store.data["devices"]:
            self.host_picker.addItem(device.get("label") or device["name"], device["id"])
        self.host_picker.setCurrentIndex(max(0, self.host_picker.findData(selected or self.window.active_id)))
        self.host_picker.blockSignals(False)
        if self.host_picker.currentData() != self.host_id:
            self.change_host()

    def change_host(self):
        identity = self.host_picker.currentData()
        if identity == self.host_id:
            return
        old, self.client = self.client, None
        if old:
            self.worker.submit(old.close(), failure=self.window.notice)
        self.host_id = identity
        self.switch_draft(None)
        self.room = None
        self.requested_room = None
        self.entries = []
        self.last_signature = None
        self.task_list.setRowCount(0)
        self.conversation.clear()
        self.summary.setText("Start a conversation with your agents")
        self.update_controls()
        device = self.window.store.device(identity)
        if device:
            self.client = Remote(dict(device))
            self.refresh(force=True)

    def refresh(self, checked=False, force=False):
        if self.polling or not self.client or self.window.closing or not (force or self.isVisible()):
            return
        self.polling = True
        client, host_id = self.client, self.host_id
        selected = self.room["id"] if self.room else None

        async def load():
            entries = await client.request("GET", "/rooms")
            detail = await client.request("GET", "/rooms/" + selected) if selected else None
            return entries, detail

        def done(result):
            self.polling = False
            if host_id != self.host_id:
                return
            self.entries, detail = result
            self.task_list.blockSignals(True)
            self.task_list.setRowCount(len(self.entries))
            for index, entry in enumerate(self.entries):
                self.task_list.setItem(index, 0, QTableWidgetItem(entry["title"]))
                self.task_list.setItem(index, 1, QTableWidgetItem(entry["status"].replace("_", " ")))
                if entry["id"] == selected:
                    self.task_list.selectRow(index)
            self.task_list.blockSignals(False)
            if detail and self.room and self.room["id"] == detail["id"]:
                self.render(detail)
            elif self.entries and self.room is None and self.requested_room is None:
                self.task_list.selectRow(0)
            self.note.setText("Connected. Agents can finish their turns while you’re away.")

        def failed(message):
            self.polling = False
            if host_id == self.host_id:
                self.note.setText("Coordinator unavailable or needs the v0.3 agent: " + message)

        self.worker.submit(load(), done, failed)

    def select_room(self):
        index = self.task_list.currentRow()
        if self.client and 0 <= index < len(self.entries):
            self.load_room(self.entries[index]["id"])

    def load_room(self, identity):
        client, host_id = self.client, self.host_id
        self.requested_room = identity
        self.update_controls()

        def loaded(value):
            if host_id == self.host_id and self.requested_room == identity:
                self.requested_room = None
                self.render(value)

        def failed(message):
            if host_id == self.host_id and self.requested_room == identity:
                self.requested_room = None
                self.update_controls()
                self.window.error(message)

        self.worker.submit(
            client.request("GET", "/rooms/" + identity),
            loaded,
            failed,
        )

    def update_controls(self):
        room = self.room if self.requested_room is None else None
        status = room["status"] if room else None
        running = status in {"running", "waiting_network"}
        can_send = bool(room and status not in {"cancelled", "migrating", "migrated"})
        available = can_send and room["turns"] < room["max_turns"]
        self.run_button.setText("Resume agents" if room and room["turns"] else "Start agents")
        self.run_button.setEnabled(available and not running and not self.sending)
        self.pause_button.setEnabled(running)
        self.message.setEnabled(can_send and not self.sending)
        self.recipient.setEnabled(can_send and not self.sending)
        self.send_button.setEnabled(can_send and not self.sending)
        self.send_button.setText("Sending…" if self.sending else "Send & run" if available else "Send")

    def switch_draft(self, identity):
        if self.room:
            self.drafts[self.room["id"]] = (
                self.message.toPlainText(),
                self.requirements.text(),
                self.evidence_required.isChecked(),
                self.dependencies.text(),
            )
        text, requires, evidence, dependencies = self.drafts.get(identity, ("", "", False, ""))
        self.message.setPlainText(text)
        self.requirements.setText(requires)
        self.evidence_required.setChecked(evidence)
        self.dependencies.setText(dependencies)

    def render(self, room):
        old_identity = self.room["id"] if self.room else None
        if old_identity != room["id"]:
            self.switch_draft(room["id"])
        self.room = room
        self.update_controls()
        signature = (room["id"], room["updated"])
        if signature == self.last_signature:
            return
        self.last_signature = signature
        self.summary.setText(
            f"{room['title']} · {room['status'].replace('_', ' ')} · {room['turns']}/{room['max_turns']} turns"
        )
        observation = room.get("usage_observation", {})
        self.summary.setToolTip(
            observation.get("note", "")
            + f"\nPrepared runs: {observation.get('prepared_runs', 0)}; Codex prompt characters: {observation.get('codex_prompt_chars', 0):,}. Concurrency: {room.get('concurrency', 4)}."
        )
        self.team.setText(
            "  /  ".join(
                f"{p['id']} {p['name']} · {p['device_name']} · {p['mode']}" for p in room["participants"]
            )
            + f"\nConcurrency: {room.get('concurrency', 4)} · history cap: {room.get('context_chars', 70000):,} chars · prepared Codex input: {observation.get('codex_prompt_chars', 0):,} chars (not billed tokens)"
        )
        if old_identity != room["id"] or self.recipient.count() != 2 + len(room["participants"]) + len(
            room.get("groups", [])
        ):
            self.recipient.clear()
            self.recipient.addItem("Team representatives", "all")
            self.recipient.addItem("Everyone", "everyone")
            for group in room.get("groups", []):
                self.recipient.addItem("Team · " + group["name"], group["id"])
            for participant in room["participants"]:
                self.recipient.addItem(
                    f"{participant['name']} · {participant['device_name']}", participant["id"]
                )
        previous_target = self.control_target.currentData()
        self.control_target.clear()
        self.team_map.clear()
        for group in room.get("groups", []):
            node = QTreeWidgetItem(
                [group["name"] + " · " + group["id"], group["responsibility"], "", group["status"]]
            )
            self.team_map.addTopLevelItem(node)
            self.control_target.addItem("Team · " + group["name"], group["id"])
            for participant in room["participants"]:
                if participant.get("group") == group["id"]:
                    name = participant["name"] + (
                        " ★ representative" if participant["id"] == group["representative"] else ""
                    )
                    node.addChild(
                        QTreeWidgetItem(
                            [
                                name + " · " + participant["id"],
                                participant["role"],
                                ", ".join(participant.get("capabilities", [])),
                                participant.get("status", "active"),
                            ]
                        )
                    )
                    self.control_target.addItem(participant["name"], participant["id"])
            node.setExpanded(True)
        self.control_target.setCurrentIndex(max(0, self.control_target.findData(previous_target)))
        self.delivery_rows = list(reversed(list(room.get("deliveries", {}).values())))[:200]
        self.deliveries.setRowCount(len(self.delivery_rows))
        for index, delivery in enumerate(self.delivery_rows):
            for column, value in enumerate(
                [
                    delivery["id"],
                    delivery["sender"] + " → " + delivery["to"],
                    delivery["recipient"],
                    delivery["status"],
                    str(delivery["attempts"])
                    + (" · " + str(delivery.get("error")) if delivery.get("error") else ""),
                ]
            ):
                self.deliveries.setItem(index, column, QTableWidgetItem(value))
        colors = {"message": "#dce7e2", "assignment": "#b8d5fa", "status": "#8b9aab", "error": "#edb09e"}
        roster = {p["id"]: f"{p['name']} · {p['device_name']}" for p in room["participants"]}
        roster.update({g["id"]: g["name"] for g in room.get("groups", [])})
        blocks = []
        for event in room["events"]:
            sender = (
                "You" if event["sender"] == "user" else roster.get(event["sender"], event["sender"].title())
            )
            timestamp = datetime.fromtimestamp(event["time"]).strftime("%H:%M")
            target = "Conversation" if event["to"] == "all" else roster.get(event["to"], event["to"])
            content = escape(event["text"]).replace("\n", "<br>")
            evidence = ""
            if workspace := event.get("workspace"):
                evidence = (
                    "<br><small>Branch: "
                    + escape(str(workspace.get("branch")))
                    + "<br>"
                    + escape("\n".join(workspace.get("changes", []))).replace("\n", "<br>")
                    + "</small>"
                )
            diagnostics = ""
            if event.get("diagnostics"):
                diagnostics = (
                    "<br><small>Provider diagnostics: "
                    + escape(event["diagnostics"]).replace("\n", "<br>")
                    + "</small>"
                )
            blocks.append(
                f'<p style="color:{colors.get(event["kind"], "#dce7e2")};margin-bottom:18px">'
                f"<b>{escape(sender)}</b> <small>{escape(timestamp)} · To {escape(target)}</small>"
                f"<br>{content}{evidence}{diagnostics}</p>"
            )
        bar = self.conversation.verticalScrollBar()
        bottom = bar.value() >= bar.maximum() - 20
        previous = bar.value()
        self.conversation.setHtml("".join(blocks))
        bar.setValue(bar.maximum() if bottom else previous)

    def new_task(self, checked=False, inventories=None):
        if self.creating:
            return
        devices = [dict(device) for device in self.window.store.data["devices"]]
        if not self.client or not devices:
            return self.window.error("Pair a computer to start an agent conversation.")
        if inventories is None:
            self.creating = True

            async def inventories_for_devices():
                async def load(device):
                    remote = Remote(device)
                    try:
                        return device["id"], await remote.request("GET", "/team")
                    finally:
                        await remote.close()

                results = await asyncio.gather(*(load(device) for device in devices), return_exceptions=True)
                return dict(result for result in results if isinstance(result, tuple))

            def loaded(values):
                self.creating = False
                self.new_task(inventories=values)

            def failed(error):
                self.creating = False
                self.window.error(
                    "Update selected hosts to v0.3 and register their agents under Device teams. " + error
                )

            self.worker.submit(inventories_for_devices(), loaded, failed)
            return
        if self.host_id not in inventories:
            return self.window.error(
                "The conversation host is unavailable. Choose another computer under Hosted on."
            )
        devices = [device for device in devices if device["id"] in inventories]
        project_name = (
            self.window.project_picker.currentText() if self.window.project_picker.currentData() else ""
        )
        paths = self.window.store.project_mapping(project_name) if project_name else {}
        if self.window.active_id:
            paths[self.window.active_id] = self.window.project_path.text()
        dialog = NewTask(
            devices,
            self.host_id,
            paths.get(self.host_id, ""),
            self,
            inventories=inventories,
            project_paths=paths,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            configuration = dialog.configuration()
        except ValueError as exc:
            return self.window.error(str(exc))
        if not configuration["objective"]:
            return self.window.error("Enter the first message")
        if not configuration["title"]:
            configuration["title"] = configuration["objective"].splitlines()[0][:100]
        self.creating = True
        coordinator, host_id = self.client, self.host_id
        self.note.setText("Preparing selected participants and worktrees…")

        async def prepare():
            participants, clients, grants = [], [], []
            try:
                info = await coordinator.request("GET", "/info")
                if not info.get("usage_controls"):
                    raise ValueError(
                        "Update the coordinator to v0.4 for enforced concurrency and context controls"
                    )
                for item in configuration["participants"]:
                    device = item["device"]
                    remote = Remote(device)
                    clients.append(remote)
                    grant = await remote.request(
                        "POST",
                        "/runner/grants",
                        json={
                            "room": configuration["id"],
                            "participant": item["id"],
                            "provider": item["provider"],
                            "project": item["project"],
                            "mode": item["mode"],
                            "agent_id": item["agent_id"],
                        },
                    )
                    grants.append((remote, grant["grant"]))
                    participants.append(
                        {
                            **grant,
                            "id": item["id"],
                            "provider": item["provider"],
                            "mode": item["mode"],
                            "role": item["role"],
                            "name": item["name"],
                            "device_id": device["id"],
                            "device_name": device.get("label") or device["name"],
                            "address": device["address"],
                            "fingerprint": device["fingerprint"],
                        }
                    )
                return await coordinator.request(
                    "POST", "/rooms", json={**configuration, "participants": participants}
                )
            except BaseException:
                for remote, identity in grants:
                    try:
                        await remote.request("DELETE", "/runner/grants/" + identity)
                    except Exception:
                        pass
                raise
            finally:
                for remote in clients:
                    await remote.close()

        def done(room):
            self.creating = False
            if host_id == self.host_id:
                self.render(room)
                self.refresh(force=True)
            self.window.record("Created shared task room: " + room["title"])
            self.details.setCurrentIndex(0)
            self.window.notice("Conversation ready. Click Start agents to ask the team for replies.")

        def failed(message):
            self.creating = False
            self.note.setText(
                "Setup did not complete. Any worktrees already created are preserved for inspection."
            )
            self.window.error(message)

        self.worker.submit(prepare(), done, failed)

    def action(self, operation, data=None):
        if not self.client or not self.room:
            return self.window.notice("Select or create a task room first")
        identity, host_id, client = self.room["id"], self.host_id, self.client

        def done(room):
            if host_id == self.host_id and self.room and self.room["id"] == identity:
                self.render(room)
            self.refresh(force=True)

        self.worker.submit(
            client.request("POST", f"/rooms/{identity}/{operation}", json=data or {}), done, self.window.error
        )

    def start(self):
        self.action("start", {"extra_turns": self.extra.value()})
        self.extra.setValue(0)

    def pause(self):
        self.action("pause")

    def stop(self):
        self.action("stop")

    def send(self):
        text = self.message.toPlainText().strip()
        if not text or not self.send_button.isEnabled():
            return
        identity, host_id, client = self.room["id"], self.host_id, self.client
        recipient = self.recipient.currentData()
        self.sending = True
        self.update_controls()

        def posted(room):
            self.sending = False
            self.drafts.pop(identity, None)
            if host_id == self.host_id and self.room and self.room["id"] == identity:
                self.message.clear()
                self.dependencies.clear()
                self.render(room)
                self.details.setCurrentIndex(0)
                self.message.setFocus()
            else:
                self.update_controls()
            if room["turns"] >= room["max_turns"]:
                self.window.notice("Message sent. Add turns in Run settings to run the agents again.")
            elif room["status"] == "awaiting_start":
                self.worker.submit(
                    client.request("POST", f"/rooms/{identity}/start", json={}),
                    lambda _: self.refresh(force=True),
                    lambda message: self.window.error("Message sent. Agents could not start: " + message),
                )

        def failed(message):
            self.sending = False
            self.update_controls()
            self.window.error(message)

        self.worker.submit(
            client.request(
                "POST",
                f"/rooms/{identity}/messages",
                json={
                    "text": text,
                    "to": "all" if recipient == "everyone" else recipient,
                    "requires": [s.strip() for s in self.requirements.text().split(",") if s.strip()],
                    "evidence_required": self.evidence_required.isChecked(),
                    "broadcast": recipient == "everyone",
                    "depends_on": [s.strip() for s in self.dependencies.text().split(",") if s.strip()],
                },
            ),
            posted,
            failed,
        )

    def target_control(self, operation):
        if self.control_target.currentData():
            self.action("control", {"target": self.control_target.currentData(), "operation": operation})

    def change_representative(self):
        if not self.room:
            return
        target = self.control_target.currentData()
        group = next((g for g in self.room.get("groups", []) if g["id"] == target), None)
        if not group:
            return self.window.notice("Select a team, then choose its representative")
        candidates = [
            p
            for p in self.room["participants"]
            if p["id"] in group["members"] and p.get("status") == "active"
        ]
        choices = [p["id"] + " · " + p["name"] for p in candidates]
        selected, ok = QInputDialog.getItem(
            self, "Team representative", "Choose an active member", choices, editable=False
        )
        if ok and selected:
            self.action(
                "representative", {"group": group["id"], "member": candidates[choices.index(selected)]["id"]}
            )

    def use_dependency(self):
        index = self.deliveries.currentRow()
        if 0 <= index < len(self.delivery_rows):
            self.dependencies.setText(self.delivery_rows[index]["id"])

    def exchange_patch(self):
        if not self.room:
            return
        sources = [
            d
            for d in self.room.get("deliveries", {}).values()
            if d.get("run")
            and d["status"] == "answered"
            and next(p for p in self.room["participants"] if p["id"] == d["recipient"])["mode"] == "work"
        ]
        if not sources:
            return self.window.notice(
                "Complete an editing participant's turn first. Pause affected agents before exchanging changes."
            )
        choices = [d["run"] + " · " + d["recipient"] for d in sources]
        selected, ok = QInputDialog.getItem(
            self,
            "Review a worktree patch",
            "Choose the source run (current worktree changes)",
            choices,
            editable=False,
        )
        if not ok:
            return
        source = sources[choices.index(selected)]
        targets = [
            p
            for p in self.room["participants"]
            if p["mode"] == "work" and p["id"] != source["recipient"] and p.get("status") != "stopped"
        ]
        target_choices = [p["id"] + " · " + p["name"] + " · " + p["device_name"] for p in targets]
        if not targets:
            return self.window.notice(
                "Select another editing participant in an isolated worktree as the destination"
            )
        selected, ok = QInputDialog.getItem(
            self,
            "Patch destination",
            "Changes apply only to this task's isolated worktree",
            target_choices,
            editable=False,
        )
        if not ok:
            return
        identity = self.room["id"]
        client = self.client

        def previewed(value):
            dialog = QDialog(self)
            dialog.setWindowTitle("Review exact patch before applying")
            dialog.resize(950, 650)
            layout = QVBoxLayout(dialog)
            layout.addWidget(
                label("SHA-256: " + value["sha256"] + "\nFiles: " + ", ".join(value["files"]), "muted", True)
            )
            patch = QPlainTextEdit(value["preview"])
            patch.setReadOnly(True)
            layout.addWidget(patch, 1)
            buttons = QDialogButtonBox(
                QDialogButtonBox.StandardButton.Apply | QDialogButtonBox.StandardButton.Cancel
            )
            buttons.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(dialog.accept)
            buttons.rejected.connect(dialog.reject)
            layout.addWidget(buttons)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.worker.submit(
                    client.request("POST", f"/rooms/{identity}/patch/apply", json={"plan": value["plan"]}),
                    lambda _: self.window.notice(
                        "Reviewed patch applied to the isolated destination worktree. No commit, merge or push was made."
                    ),
                    self.window.error,
                )

        self.worker.submit(
            client.request(
                "POST",
                f"/rooms/{identity}/patch/preview",
                json={"run": source["run"], "target": targets[target_choices.index(selected)]["id"]},
            ),
            previewed,
            self.window.error,
        )

    def move_coordinator(self):
        if not self.room:
            return
        destinations = [d for d in self.window.store.data["devices"] if d["id"] != self.host_id]
        if not destinations:
            return self.window.notice("Pair another host before moving coordination")
        choices = [d.get("label") or d["name"] for d in destinations]
        selected, ok = QInputDialog.getItem(
            self,
            "Move paused coordinator",
            "Pause and settle all turns first. Transfer this task and scoped runner credentials to:",
            choices,
            editable=False,
        )
        if not ok:
            return
        target = destinations[choices.index(selected)]
        source, room_id = self.client, self.room["id"]

        async def move():
            remote = Remote(target)
            try:
                info = await remote.request("GET", "/info")
                if not info.get("usage_controls") or info["id"] != target["id"]:
                    raise ValueError(
                        "Destination must be the paired v0.4 host so task usage controls remain enforced"
                    )
                checkpoint = await source.request(
                    "POST", f"/rooms/{room_id}/move", json={"destination": target["id"]}
                )
                return await remote.request("POST", "/room-import", json=checkpoint)
            finally:
                await remote.close()

        def done(room):
            self.host_picker.setCurrentIndex(self.host_picker.findData(target["id"]))
            self.render(room)
            self.window.notice(
                "Coordinator moved in paused state. The old host cannot dispatch this room. Click Start when ready."
            )

        self.worker.submit(move(), done, self.window.error)

    def export(self):
        if not self.room:
            return
        file, _ = QFileDialog.getSaveFileName(
            self, "Export task conversation", self.room["title"] + ".json", "JSON (*.json)"
        )
        if file:
            try:
                Path(file).write_text(json.dumps(self.room, indent=2, ensure_ascii=False), encoding="utf-8")
                self.window.notice("Conversation exported without runner credentials")
            except OSError as exc:
                self.window.error(str(exc))

    async def shutdown(self):
        if self.client:
            await self.client.close()
