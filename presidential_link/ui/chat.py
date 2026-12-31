"""The human-facing conversation, with technical room controls kept in Advanced."""

from __future__ import annotations

import json
import re
import uuid
from html import escape
from pathlib import Path
from urllib.parse import urlsplit

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QFontDatabase, QFontMetrics, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QCompleter,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..chat_client import advance, connection, inventory
from ..chats import LIVE_REQUESTS, PROGRESS_PRIORITY, Chats, chat_progress
from ..providers import codex_model
from .components import button, label, row
from .shared_context import SharedContextDialog
from .work_log import format_work

USER_ROLE = Qt.ItemDataRole.UserRole
MENTION_PREFIX = re.compile(r"(?<![\w@])@[\w-]*$")
STATUS = {
    "preparing": "Queued",
    "draft": "Ready to start",
    "running": "Working",
    "waiting_network": "Waiting for a device",
    "finished": "Ready for review",
    "blocked": "Needs attention",
    "awaiting_input": "Waiting for your reply",
    "turn_limit": "Turn limit reached",
    "cancelled": "Stopped",
    "interrupted": "Interrupted",
    "paused": "Paused",
    "time_limit": "Time limit reached",
}


def identifier():
    return uuid.uuid4().hex


def markup(value):
    return escape(str(value)).replace("\n", "<br>")


def link(action, key, title):
    return f'<a href="link:{action}:{key}" style="color:#205e43">{title}</a>'


def transcript_card(content, background):
    return (
        f'<table width="100%" cellspacing="0" cellpadding="12" bgcolor="{background}">'
        f'<tr><td>{content}</td></tr></table><p style="margin:0;font-size:6px">&nbsp;</p>'
    )


def user_message(text):
    return (
        '<table width="100%" cellspacing="0" cellpadding="12"><tr>'
        '<td width="18%"></td><td bgcolor="#e3eee5">'
        f"<b>You</b><br>{markup(text)}</td></tr></table>"
        '<p style="margin:0;font-size:6px">&nbsp;</p>'
    )


class Composer(QPlainTextEdit):
    def __init__(self, send):
        super().__init__()
        self.send = send
        self.hints = QCompleter([], self)
        self.hints.setWidget(self)
        self.hints.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.hints.activated[str].connect(self.insert_mention)
        self.textChanged.connect(self.show_mentions)
        self.setPlaceholderText("Message your team lead… Type @ to choose an agent.")
        self.setMaximumHeight(95)

    def set_handles(self, handles):
        self.hints.model().setStringList(sorted(set(handles), key=str.casefold))

    def prefix(self):
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock, QTextCursor.MoveMode.KeepAnchor)
        return MENTION_PREFIX.search(cursor.selectedText())

    def show_mentions(self):
        if self.hasFocus() and (match := self.prefix()):
            self.hints.setCompletionPrefix(match.group())
            if self.hints.completionCount():
                area = self.cursorRect()
                area.setWidth(240)
                self.hints.complete(area)
                return
        self.hints.popup().hide()

    def insert_mention(self, choice):
        if match := self.prefix():
            cursor = self.textCursor()
            cursor.movePosition(
                QTextCursor.MoveOperation.Left, QTextCursor.MoveMode.KeepAnchor, len(match.group())
            )
            cursor.insertText(choice.split()[0] + " ")
            self.setTextCursor(cursor)

    def keyPressEvent(self, event):
        if event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter}:
            if self.hints.popup().isVisible():
                self.insert_mention(self.hints.currentCompletion())
                self.hints.popup().hide()
                return
            if not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self.send()
                return
        super().keyPressEvent(event)


class TeamDialog(QDialog):
    def __init__(self, panel, inventories, current, new):
        super().__init__(panel)
        self.setWindowTitle("New chat" if new else "Team settings")
        self.setMinimumSize(770, 410)
        self.resize(960, 500)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.title = QLineEdit("" if new else current.get("title", "Team Lead"))
        self.title.setMaxLength(150)
        self.title.setPlaceholderText("Uses the lead’s name by default")
        self.lead = QComboBox()
        form.addRow("Chat name", self.title)
        form.addRow("Lead agent", self.lead)
        layout.addLayout(form)
        layout.addWidget(
            label("Pick agents and set the shared project folder for each computer.", "muted", True)
        )
        self.grid = QTableWidget(0, 5)
        self.grid.setObjectName("teamRoster")
        self.grid.setHorizontalHeaderLabels(
            ["Join", "Agent and device", "@mention", "Project folder", "Rep."]
        )
        self.grid.horizontalHeaderItem(4).setToolTip(
            "This agent represents its device when you @mention the team."
        )
        vertical = self.grid.verticalHeader()
        vertical.hide()
        vertical.setDefaultSectionSize(56)
        header = self.grid.horizontalHeader()
        for col, width in ((0, 56), (2, 150), (4, 60)):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Fixed)
            self.grid.setColumnWidth(col, width)
        for col in (1, 3):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.grid, 1)
        self.members = []
        self.includes = []
        self.representatives = []
        self.displays = []
        seen = set()
        saved = {item["id"]: item for item in current.get("members", [])}

        def add(member, available, included):
            index = self.grid.rowCount()
            self.grid.insertRow(index)
            self.members.append(member)
            seen.add(member["id"])
            included_box = QCheckBox()
            included_box.setChecked(included)
            included_box.setAccessibleName(f"Include {member['name']} on {member['device']}")
            included_box.setToolTip(
                "Provider CLI was found" if available else "This device or provider is unavailable"
            )
            self.includes.append(included_box)
            self.add_checkbox(index, 0, included_box)
            display = f"{member['name']} · {member['device']}" + ("" if available else " (unavailable)")
            self.displays.append(display)
            cell = QTableWidgetItem(
                f"{member['name']}\n{member['device']}" + ("" if available else " (unavailable)")
            )
            cell.setToolTip(display)
            cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.grid.setItem(index, 1, cell)
            handle = QLineEdit(member["handle"])
            handle.setObjectName("teamField")
            handle.setAccessibleName(f"Chat handle for {member['name']}")
            self.grid.setCellWidget(index, 2, handle)
            project = QLineEdit(member["project"])
            project.setObjectName("teamField")
            project.setAccessibleName(f"Project folder for {member['name']} on {member['device']}")
            project.setPlaceholderText("Relative to the shared folder")
            self.grid.setCellWidget(index, 3, project)
            rep = QCheckBox()
            rep.setAccessibleName(f"Make {member['name']} a device representative")
            rep.setChecked(member["representative"])
            self.representatives.append(rep)
            self.add_checkbox(index, 4, rep)

        project_name = (
            panel.window.project_picker.currentText() if panel.window.project_picker.currentData() else ""
        )
        project_paths = panel.window.store.project_mapping(project_name) if project_name else {}
        if panel.window.active_id and panel.window.project_path.text().strip() != ".":
            project_paths.setdefault(panel.window.active_id, panel.window.project_path.text().strip())
        ordered = sorted(inventories, key=lambda item: item[0]["id"] != panel.host)
        coordinator = next((device for device, _ in ordered if device["id"] == panel.host), {})
        coordinator_hosts = self.route_hosts(coordinator)
        for device, team in ordered:
            device_name = device.get("label") or device["name"]
            team_handle = (
                "Windows"
                if team.get("platform") == "Windows" or "windows" in device_name.casefold()
                else "Mac-mini"
                if "mini" in device_name.casefold()
                else re.sub(r"[^\w-]+", "-", device_name, flags=re.ASCII).strip("-")[:64] or "Team"
            )
            agents = [agent for agent in team["agents"] if agent["enabled"]]
            if (
                coordinator.get("role") == "Collaboration host"
                and device["id"] != panel.host
                and coordinator_hosts.intersection(self.route_hosts(device))
            ):
                agents = [agent for agent in agents if agent["id"] in saved]
            agents.sort(key=lambda agent: not bool(re.search(r"lead|plan|rep", agent["name"], re.I)))
            for index, agent in enumerate(agents):
                short_name = re.sub(r"^(codex|gemini|claude|antigravity)\s+", "", agent["name"], flags=re.I)
                handle = re.sub(r"[^\w-]+", "-", short_name, flags=re.ASCII).strip("-")[:50] or "Agent"
                if any(peer["handle"].casefold() == handle.casefold() for peer in self.members):
                    handle += "-" + agent["id"][:6]
                previous = saved.get(agent["id"], {})
                member = {
                    "id": agent["id"],
                    "device_id": device["id"],
                    "name": agent["name"],
                    "device": device_name,
                    "provider": agent["provider"],
                    "job": agent["job"],
                    "team": team["name"],
                    "team_handle": previous.get("team_handle", team_handle),
                    "handle": previous.get("handle", handle),
                    "project": previous.get("project", project_paths.get(device["id"], "")),
                    "representative": previous.get("representative", index == 0),
                }
                preferred = agent["cli_available"] and agent["provider"] != "antigravity"
                add(member, agent["cli_available"], agent["id"] in saved if saved else preferred)
        for member in saved.values():
            if member["id"] not in seen:
                add(member, False, True)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        self.save_button = buttons.button(QDialogButtonBox.StandardButton.Save)
        self.save_button.setText("Create chat" if new else "Save")
        self.update_lead(current.get("lead"))
        for box in self.includes:
            box.toggled.connect(lambda _: self.update_lead(self.lead.currentData()))
        buttons.accepted.connect(self.validate)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @staticmethod
    def route_hosts(device):
        addresses = [device.get("address", ""), *(route["address"] for route in device.get("routes", []))]
        return {host for address in addresses if (host := urlsplit(address).hostname)}

    def add_checkbox(self, index, column, box):
        cell = QWidget()
        layout = QHBoxLayout(cell)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(box, 0, Qt.AlignmentFlag.AlignCenter)
        self.grid.setCellWidget(index, column, cell)

    def update_lead(self, preferred):
        self.lead.clear()
        for member, box, display in zip(self.members, self.includes, self.displays):
            if box.isChecked():
                self.lead.addItem(display, member["id"])
        self.lead.setCurrentIndex(max(0, self.lead.findData(preferred)))
        self.save_button.setEnabled(bool(self.lead.count()))

    def validate(self):
        members = []
        for index, agent in enumerate(self.members):
            if not self.includes[index].isChecked():
                continue
            handle = self.grid.cellWidget(index, 2).text().strip().lstrip("@")
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", handle) or handle.casefold() == "everyone":
                return QMessageBox.warning(
                    self, "Check agent handle", "Use letters, numbers, underscores or a dash."
                )
            members.append(
                {
                    **agent,
                    "handle": handle,
                    "project": self.grid.cellWidget(index, 3).text().strip(),
                    "representative": self.representatives[index].isChecked(),
                }
            )
        lead = self.lead.currentData()
        if lead not in {m["id"] for m in members}:
            return QMessageBox.warning(self, "Choose a lead", "Select the lead in the Join column.")
        if len({m["handle"].casefold() for m in members}) != len(members):
            return QMessageBox.warning(self, "Check agent handles", "Each agent needs a different @mention.")
        reps = [m["device_id"] for m in members if m["representative"]]
        if len(reps) != len(set(reps)):
            return QMessageBox.warning(
                self, "Choose one representative", "Select one representative per device."
            )
        self.settings = {"members": members, "lead": lead}
        self.accept()


class ChatPanel(QWidget):
    def __init__(self, window):
        super().__init__()
        self.setObjectName("simpleChat")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.window = window
        self.worker = window.worker
        self.devices = {}
        self.host = None
        self.selected = None
        self.chat = None
        self.reply_to = None
        self.pending_id = None
        self.drafts = {}
        self.scroll_positions = {}
        self.busy = False
        self.loading = False
        self.changed = 0
        self.revision = None
        self.chat_index = None
        self.agent_index = None
        self.team_chat = None
        self.chat_entries = []
        self.host_state = "unpaired"
        self.host_features = {}
        self.activity_request = None
        self.activity_fetch = None
        self.activity_timer = QTimer(self)
        self.activity_timer.timeout.connect(self.refresh_activity)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        sidebar = QWidget()
        sidebar.setObjectName("chatRail")
        sidebar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        sidebar.setFixedWidth(248)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(16, 20, 16, 16)
        side.setSpacing(10)
        brand = label("Presidential Link", "chatBrand")
        side.addWidget(brand)
        self.new_chat = button("+ New chat")
        chat_menu = QMenu(self.new_chat)
        chat_menu.addAction("All team agents", self.quick_chat)
        chat_menu.addAction("Choose agents…", lambda: self.configure(new=True))
        self.new_chat.setMenu(chat_menu)
        self.new_chat.setObjectName("chatNew")
        side.addWidget(self.new_chat)
        side.addWidget(label("Agents", "muted"))
        self.agents = QListWidget()
        self.agents.setObjectName("agentList")
        self.agents.setAccessibleName("Agents")
        self.agents.itemClicked.connect(self.open_agent)
        self.agents.itemActivated.connect(self.open_agent)
        side.addWidget(self.agents, 2)
        self.recent_label = label("Chats", "muted")
        side.addWidget(self.recent_label)
        self.chats = QListWidget()
        self.chats.setObjectName("chatList")
        self.chats.setAccessibleName("Chats")
        self.chats.currentItemChanged.connect(self.select)
        side.addWidget(self.chats, 1)
        options = button("Chat options")
        options.setCheckable(True)
        side.addWidget(options)
        preferences = QWidget()
        preferences_layout = QVBoxLayout(preferences)
        preferences_layout.setContentsMargins(0, 0, 0, 0)
        self.team_settings = button("Team settings", self.configure)
        preferences_layout.addWidget(self.team_settings)
        self.shared_context = button("Shared context", self.edit_context)
        preferences_layout.addWidget(self.shared_context)
        self.gemini_app = next(
            (
                path
                for path in (
                    Path("/Applications/Gemini.app"),
                    Path.home() / "Applications/Gemini.app",
                )
                if path.is_dir()
            ),
            None,
        )
        if self.gemini_app:
            preferences_layout.addWidget(button("Open draft in Gemini", self.handoff_to_gemini))
        preferences_layout.addWidget(label("Chat host", "muted"))
        self.host_picker = QComboBox()
        self.host_picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.host_picker.setAccessibleName("Chat host")
        self.host_picker.setToolTip("Computer that keeps your chat running")
        self.host_picker.currentIndexChanged.connect(self.change_host)
        preferences_layout.addWidget(self.host_picker)
        preferences.hide()
        options.toggled.connect(preferences.setVisible)
        side.addWidget(preferences)
        self.tools_button = button("Tools", self.open_tools_menu)
        side.addLayout(row(button("Workspace", lambda: self.window.navigate(0)), self.tools_button))
        side.addWidget(label(f"v{__version__}", "muted"))
        split.addWidget(sidebar)
        main = QWidget()
        main_layout = QVBoxLayout(main)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)
        self.heading = label("Agent chat", "chatTitle")
        self.heading.setTextFormat(Qt.TextFormat.PlainText)
        self.heading.setWordWrap(True)
        self.host_label = label("", "muted", True)
        self.host_label.setTextFormat(Qt.TextFormat.PlainText)
        self.recipient = label("", "muted", True)
        self.recipient.setTextFormat(Qt.TextFormat.PlainText)
        self.recipient.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.quiet = button("Do Not Disturb")
        self.quiet.setCheckable(True)
        self.quiet.setEnabled(False)
        self.quiet.toggled.connect(lambda value: self.change("settings", {"quiet": value}))
        header_panel = QWidget()
        header_panel.setObjectName("chatHeader")
        header_panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        header = QHBoxLayout(header_panel)
        header.setContentsMargins(28, 14, 28, 14)
        title = QVBoxLayout()
        title.setSpacing(3)
        title.addWidget(self.heading)
        title.addWidget(self.host_label)
        header.addLayout(title, 1)
        self.attention_button = button("", lambda: self.timeline.scrollToAnchor("attention"))
        self.attention_button.hide()
        self.latest_work = button("Work log", self.show_latest_work)
        self.latest_work.setToolTip("Show work for the most recent request")
        header.addWidget(self.attention_button)
        header.addWidget(self.latest_work)
        header.addWidget(self.quiet)
        main_layout.addWidget(header_panel)
        transcript = QWidget()
        transcript.setMaximumWidth(820)
        body = QVBoxLayout(transcript)
        body.setContentsMargins(18, 14, 18, 12)
        body.setSpacing(8)
        thread_row = QHBoxLayout()
        thread_row.setContentsMargins(0, 0, 0, 0)
        thread_row.setSpacing(0)
        thread_row.addStretch()
        thread_row.addWidget(transcript, 100)
        thread_row.addStretch()
        main_layout.addLayout(thread_row, 1)
        self.content = QStackedWidget()
        empty = QWidget()
        empty.setObjectName("chatCanvas")
        empty.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        empty_layout = QVBoxLayout(empty)
        empty_layout.setContentsMargins(30, 24, 30, 24)
        empty_layout.addStretch()
        self.empty_title = label("", "chatTitle", True)
        self.empty_body = label("", "muted", True)
        self.empty_action = button("", self.handle_empty_action, True)
        empty_layout.addWidget(self.empty_title)
        empty_layout.addWidget(self.empty_body)
        empty_layout.addLayout(row(self.empty_action, stretch=True))
        empty_layout.addStretch()
        self.content.addWidget(empty)
        self.timeline = QTextBrowser()
        self.timeline.setObjectName("chatCanvas")
        self.timeline.setOpenLinks(False)
        self.timeline.anchorClicked.connect(self.action_link)
        self.timeline.document().setDocumentMargin(18)
        self.content.addWidget(self.timeline)
        body.addWidget(self.content, 1)
        self.activity_panel = QWidget()
        self.activity_panel.setObjectName("chatActivity")
        self.activity_panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        activity_layout = QVBoxLayout(self.activity_panel)
        activity_layout.setContentsMargins(10, 6, 10, 8)
        activity_layout.setSpacing(5)
        self.activity_title = label("Activity", "muted", True)
        self.activity_title.setTextFormat(Qt.TextFormat.PlainText)
        self.activity_title.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        activity_layout.addLayout(row(
            self.activity_title,
            button("Full log", self.show_selected_work),
            button("Hide", self.close_activity),
        ))
        self.activity_output = QPlainTextEdit()
        self.activity_output.setAccessibleName("Agent activity")
        self.activity_output.setReadOnly(True)
        self.activity_output.setMaximumHeight(128)
        activity_layout.addWidget(self.activity_output)
        self.activity_panel.hide()
        body.addWidget(self.activity_panel)
        self.composer_area = QWidget()
        self.composer_area.setObjectName("chatComposer")
        self.composer_area.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        compose = QVBoxLayout(self.composer_area)
        compose.setContentsMargins(10, 8, 10, 8)
        compose.setSpacing(6)
        self.reply_banner = QWidget()
        self.reply_preview = label("", "muted", True)
        self.reply_preview.setTextFormat(Qt.TextFormat.PlainText)
        reply_layout = row(self.reply_preview, button("Cancel reply", self.clear_reply))
        reply_layout.setContentsMargins(0, 0, 0, 0)
        self.reply_banner.setLayout(reply_layout)
        self.reply_banner.hide()
        compose.addWidget(self.reply_banner)
        self.composer = Composer(self.send)
        self.composer.setObjectName("chatInput")
        self.composer.textChanged.connect(self.update_recipient)
        compose.addWidget(self.composer)
        self.notice = label("", "muted", True)
        self.notice.setTextFormat(Qt.TextFormat.PlainText)
        self.notice.hide()
        self.hint = label("", "muted", True)
        self.send_button = button("Send", self.send, True)
        self.mention_button = button("@", self.choose_mention)
        self.mention_button.setAccessibleName("Mention an agent")
        self.model_button = button("Model: Default", self.choose_model)
        self.model_button.setToolTip("Choose the Codex model for future messages in this chat")
        bottom = row(self.mention_button, self.recipient, self.model_button, self.send_button)
        compose.addLayout(bottom)
        body.addWidget(self.composer_area)
        body.addWidget(self.notice)
        body.addWidget(self.hint)
        split.addWidget(main)
        split.setHandleWidth(1)
        split.setSizes([248, 750])
        split.setStretchFactor(1, 1)
        layout.addWidget(split, 1)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(2200)
        self.show_empty()

    def show_empty(self):
        states = {
            "unpaired": (
                "Connect your first computer",
                "Pair a computer to choose the agents you’ll chat with.",
                "Pair a computer",
            ),
            "loading": ("Checking your chat host", "Looking for conversations on the selected computer.", ""),
            "offline": (
                "Chat host unavailable",
                "Reconnect the computer or choose another host in the sidebar.",
                "Try again",
            ),
            "legacy": (
                "This host needs an update",
                "Team chat requires Presidential Link 0.7 or later on the host. You can still use its task rooms in Advanced.",
                "Open Advanced",
            ),
            "ready": (
                "Meet your team",
                "Choose a lead, the agents who can help, and their project folders. Then send your first message.",
                "Set up team",
            ),
        }
        title, description, action = states[self.host_state]
        self.heading.setText("Agent chat")
        self.host_label.hide()
        self.recipient.hide()
        self.model_button.hide()
        self.shared_context.setEnabled(False)
        self.quiet.hide()
        self.attention_button.hide()
        self.latest_work.hide()
        self.empty_title.setText(title)
        self.empty_body.setText(description)
        self.empty_action.setText(action)
        self.empty_action.setVisible(bool(action))
        self.new_chat.setEnabled(self.host_state == "ready")
        self.team_settings.setEnabled(self.host_state == "ready")
        self.close_activity()
        self.composer_area.hide()
        self.hint.hide()
        self.content.setCurrentIndex(0)

    def handle_empty_action(self):
        if self.host_state == "unpaired":
            self.window.pair_dialog()
        elif self.host_state == "legacy":
            self.window.collab_tabs.setCurrentWidget(self.window.rooms_panel)
        elif self.host_state == "offline":
            self.refresh(force=True)
        elif self.host_state == "ready":
            self.configure()

    def open_tools_menu(self):
        tabs = self.window.collab_tabs
        menu = QMenu(self)
        for index in range(1, tabs.count()):
            action = menu.addAction(tabs.tabText(index))
            action.triggered.connect(lambda checked=False, target=index: tabs.setCurrentIndex(target))
        menu.exec(self.tools_button.mapToGlobal(self.tools_button.rect().topLeft()))
        menu.deleteLater()

    def refresh_devices(self):
        self.devices = {device["id"]: dict(device) for device in self.window.store.data["devices"]}
        preferred = self.window.store.data.get("chat_coordinator") or next(
            (identity for identity, device in self.devices.items() if "mini" in device["name"].casefold()),
            None,
        )
        choices = [(device.get("label") or device["name"], device["id"]) for device in self.devices.values()]
        current = [(self.host_picker.itemText(i), self.host_picker.itemData(i))
                   for i in range(self.host_picker.count())]
        if choices == current and self.host_picker.currentData() == self.host:
            return
        self.host_picker.blockSignals(True)
        self.host_picker.clear()
        for title, identity in choices:
            self.host_picker.addItem(title, identity)
        self.host_picker.setCurrentIndex(max(0, self.host_picker.findData(preferred)))
        self.host_picker.blockSignals(False)
        self.change_host()

    def change_host(self):
        host = self.host_picker.currentData()
        if host == self.host:
            return
        self.save_draft()
        self.host = host
        self.host_features = {}
        self.host_state = "loading" if host else "unpaired"
        self.changed += 1
        if host:
            self.window.store.data["chat_coordinator"] = host
            self.window.store.save()
        self.selected = None
        self.chat = None
        self.team_chat = None
        self.chat_entries = []
        self.revision = None
        self.restore_draft()
        self.show_notice()
        self.timeline.clear()
        self.quiet.setEnabled(False)
        self.chats.clear()
        self.agents.clear()
        self.agent_index = None
        self.chat_index = None
        self.show_empty()
        self.refresh(force=True)

    def select(self, current, previous):
        if current and current.data(USER_ROLE) != self.selected:
            self.load_chat(current.data(USER_ROLE))

    def load_chat(self, identity):
        self.save_draft()
        self.selected = identity
        self.changed += 1
        self.chat = None
        self.revision = None
        self.quiet.setEnabled(False)
        self.restore_draft()
        self.show_notice()
        self.host_state = "loading"
        self.show_empty()
        self.refresh(force=True)

    def update(self, entries, chat):
        self.chat_entries = entries
        if chat and (chat["primary"] or self.team_chat is None):
            self.team_chat = chat
        self.chat = chat
        self.selected = chat["id"] if chat else None
        self.render()

    def direct_id(self, member):
        return uuid.uuid5(
            uuid.NAMESPACE_URL, f"presidential-link/{self.host}/{self.team_chat['id']}/{member['id']}"
        ).hex

    def render_sidebar(self, chat):
        current = chat["id"] if chat else None
        progress = {entry["id"]: entry for entry in self.chat_entries}
        if chat:
            progress[current] = chat_progress(chat["requests"], chat["quiet"])
        agent_status = {}
        for entry in progress.values():
            for identity, state in entry.get("agent_status", {}).items():
                previous = agent_status.get(identity, "")
                if PROGRESS_PRIORITY.get(state, 0) > PROGRESS_PRIORITY.get(previous, 0):
                    agent_status[identity] = state
        agents = []
        if team := self.team_chat:
            lead = next((member for member in team["members"] if member["id"] == team["lead"]), None)
            if lead:
                lead_state = agent_status.get(lead["id"]) or progress.get(team["id"], {}).get("status", "")
                agents.append((team["id"], team["title"], lead["device"], None, lead_state))
            agents.extend(
                (self.direct_id(member), member["name"], member["device"], member, agent_status.get(member["id"], ""))
                for member in team["members"]
                if member["id"] != team["lead"]
            )
        if self.agent_index != (agents, current):
            self.agents.clear()
            for identity, title, device, member, state in agents:
                subtitle = f"{device} · {state}" if state else device
                item = QListWidgetItem(f"{title}\n{subtitle}")
                item.setToolTip(f"{title} · {subtitle}")
                item.setData(USER_ROLE, (identity, member))
                self.agents.addItem(item)
                if identity == current:
                    self.agents.setCurrentItem(item)
            self.agent_index = (agents, current)
        direct_ids = {entry[0] for entry in agents}
        index = [
            (entry["id"], entry["title"], progress.get(entry["id"], {}).get("status", ""))
            for entry in self.chat_entries
            if entry["id"] not in direct_ids
        ]
        self.recent_label.setVisible(bool(index))
        self.chats.setVisible(bool(index))
        if self.chat_index != (index, current):
            self.chats.blockSignals(True)
            self.chats.clear()
            for identity, title, state in index:
                item = QListWidgetItem(f"{title}\n{state}" if state else title)
                item.setToolTip(f"{title} · {state}" if state else title)
                item.setData(USER_ROLE, identity)
                self.chats.addItem(item)
                if identity == current:
                    self.chats.setCurrentItem(item)
            self.chats.blockSignals(False)
            self.chat_index = (index, current)

    def open_agent(self, item):
        identity, member = item.data(USER_ROLE)
        if identity == self.selected or self.busy or self.host_state != "ready":
            return
        if member is None or any(entry["id"] == identity for entry in self.chat_entries):
            self.load_chat(identity)
        else:
            self.create_quick_chat(identity, member["name"], [member], member["id"])

    def quick_chat(self):
        if self.host_state != "ready" or self.busy:
            return
        if not self.team_chat:
            self.configure(new=True)
            return
        self.create_quick_chat(identifier(), "New chat", self.team_chat["members"], self.team_chat["lead"])

    def create_quick_chat(self, identity, title, members, lead):
        if self.host_state != "ready" or self.busy:
            return
        host = self.host
        device = self.devices[host]

        async def create():
            async with connection(device) as remote:
                return await remote.request(
                    "POST",
                    "/chats",
                    json={
                        "id": identity,
                        "title": title,
                        "members": members,
                        "lead": lead,
                    },
                )

        def opened(chat):
            if host != self.host:
                return
            self.save_draft()
            self.selected, self.chat = chat["id"], chat
            self.revision = None
            self.restore_draft()
            self.render()
            self.composer.setFocus()
            self.refresh(force=True)

        self.perform(create(), opened)

    def choose_mention(self):
        if not self.chat:
            return
        menu = QMenu(self)
        for member in self.chat["members"]:
            handle = member["handle"]
            action = menu.addAction(f"@{handle} · {member['name']}")
            action.triggered.connect(lambda checked=False, value=handle: self.insert_mention(value))
        menu.exec(self.mention_button.mapToGlobal(self.mention_button.rect().bottomLeft()))

    def insert_mention(self, handle):
        cursor = self.composer.textCursor()
        if self.composer.prefix():
            self.composer.insert_mention(f"@{handle}")
        else:
            cursor.insertText(("" if cursor.atBlockStart() else " ") + f"@{handle} ")
        self.composer.setFocus()

    def handoff_to_gemini(self):
        if not self.gemini_app:
            return
        draft = self.composer.toPlainText().strip()
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.gemini_app))):
            return self.window.notice("Could not open Gemini.")
        if draft:
            QApplication.clipboard().setText(draft)
            self.window.notice("Draft copied. Paste it into Gemini to send.")

    def edit_context(self):
        if not self.chat or self.busy or self.host_state != "ready":
            return
        host, identity, notes = self.host, self.chat["id"], self.chat.get("notes", "")
        dialog = SharedContextDialog(self, self.chat["title"], notes)
        saved = dialog.exec() == QDialog.DialogCode.Accepted
        updated = dialog.result_notes
        dialog.deleteLater()
        if not saved or not self.chat or host != self.host or identity != self.chat["id"]:
            return
        if self.chat.get("notes", "") != notes:
            self.show_notice("Someone updated this chat’s shared context. Reopen it to review the latest notes.")
            return
        if updated != notes:
            self.change("settings", {"notes": updated})

    def choose_model(self):
        if not self.chat or self.busy or self.host_state != "ready":
            return
        host, identity = self.host, self.chat["id"]

        async def load():
            async with connection(self.devices[host]) as client:
                return await client.request("GET", "/tools/codex/models")

        dialog = QDialog(self)
        dialog.setWindowTitle("Choose Codex model")
        dialog.resize(390, 180)
        layout = QVBoxLayout(dialog)
        status = label("Loading models from the chat host…", wrap=True)
        layout.addWidget(status)
        picker = QComboBox()
        picker.setAccessibleName("Codex model")
        picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        picker.setEnabled(False)
        layout.addWidget(picker)
        custom = QLineEdit()
        custom.setAccessibleName("Custom model ID")
        custom.setPlaceholderText("Enter model ID")
        custom.setMaxLength(128)
        custom.hide()
        layout.addWidget(custom)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        save = buttons.button(QDialogButtonBox.StandardButton.Save)
        save.setEnabled(False)
        layout.addWidget(buttons)
        selected = self.chat.get("model", "")
        closed = False

        def model_changed():
            manual = picker.currentData() is None
            custom.setVisible(manual)
            save.setEnabled(not manual or bool(custom.text().strip()))

        def apply():
            value = picker.currentData() if picker.currentData() is not None else custom.text().strip()
            try:
                codex_model(value)
            except ValueError as exc:
                status.setText(str(exc))
                return
            dialog.accept()

        def show(models, error=""):
            if closed:
                return
            status.setText(error or "Applies to future Codex requests in this chat.")
            picker.addItem("Host default", "")
            for item in models:
                picker.addItem(item["name"], item["id"])
            if selected and picker.findData(selected) < 0:
                picker.addItem(selected, selected)
            picker.addItem("Enter model ID…", None)
            picker.setCurrentIndex(picker.findData(selected))
            picker.setEnabled(True)
            model_changed()

        picker.currentIndexChanged.connect(model_changed)
        custom.textChanged.connect(model_changed)
        buttons.accepted.connect(apply)
        buttons.rejected.connect(dialog.reject)
        self.worker.submit(load(), show, lambda error: show([], str(error)))
        result = dialog.exec()
        closed = True
        if result and self.chat and host == self.host and identity == self.chat["id"]:
            value = picker.currentData() if picker.currentData() is not None else custom.text().strip()
            if value != selected:
                self.change("settings", {"model": value})
        dialog.deleteLater()

    def refresh(self, force=False):
        if (
            self.loading
            or self.busy
            or not self.host
            or self.window.closing
            or not (self.isVisible() or force)
        ):
            return
        host, selected, devices = self.host, self.selected, dict(self.devices)
        revision = self.changed
        self.loading = True

        async def load():
            async with connection(devices[host]) as client:
                info = await client.request("GET", "/info")
                if not info.get("team_chat"):
                    return info, None, None
                entries = await client.request("GET", "/chats")
                identity = selected or (entries[0]["id"] if entries else None)
                chat = await client.request("GET", f"/chats/{identity}") if identity else None
                return info, entries, await advance(client, chat, devices) if chat else None

        def success(result):
            self.loading = False
            if revision != self.changed or self.busy:
                QTimer.singleShot(0, self.refresh)
                return
            self.host_features, entries, chat = result
            if entries is None:
                self.host_state = "legacy"
                self.update([], None)
                return
            if self.host_state == "offline":
                self.show_notice()
            self.host_state = "ready"
            self.update(entries, chat)

        def failed(message):
            self.loading = False
            if revision == self.changed:
                self.host_state = "offline"
                if self.chat:
                    self.show_notice("Connection lost. Your draft stays here until the host reconnects.")
                    self.render()
                else:
                    self.show_empty()

        self.worker.submit(load(), success, failed)

    def perform(self, operation, success):
        self.busy = True
        self.show_notice()
        self.changed += 1
        navigation = (self.host_picker, self.agents, self.chats)
        for widget in navigation:
            widget.setEnabled(False)
        self.model_button.setEnabled(False)
        self.quiet.setEnabled(False)
        self.send_button.setEnabled(False)

        def done(result):
            self.busy = False
            for widget in navigation:
                widget.setEnabled(True)
            self.quiet.setEnabled(bool(self.chat) and self.host_state == "ready")
            self.model_button.setEnabled(self.host_state == "ready")
            self.update_recipient()
            success(result)

        def failed(message):
            self.busy = False
            for widget in navigation:
                widget.setEnabled(True)
            if self.chat:
                self.render()
            self.show_notice(message)

        self.worker.submit(operation, done, failed)

    def configure(self, checked=False, new=False):
        if self.busy or self.host_state != "ready":
            return
        host, chat, devices = self.host, self.chat, dict(self.devices)

        def open_dialog(inventories):
            if host != self.host:
                return
            if not inventories:
                self.show_notice("Connect a device and register an agent in Device teams.")
                return
            dialog = TeamDialog(self, inventories, chat or {}, new)
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
            if accepted:
                settings = dialog.settings
                title = dialog.title.text().strip()
            dialog.deleteLater()
            if not accepted:
                return

            async def save():
                async with connection(devices[host]) as client:
                    if chat and not new:
                        return await client.request(
                            "POST",
                            f"/chats/{chat['id']}/settings",
                            json={**settings, "title": title},
                        )
                    lead = next(m for m in settings["members"] if m["id"] == settings["lead"])
                    entries = await client.request("GET", "/chats")
                    primary = not entries
                    return await client.request(
                        "POST",
                        "/chats",
                        json={
                            **settings,
                            "primary": primary,
                            "id": identifier(),
                            "title": title or ("Team Lead" if primary else lead["name"]),
                        },
                    )

            def saved(value):
                if host == self.host:
                    switching = self.selected != value["id"]
                    if switching:
                        self.save_draft()
                    self.selected = value["id"]
                    self.chat = value
                    if switching:
                        self.revision = None
                        self.restore_draft()
                    self.render()
                    self.refresh(force=True)

            self.perform(save(), saved)

        self.perform(inventory(list(devices.values())), open_dialog)

    def change(self, action, data, callback=None):
        if self.busy or not self.host or not self.chat:
            return
        host, identity, devices = self.host, self.chat["id"], dict(self.devices)

        async def post():
            async with connection(devices[host]) as client:
                return await client.request("POST", f"/chats/{identity}/{action}", json=data)

        def updated(result):
            if host != self.host or identity != self.selected:
                return
            if action != "artifact":
                self.chat = result
                self.render()
            if callback:
                callback(result)

        self.perform(post(), updated)

    def send(self):
        if self.busy or self.host_state != "ready":
            return
        text = self.composer.toPlainText().strip()
        if not text:
            return
        if not self.chat:
            self.show_notice("Open Team settings to choose your lead and agents.")
            return
        if not self.send_button.isEnabled():
            return
        fingerprint = (self.chat["id"], text, self.reply_to)
        if not self.pending_id or self.pending_id[0] != fingerprint:
            self.pending_id = (fingerprint, identifier())

        def sent(result):
            if self.composer.toPlainText().strip() == text:
                self.composer.clear()
                self.clear_reply()
            self.pending_id = None
            if result["title"] == "New chat" and len(result["requests"]) == 1:
                self.change(
                    "settings", {"title": text.splitlines()[0][:48]}, lambda _: self.refresh(force=True)
                )
            else:
                self.refresh(force=True)

        self.change("send", {"id": self.pending_id[1], "text": text, "reply_to": self.reply_to}, sent)

    def clear_reply(self):
        self.reply_to = None
        self.reply_banner.hide()
        self.reply_preview.clear()
        self.reply_preview.setToolTip("")
        self.update_recipient()

    def save_draft(self):
        if self.host and self.selected:
            key = (self.host, self.selected)
            if self.chat and self.chat["id"] == self.selected:
                scroll = self.timeline.verticalScrollBar()
                self.scroll_positions[key] = None if scroll.value() >= scroll.maximum() - 25 else scroll.value()
            text = self.composer.toPlainText()
            if text or self.reply_to:
                self.drafts[key] = (text, self.reply_to, self.reply_preview.toolTip())
            else:
                self.drafts.pop(key, None)

    def restore_draft(self):
        text, self.reply_to, quote = self.drafts.get((self.host, self.selected), ("", None, ""))
        self.show_reply_preview(quote)
        self.composer.setPlainText(text)

    def show_reply_preview(self, quote):
        excerpt = " ".join(quote.split())
        self.reply_preview.setText("Replying to “" + excerpt[:80] + ("…" if len(excerpt) > 80 else "") + "”")
        self.reply_preview.setToolTip(quote)
        self.reply_banner.setVisible(bool(self.reply_to))

    def update_recipient(self):
        if not self.chat:
            return
        text = self.composer.toPlainText()
        author = None
        if self.reply_to:
            for request in self.chat["requests"]:
                room = request["room"] or {}
                event = next(
                    (entry for entry in room.get("events", []) if entry["id"] == self.reply_to), None
                )
                if event:
                    author = next(
                        (
                            participant["agent_id"]
                            for participant in room["participants"]
                            if participant["id"] == event["sender"]
                        ),
                        None,
                    )
                    break
        try:
            recipients = Chats.targets(self.chat, text, author)
        except ValueError:
            self.recipient.setText("Choose an agent or team from the @ suggestions.")
            self.send_button.setEnabled(False)
            return
        selected = [member for member in self.chat["members"] if member["id"] in recipients]
        names = [
            f"{member['name']} · {member['device']}" if len(selected) == 1 else member["name"]
            for member in selected
        ]
        self.recipient.setText("To " + ", ".join(names))
        self.send_button.setEnabled(bool(text.strip()) and self.host_state == "ready" and not self.busy)

    def show_notice(self, message=""):
        self.notice.setText(str(message))
        self.notice.setVisible(bool(message))

    def show_details(self, title, text):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(840, 580)
        layout = QVBoxLayout(dialog)
        body = QPlainTextEdit(text)
        body.setReadOnly(True)
        layout.addWidget(body, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()
        dialog.deleteLater()

    def show_latest_work(self):
        if self.chat and self.chat["requests"]:
            self.show_work(self.chat["requests"][-1])

    def open_activity(self, request):
        self.activity_request = (self.host, self.chat["id"], request["id"])
        self.activity_fetch = None
        self.activity_title.setText("Loading activity…")
        self.activity_output.clear()
        self.activity_panel.show()
        self.activity_timer.start(1500)
        self.refresh_activity()

    def close_activity(self):
        self.activity_timer.stop()
        self.activity_request = None
        self.activity_fetch = None
        self.activity_panel.hide()

    def selected_work(self):
        if self.chat and self.activity_request and self.activity_request[:2] == (self.host, self.chat["id"]):
            identity = self.activity_request[2]
            return next((request for request in self.chat["requests"] if request["id"] == identity), None)
        return None

    def show_selected_work(self):
        if request := self.selected_work():
            self.show_work(request)

    def refresh_activity(self):
        if self.activity_fetch or not self.isVisible():
            return
        request = self.selected_work()
        device = self.devices.get(self.host)
        if not request or not device:
            self.close_activity()
            return
        _, identity, run_id = self.activity_request
        marker = self.activity_fetch = object()

        async def load():
            async with connection(device) as remote:
                return await remote.request("POST", f"/chats/{identity}/work", json={"id": run_id})

        def loaded(work):
            if self.activity_fetch is not marker:
                return
            self.activity_fetch = None
            live = work["status"] in LIVE_REQUESTS
            self.activity_title.setText("Live activity" if live else "Recorded activity")
            text = format_work(work)
            if len(text) > 4500:
                text = "Earlier activity is available under Full log.\n\n" + text[-4500:]
            log = self.activity_output
            if text != log.toPlainText() and not log.textCursor().hasSelection():
                bar = log.verticalScrollBar()
                at_end = bar.value() >= bar.maximum() - 2
                position = bar.value()
                log.setPlainText(text)
                bar.setValue(bar.maximum() if at_end else position)
            elif text != log.toPlainText():
                return
            if not live:
                self.activity_timer.stop()

        def failed(message):
            if self.activity_fetch is marker:
                self.activity_fetch = None
                self.activity_title.setText(f"Activity unavailable · {message}")

        self.worker.submit(load(), loaded, failed)

    def show_work(self, request):
        device = self.devices.get(self.host)
        if not self.chat or not device:
            return
        if not self.host_features.get("work_log"):
            return self.show_details(
                "Request details", json.dumps(request["room"] or request["attention"], indent=2)
            )
        path = f"/chats/{self.chat['id']}/work"
        dialog = QDialog(self)
        dialog.setWindowTitle("Work log")
        dialog.resize(870, 610)
        layout = QVBoxLayout(dialog)
        summary = label("Loading agent activity…", wrap=True)
        log = QPlainTextEdit()
        log.setReadOnly(True)
        log.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        layout.addWidget(summary)
        layout.addWidget(log, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        timer = QTimer(dialog)
        active = False
        closed = False
        received = False

        def refresh():
            nonlocal active
            if active or closed:
                return
            active = True

            async def load():
                async with connection(device) as remote:
                    return await remote.request("POST", path, json={"id": request["id"]})

            def loaded(work):
                nonlocal active, received
                active = False
                if closed:
                    return
                live = work["status"] in LIVE_REQUESTS
                summary.setText(
                    "Live activity" if live else "Recorded activity"
                )
                text = format_work(work)
                if text != log.toPlainText():
                    if log.textCursor().hasSelection():
                        return
                    scroll = log.verticalScrollBar()
                    position = scroll.value()
                    at_end = received and position >= scroll.maximum() - 10
                    log.setPlainText(text)
                    scroll.setValue(scroll.maximum() if at_end else position)
                received = True
                if not live:
                    timer.stop()

            def failed(message):
                nonlocal active
                active = False
                if closed:
                    return
                if "404" in message:
                    summary.setText("This chat host needs an update to capture live tool activity.")
                    log.setPlainText(json.dumps(request["room"] or request["attention"], indent=2))
                    timer.stop()
                elif received:
                    summary.setText("Connection interrupted. Reconnecting…")
                else:
                    summary.setText(message)

            self.worker.submit(load(), loaded, failed)

        timer.timeout.connect(refresh)
        timer.start(1300)
        refresh()
        dialog.exec()
        closed = True
        timer.stop()
        dialog.deleteLater()

    def action_link(self, url):
        if not self.chat or url.scheme() != "link":
            return
        action, _, key = url.toString()[5:].partition(":")
        if self.busy and action not in {"work", "activity", "details"}:
            return
        requests = self.chat["requests"]
        if action in {"reply", "ask"}:
            match = next(
                ((event, room) for req in requests if (room := req["room"])
                 for event in room["events"] if event["id"] == key), None
            )
            if match:
                event, room = match
                attention = event.get("attention") or {}
                if action == "ask":
                    author = next(
                        (p["agent_id"] for p in room["participants"] if p["id"] == event["sender"]), None
                    )
                    if attention.get("kind") == "question" or not self.choose_teammate(author):
                        return
                self.reply_to = key
                quoted = attention["text"] if attention.get("kind") == "question" else event["text"]
                self.show_reply_preview(quoted[:250])
                self.update_recipient()
                self.composer.setFocus()
        elif action in {"work", "activity", "details"}:
            request = next((req for req in requests if req["id"] == key), None)
            if request is None:
                return
            if action == "work":
                self.show_work(request)
            elif action == "activity":
                if self.selected_work() is request:
                    self.close_activity()
                else:
                    self.open_activity(request)
            else:
                self.show_details(
                    "Request details", json.dumps(request["room"] or request["attention"], indent=2)
                )
        elif action == "diff":
            self.change(
                "artifact", {"id": key}, lambda result: self.show_details("Worktree diff", result["preview"])
            )
        elif action == "continue":
            self.change("continue", {"id": key})
        elif action == "retry":
            self.change("retry", {"id": identifier(), "step": key}, lambda _: self.refresh(force=True))
        elif action in {"allow", "deny", "skip"}:
            step = next((s for req in requests for s in req["attention"] if s["id"] == key), None)
            if step is None:
                return
            affected = step["affected"]
            data = {"step": key, "decision": action, "affected": [d["id"] for d in affected]}
            if action == "skip":
                impact = "\n".join("• " + item["text"] for item in affected)
                prompt = "Skip this step?" + (
                    "\n\nThese dependent steps will also be skipped:\n" + impact if impact else ""
                )
                if QMessageBox.question(self, "Skip this step", prompt) != QMessageBox.StandardButton.Yes:
                    return
            if action == "allow":
                data["run_id"] = identifier()
                if step["kind"] == "major":
                    prompt = f"{step['text']}\n\nWhy: {step['why']}\nImpact: {step['impact']}\nRollback: {step['rollback']}"
                    if (
                        QMessageBox.question(self, "Approve major change once", prompt)
                        != QMessageBox.StandardButton.Yes
                    ):
                        return
                    data["major_confirmed"] = True
            self.change("decision", data, lambda _: self.refresh(force=True))

    def choose_teammate(self, author):
        chat = self.chat
        identity = (self.host, chat["id"])
        choices = {
            f"@{m['handle']} · {m['name']} · {m['device']}": m["handle"]
            for m in chat["members"] if m["id"] != author
        }
        if not choices:
            return False
        teammate, accepted = QInputDialog.getItem(self, "Ask a teammate", "Send this result to", list(choices), editable=False)
        if not accepted or not self.chat or identity != (self.host, self.chat["id"]):
            return False
        cursor = self.composer.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        cursor.insertText(f"@{choices[teammate]} ")
        self.composer.setTextCursor(cursor)
        return True

    def step_card(self, step, member):
        who = " · ".join((member.get("name", "Agent"), member.get("device", "Device")))
        headings = {
            "offline": "Device or project unavailable",
            "sign_in": "Sign-in needed",
            "blocked": "Step blocked",
            "question": "Question for you",
            "edit": "Permission to edit",
            "major": "Major change approval",
        }
        parts = [f"<p><b>{headings[step['kind']]} · {markup(who)}</b><br>{markup(step['text'])}"]
        if step["kind"] in {"edit", "major"}:
            parts.append(
                f"<br>Project: {markup(member.get('project') or 'Choose a project in Team settings')}"
            )
        if step["kind"] == "major":
            parts.extend(
                f"<br>{name.capitalize()} · {markup(step[name])}" for name in ("why", "impact", "rollback")
            )
        if step["decision"]:
            words = {
                "allow": "Approved once",
                "deny": "Denied",
                "skip": "Skipped",
                "retry": "Retry requested",
                "reply": "Answered",
            }
            parts.append(f"<br><i>{words[step['decision']['decision']]}</i>")
        else:
            actions = [link("skip", step["id"], "Skip this step")]
            if step["kind"] in {"edit", "major"}:
                actions[:0] = [link("allow", step["id"], "Allow once"), link("deny", step["id"], "Deny")]
            if step["kind"] in {"offline", "sign_in", "blocked"}:
                actions.insert(0, link("retry", step["id"], "Retry"))
            if step["kind"] == "question":
                actions.insert(0, link("reply", step["id"], "Reply"))
            parts.append("<br>" + " · ".join(actions))
        parts.append("</p>")
        return transcript_card("".join(parts), "#eaf2e8" if not step["decision"] else "#f0f2ec")

    def render(self):
        chat = self.chat
        self.render_sidebar(chat)
        if not chat:
            self.show_empty()
            return
        if self.activity_request:
            if (request := self.selected_work()) is None:
                self.close_activity()
            elif request["status"] in LIVE_REQUESTS and not self.activity_timer.isActive():
                self.activity_timer.start(1500)
        self.heading.setText(chat["title"])
        ready = self.host_state == "ready" and not self.busy
        lead = next((member for member in chat["members"] if member["id"] == chat["lead"]), None)
        host_name = self.host_picker.currentText() or "Chat host"
        visible_name = lead["device"] if lead else host_name
        status = "Online" if self.host_state == "ready" else "Offline"
        self.host_label.setText(f"{visible_name} · Chat host {status.lower()}")
        self.host_label.setToolTip(f"{host_name} · {status}")
        self.host_label.show()
        self.latest_work.setVisible(bool(chat["requests"] and self.host_features.get("work_log")))
        self.recipient.show()
        self.model_button.setVisible(bool(self.host_features.get("codex_model_selection")))
        model = chat.get("model") or "Default"
        short_model = QFontMetrics(self.model_button.font()).elidedText(model, Qt.TextElideMode.ElideRight, 105)
        self.model_button.setText(f"Model: {short_model}")
        self.model_button.setToolTip(f"Codex model for future requests: {model}")
        self.model_button.setEnabled(ready)
        self.shared_context.setEnabled(ready and bool(self.host_features.get("chat_context")))
        self.update_recipient()
        self.quiet.show()
        self.composer_area.show()
        self.content.setCurrentIndex(1)
        self.new_chat.setEnabled(ready)
        self.team_settings.setEnabled(ready)
        self.quiet.blockSignals(True)
        self.quiet.setChecked(chat["quiet"])
        self.quiet.setEnabled(ready)
        self.quiet.blockSignals(False)
        profiles = {"@everyone": "All agents"}
        for member in chat["members"]:
            profiles.setdefault("@" + member["team_handle"], member["team"])
            profiles["@" + member["handle"]] = member["name"] + " · " + member["device"]
        self.composer.set_handles([f"{handle}    {profile}" for handle, profile in profiles.items()])
        sections, deferred = [], []
        pending = 0
        for request in chat["requests"]:
            members = {m["id"]: m for m in request["members"]}
            if not request["approved"]:
                sections.append(user_message(request["text"]))
            else:
                sections.append(
                    transcript_card(f"<b>Approved edit</b><br>{markup(request['text'])}", "#e3eee5")
                )
            room = request["room"] or {}
            roster = {p["id"]: p for p in room.get("participants", [])}
            for event in room.get("events", []):
                agent = roster.get(event["sender"])
                if event["kind"] == "message" and agent:
                    actions = [link("reply", event["id"], "Reply")]
                    if len(chat["members"]) > 1 and (event.get("attention") or {}).get("kind") != "question":
                        actions.append(link("ask", event["id"], "Ask teammate"))
                    sections.append(
                        "<p style='margin-top:10px;margin-bottom:14px'>" + f"<b>{markup(agent['name'])}</b> "
                        f"<small style='color:#56665d'>{markup(agent['device_name'])}</small><br>"
                        f"{markup(event['text'])}<br>{' · '.join(actions)}</p>"
                    )
                elif event["kind"] == "assignment" and agent:
                    recipients = [roster[p] for p in event.get("audience", []) if p in roster]
                    if recipients:
                        destination = ", ".join(f"{p['name']} · {p['device_name']}" for p in recipients)
                        section = (
                            f"<b>{markup(agent['name'])} → {markup(destination)}</b><br>"
                            f"{markup(event['text'])}"
                        )
                        sections.append(transcript_card(section, "#eef2ec"))
            for step in request["attention"]:
                card_html = self.step_card(step, members.get(step["agent_id"], {}))
                if not step["decision"]:
                    if not pending and not chat["quiet"]:
                        sections.append('<p><a name="attention"></a></p>')
                    pending += 1
                (deferred if chat["quiet"] and not step["decision"] else sections).append(card_html)
            state = STATUS.get(request["status"], request["status"].replace("_", " ").title())
            active = [roster[pid]["name"] for pid in room.get("active", {}) if pid in roster]
            if active:
                state += " · " + ", ".join(active)
            actions = [link("details", request["id"], "Request data")]
            if self.host_features.get("work_log"):
                actions.insert(0, link("activity", request["id"], "Activity"))
            if request["approved"] and request["status"] == "finished":
                actions.append(link("diff", request["id"], "Review diff"))
            elif request["status"] in {"turn_limit", "interrupted", "paused"} and not request["approved"]:
                actions.append(
                    link(
                        "continue",
                        request["id"],
                        "Continue with more turns" if request["status"] == "turn_limit" else "Resume",
                    )
                )
            sections.append(
                f"<p style='color:#56665d'><small>{markup(state)} · {room.get('turns', 0)}/"
                f"{room.get('max_turns', 1 if request['approved'] else 4)} turns · {' · '.join(actions)}"
                "</small></p>"
            )
        if deferred:
            sections += ['<p><a name="attention"></a><b>Needs you later</b></p>', *deferred]
        self.attention_button.setText(
            f"{'Needs you later' if chat['quiet'] else 'Needs attention'} · {pending}"
        )
        self.attention_button.setVisible(bool(pending))
        self.hint.setText(
            f"Do Not Disturb is on · {len(deferred)} deferred"
            if chat["quiet"]
            else "Enter sends · Shift+Enter adds a line"
        )
        self.hint.show()
        html = "".join(sections) or "<p>Ask your lead a question or type @ to choose another agent.</p>"
        if self.revision == html:
            return
        scroll = self.timeline.verticalScrollBar()
        if self.revision is None:
            previous = self.scroll_positions.get((self.host, chat["id"]))
            pinned = previous is None
        else:
            previous, pinned = scroll.value(), scroll.value() >= scroll.maximum() - 25
        self.revision = html
        self.timeline.setHtml(f"<body style='color:#202b25'>{html}</body>")
        scroll.setValue(scroll.maximum() if pinned else previous or 0)
