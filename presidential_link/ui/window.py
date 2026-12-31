from __future__ import annotations

import asyncio
import json
import platform
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path, PurePosixPath

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import (
    QDesktopServices,
    QGuiApplication,
    QImage,
    QKeySequence,
    QShortcut,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..client import Remote, Store, normalize_address, probe_certificate
from ..diagnostics import network_report, probe_endpoint
from ..hosting import ManagedHost
from ..leaderboard import IMPROVEMENTS
from ..paths import state_dir
from ..security import pretty_fingerprint
from ..system import snapshot
from .chat import ChatPanel
from .components import (
    Worker,
    button,
    card,
    clear_layout,
    format_bytes,
    label,
    row,
    table,
)
from .desktop_view import DesktopView
from .fullscreen import FullscreenDesktop
from .rooms import RoomsPanel
from .routes import RoutesDialog
from .teams import TeamsPanel
from .terminal_view import TerminalView


class Window(QMainWindow):
    def __init__(self, directory=None):
        super().__init__()
        self.directory = directory or state_dir()
        self.store = Store(self.directory)
        for transfer in self.store.data["transfers"]:
            if transfer.get("status") == "Transferring":
                transfer["status"] = "Interrupted"
        self.worker = Worker(self)
        self.worker.notification.connect(self.handle_event)
        self.remote = None
        self.active_id = None
        self.generation = 0
        self.connecting = False
        self.polling = False
        self.retry_count = 0
        self.closing = False
        self.terminal_id = None
        self.terminals = []
        self.early_output = {}
        self.frame_lock = threading.Lock()
        self.latest_frame = None
        self.frame_count = 0
        self.frames_started = time.monotonic()
        self.metrics_history = []
        self.device_status = {}
        self.jobs = {}
        self.remote_entries = []
        self.remote_path = "."
        self.local_path = Path.home() / "Downloads" if (Path.home() / "Downloads").exists() else Path.home()
        self.local_files_loaded = False
        self.managed_host = ManagedHost(self.directory)
        self.sync_remote = None
        self.sync_plan = None
        self.fullscreen_desktop = False
        self.remote_platform = None
        self.setWindowTitle("Presidential Link")
        self.resize(1380, 900)
        self.setMinimumSize(1050, 720)
        self.build()
        self.refresh_devices()
        self.refresh_projects()
        self.refresh_transfers()
        self.refresh_activity()
        self.frame_timer = QTimer(self)
        self.frame_timer.timeout.connect(self.draw_frame)
        self.frame_timer.start(33)
        self.host_timer = QTimer(self)
        self.host_timer.timeout.connect(self.refresh_host_output)
        self.host_timer.start(2000)
        self.refresh_host_output()
        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self.poll_devices)
        self.poll_timer.start(15000)
        self.poll_devices()
        QShortcut(QKeySequence("Ctrl+K"), self, activated=self.command_palette)
        QShortcut(QKeySequence("Ctrl+1"), self, activated=lambda: self.navigate(0))
        QShortcut(QKeySequence("Ctrl+2"), self, activated=lambda: self.navigate(1))
        QShortcut(QKeySequence("F11"), self, activated=self.toggle_fullscreen)
        self.statusBar().showMessage(
            "Ready" if self.store.data["devices"] else "Ready · pair a device to begin"
        )

    def build(self):
        root = QWidget()
        self.setCentralWidget(root)
        layout = QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.sidebar = QWidget()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(220)
        side = QVBoxLayout(self.sidebar)
        side.setContentsMargins(18, 28, 18, 22)
        side.setSpacing(8)
        side.addWidget(label("P / L", "brand"))
        side.addWidget(label("PRESIDENTIAL LINK", "eyebrow"))
        side.addSpacing(36)
        side.addWidget(label("YOUR WORKSPACE", "eyebrow"))
        self.navigation = []
        for index, title in enumerate(
            [
                "◫   Devices",
                "⌘   Workspace",
                "⇄   Files",
                "↓   Transfers",
                "◇   Collaboration",
                "◷   Activity",
                "⚙   Host settings",
            ]
        ):
            item = button(title, lambda checked=False, i=index: self.navigate(i))
            item.setObjectName("nav")
            item.setCheckable(True)
            side.addWidget(item)
            self.navigation.append(item)
        side.addStretch()
        side.addWidget(label("PERSONAL EDITION", "eyebrow"))
        side.addWidget(label("Your computers.\nOne place to work.", "muted", True))
        side.addSpacing(16)
        side.addWidget(button("Command palette  ⌘K", self.command_palette))
        side.addWidget(label(f"v{__version__} · personal alpha", "muted"))
        layout.addWidget(self.sidebar)
        self.workspace_layout = content = QVBoxLayout()
        content.setContentsMargins(30, 22, 30, 16)
        content.setSpacing(18)
        self.breadcrumb = label("PERSONAL WORKSPACE  /  DEVICES", "eyebrow")
        self.connection_label = label("No device connected", "muted")
        content.addLayout(row(self.breadcrumb, self.connection_label))
        self.desktop_connection = QWidget()
        connection = QHBoxLayout(self.desktop_connection)
        connection.setContentsMargins(0, 0, 0, 0)
        self.device_picker = QComboBox()
        self.device_picker.setMinimumWidth(250)
        connection.addWidget(self.device_picker)
        self.connect_button = button("Connect", self.connect_selected, True)
        connection.addWidget(self.connect_button)
        connection.addWidget(button("Disconnect", self.disconnect_device))
        connection.addStretch()
        self.latency_label = label("RTT  —", "muted")
        connection.addWidget(self.latency_label)
        connection.addWidget(button("Network routes", self.network_routes))
        connection.addWidget(button("+ Pair device", self.pair_dialog))
        content.addWidget(self.desktop_connection)
        self.pages = QStackedWidget()
        for builder in [
            self.devices_page,
            self.workspace_page,
            self.files_page,
            self.transfers_page,
            self.collaboration_page,
            self.activity_page,
            self.settings_page,
        ]:
            self.pages.addWidget(builder())
        content.addWidget(self.pages, 1)
        layout.addLayout(content, 1)
        self.navigate(0)

    def page(self, title, subtitle):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(16)
        layout.addWidget(label(title, "title"))
        layout.addWidget(label(subtitle, "subtitle", True))
        return widget, layout

    def devices_page(self):
        page, layout = self.page(
            "Your desk, wherever you are.", "Move between machines. Keep your work where it runs best."
        )
        hero, hero_layout = card()
        hero.setObjectName("hero")
        hero_layout.addWidget(label("BUILT AROUND YOUR WORKFLOW", "eyebrow"))
        hero_layout.addWidget(label("A light laptop. A powerful workspace.", "section"))
        hero_layout.addWidget(
            label(
                "Mac mini for everyday development. RTX workstation for specialist tasks.\nControl either from your MacBook—and change those roles whenever you like.",
                "muted",
                True,
            )
        )
        self.hero_pair = button("Pair a device", self.pair_dialog, True)
        hero_layout.addLayout(
            row(
                self.hero_pair,
                button("Set up this computer as a host", lambda: self.navigate(6)),
                button("Device acceptance checks", self.device_checks),
                stretch=True,
            )
        )
        layout.addWidget(hero)
        layout.addWidget(label("YOUR COMPUTERS", "eyebrow"))
        self.device_grid = QGridLayout()
        self.device_grid.setSpacing(14)
        layout.addLayout(self.device_grid)
        local, local_layout = card()
        local_layout.addLayout(row(label("This computer", "section"), label(platform.node(), "muted")))
        self.local_metrics = label("Reading local resource usage…", "muted", True)
        local_layout.addWidget(self.local_metrics)
        local_layout.addWidget(
            label("This computer runs the controller. Remote hosts must be paired separately.", "muted", True)
        )
        layout.addWidget(local)
        layout.addStretch()
        return page

    def workspace_page(self):
        page, layout = self.page(
            "Pick up where you left off.",
            "Desktop, terminal, and development previews on the selected device.",
        )
        self.project_picker = QComboBox()
        self.project_picker.currentIndexChanged.connect(self.choose_project)
        self.project_path = QLineEdit(".")
        self.project_path.setPlaceholderText("Project folder relative to the host's shared root")
        self.project_path.setToolTip("Paths are relative to the shared folder shown after connecting")
        layout.addLayout(
            row(
                self.project_picker,
                self.project_path,
                button("Save project", self.save_project),
                button("Open preview", self.open_preview),
                button("Detect ports", self.detect_previews),
            )
        )
        self.tabs = QTabWidget()
        desktop = QWidget()
        desk = QVBoxLayout(desktop)
        desk.setContentsMargins(10, 10, 10, 10)
        self.display_picker = QComboBox()
        self.display_picker.addItem("Display 1", 1)
        self.quality_picker = QComboBox()
        for name, data in [
            ("Balanced · 1080p / 30", (1920, 30)),
            ("Text · up to 2560 px wide / 15 fps", (2560, 15)),
            ("Retina · up to 3840 px wide / 15 fps", (3840, 15)),
            ("Low bandwidth · 720p / 15", (1280, 15)),
        ]:
            self.quality_picker.addItem(name, data)
        self.stream_button = button("Start stream", self.start_stream, True)
        self.control_button = button("Enable control", self.toggle_control)
        self.control_button.setCheckable(True)
        self.control_button.setEnabled(False)
        desk.addLayout(
            row(
                self.display_picker,
                self.quality_picker,
                self.stream_button,
                self.control_button,
                button("Stop", self.stop_stream),
                button("Fullscreen", self.toggle_fullscreen),
            )
        )
        desk.addLayout(
            row(
                button("Send clipboard text", self.push_clipboard),
                button("Get clipboard text", self.pull_clipboard),
                label("Clipboard sync is explicit", "muted"),
                stretch=True,
            )
        )
        self.desktop = DesktopView()
        self.desktop.input.connect(self.send_input)
        self.desktop.control_changed.connect(self.control_changed)
        desk.addWidget(self.desktop, 1)
        self.stream_stats = label(
            "Software encoding · no audio · Ctrl+Esc releases control · F11 exits fullscreen", "muted", True
        )
        desk.addWidget(self.stream_stats)
        self.tabs.addTab(desktop, "Desktop")
        terminal = QWidget()
        term = QVBoxLayout(terminal)
        term.setContentsMargins(10, 10, 10, 10)
        self.session_picker = QComboBox()
        self.session_picker.setMinimumWidth(230)
        self.provider_picker = QComboBox()
        for title, key in [
            ("Codex", "codex"),
            ("Gemini CLI", "gemini"),
            ("Antigravity CLI", "antigravity"),
            ("Claude Code", "claude"),
        ]:
            self.provider_picker.addItem(title, key)
        term.addLayout(
            row(
                self.session_picker,
                button("Resume", self.attach_terminal),
                button("New shell", self.new_terminal),
                self.provider_picker,
                button(
                    "Launch tool",
                    lambda: self.new_terminal(provider=self.provider_picker.currentData()),
                    True,
                ),
                button("End terminal", self.close_terminal),
            )
        )
        self.terminal = TerminalView()
        self.terminal.input.connect(self.terminal_input)
        self.terminal.resized.connect(self.terminal_resize)
        term.addWidget(self.terminal, 1)
        term.addWidget(
            label(
                "Tools run on the host with their existing accounts and permission prompts. Desktop installation does not guarantee a CLI is installed.",
                "muted",
                True,
            )
        )
        self.tabs.addTab(terminal, "Terminal and coding tools")
        monitor = QWidget()
        mon = QVBoxLayout(monitor)
        self.monitor_summary = label("Connect a device to see live resource usage.", "muted", True)
        mon.addWidget(self.monitor_summary)
        self.process_table = table(["Process", "PID", "Memory"])
        mon.addWidget(self.process_table)
        self.tabs.addTab(monitor, "Monitor")
        layout.addWidget(self.tabs, 1)
        self.root_label = label("Shared root: not connected", "muted")
        layout.addWidget(self.root_label)
        return page

    def files_page(self):
        page, layout = self.page(
            "A shorter distance between files.",
            "Transfer files and folders directly. Completed files are verified with SHA-256.",
        )
        split = QSplitter(Qt.Orientation.Horizontal)
        local = QWidget()
        local_layout = QVBoxLayout(local)
        local_layout.setContentsMargins(0, 0, 8, 0)
        local_layout.addWidget(label("THIS COMPUTER", "eyebrow"))
        self.local_address = QLineEdit(str(self.local_path))
        self.local_address.returnPressed.connect(self.local_go)
        local_layout.addLayout(
            row(self.local_address, button("Browse", self.browse_local), button("↑", self.local_up))
        )
        self.local_table = table(["Name", "Size", "Kind"], files=True)
        self.local_table.setDragEnabled(True)
        self.local_table.cellDoubleClicked.connect(self.local_open)
        local_layout.addWidget(self.local_table)
        local_layout.addWidget(button("Send selected →", self.upload_selected, True))
        remote = QWidget()
        remote_layout = QVBoxLayout(remote)
        remote_layout.setContentsMargins(8, 0, 0, 0)
        remote_layout.addWidget(label("REMOTE COMPUTER", "eyebrow"))
        self.remote_address = QLineEdit(".")
        self.remote_address.returnPressed.connect(lambda: self.refresh_remote(self.remote_address.text()))
        remote_layout.addLayout(
            row(
                self.remote_address,
                button("Refresh", lambda: self.refresh_remote()),
                button("↑", self.remote_up),
            )
        )
        self.remote_table = table(["Name", "Size", "Kind"], files=True)
        self.remote_table.setAcceptDrops(True)
        self.remote_table.setDragDropMode(self.remote_table.DragDropMode.DropOnly)
        self.remote_table.files_dropped.connect(self.upload_dropped)
        self.remote_table.cellDoubleClicked.connect(self.remote_open)
        remote_layout.addWidget(self.remote_table)
        remote_layout.addLayout(
            row(
                button("← Receive selected", self.download_selected, True),
                button("New folder", self.new_folder),
            )
        )
        split.addWidget(local)
        split.addWidget(remote)
        layout.addWidget(split, 1)
        layout.addWidget(
            label(
                "Folder transfers preserve relative paths. Retrying a cancelled transfer resumes verified file checkpoints; existing files are protected.",
                "muted",
                True,
            )
        )
        return page

    def transfers_page(self):
        page, layout = self.page(
            "Every file, accounted for.", "Transfers run in the background while you keep working."
        )
        self.transfer_table = table(["File / folder", "Direction", "Device", "Progress", "Status"])
        self.transfer_limit = QSpinBox()
        self.transfer_limit.setRange(0, 102400)
        self.transfer_limit.setSuffix(" KiB/s · 0 = uncapped")
        self.transfer_limit.setValue(self.store.data.get("transfer_kib", 0))
        self.transfer_limit.valueChanged.connect(self.set_transfer_limit)
        layout.addLayout(row(label("Combined upload/download pacing", "muted"), self.transfer_limit))
        layout.addWidget(self.transfer_table, 1)
        layout.addLayout(
            row(
                button("Cancel selected", self.cancel_transfer),
                button("Retry selected", self.retry_transfer),
                button("Clear completed", self.clear_transfers),
                stretch=True,
            )
        )
        return page

    def collaboration_page(self):
        page = QWidget()
        self.collaboration_layout = layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 4, 0, 0)
        self.collab_tabs = QTabWidget()
        self.collab_tabs.setObjectName("collaborationTabs")
        self.chat_panel = ChatPanel(self)
        self.collab_tabs.addTab(self.chat_panel, "Agent chat")
        self.rooms_panel = RoomsPanel(self)
        self.collab_tabs.addTab(self.rooms_panel, "Advanced")
        self.teams_panel = TeamsPanel(self)
        self.collab_tabs.addTab(self.teams_panel, "Device teams")
        git_page = QWidget()
        git_layout = QVBoxLayout(git_page)
        git_layout.addWidget(
            label(
                "Uses the project folder selected in Workspace. No automatic commits, pushes, or merges.",
                "muted",
                True,
            )
        )
        git_layout.addLayout(
            row(
                button("Inspect project", self.inspect_workspace, True),
                button("Create worktree", self.create_worktree),
                button("Write handoff", self.write_handoff),
                button("Tools diagnostics", self.tools_doctor),
                stretch=True,
            )
        )
        git_layout.addWidget(button("Compare mapped clones", self.compare_clones))
        self.workspace_output = QPlainTextEdit()
        self.workspace_output.setReadOnly(True)
        self.workspace_output.setPlaceholderText(
            "Inspect a project to see its branch, working tree, linked worktrees, and available coding tools."
        )
        git_layout.addWidget(self.workspace_output, 1)
        self.collab_tabs.addTab(git_page, "Branches and handoffs")
        skills_page = QWidget()
        skills = QVBoxLayout(skills_page)
        skills.addWidget(
            label(
                "Source: the connected device's selected project → .agents/skills.\nCopy portable project skills to another paired host, or create a Claude-compatible copy on this host.",
                "muted",
                True,
            )
        )
        self.sync_device = QComboBox()
        self.sync_project = QLineEdit(".")
        self.sync_project.setPlaceholderText("Destination project relative to its shared root")
        skills.addLayout(row(self.sync_device, self.sync_project))
        self.sync_claude = QCheckBox("Also create .claude/skills compatibility copies")
        skills.addWidget(self.sync_claude)
        skills.addLayout(
            row(
                button("Preview skill sync", self.preview_skills, True),
                button("Apply reviewed changes", self.apply_skills),
                button("Check dependencies", self.check_skills),
                stretch=True,
            )
        )
        self.skills_table = table(["Destination file", "Action", "SHA-256"])
        skills.addWidget(self.skills_table, 1)
        skills.addWidget(
            label(
                "Conflicts are skipped. Credentials, provider settings, hooks, and chat histories are never part of the skill bundle. Skill contents may still contain tool-specific instructions; review portability before syncing.",
                "muted",
                True,
            )
        )
        self.collab_tabs.addTab(skills_page, "Skill sync")
        self.collab_tabs.addTab(self.leaderboard_page(), "Leaderboard")
        self.collab_tabs.currentChanged.connect(self.update_connection_controls)
        layout.addWidget(self.collab_tabs, 1)
        return page

    def leaderboard_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(label("Personal-use priorities · Plus plan", "section"))
        layout.addWidget(
            label(
                "Implementation effort is relative Codex usage while building. During-use estimates describe model work afterward. Neither is a quota or dollar guarantee. UI polish and public release are out of scope.",
                "muted",
                True,
            )
        )
        ranking = table(["Rank", "Improvement", "Codex to implement", "Codex during use", "Status"])
        ranking.setRowCount(len(IMPROVEMENTS))
        for index, (name, effort, usage, status, detail) in enumerate(IMPROVEMENTS):
            for column, value in enumerate([str(index + 1), name, effort, usage, status]):
                item = QTableWidgetItem(value)
                item.setToolTip(value + "\n" + detail)
                ranking.setItem(index, column, item)
        ranking.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for column, width in enumerate([48, 265, 165, 255, 300]):
            ranking.setColumnWidth(column, width)
        layout.addWidget(ranking, 1)
        layout.addWidget(
            label(
                "The app does not read your account's remaining quota. Use the provider's usage dashboard or Codex /status. New tasks default to one concurrent contribution; other rooms and manual sessions can still run independently.",
                "muted",
                True,
            )
        )
        layout.addWidget(
            button(
                "Open Codex usage dashboard",
                lambda: QDesktopServices.openUrl(QUrl("https://chatgpt.com/codex/settings/usage")),
            )
        )
        return page

    def activity_page(self):
        page, layout = self.page(
            "A little context for next time.",
            "Connection events, transfers, and workspace actions recorded on this controller.",
        )
        self.activity_table = table(["Time", "Activity"])
        layout.addWidget(self.activity_table, 1)
        return page

    def settings_page(self):
        page, layout = self.page(
            "Make this computer available.", "Run a host agent here, then pair it from your other computer."
        )
        settings, form_layout = card()
        form = QFormLayout()
        saved = self.store.data.get("host_settings", {})
        self.host_name = QLineEdit(saved.get("name", platform.node()))
        self.host_listen = QLineEdit(saved.get("listen", "127.0.0.1"))
        self.host_listen.setPlaceholderText("This computer's Tailscale or LAN IP")
        self.host_port = QSpinBox()
        self.host_port.setRange(1024, 65535)
        self.host_port.setValue(saved.get("port", 9417))
        self.host_root = QLineEdit(saved.get("root", str(Path.home())))
        self.host_extra = QLineEdit(saved.get("extra_listen", ""))
        self.host_extra.setPlaceholderText("Optional ZeroTier IP; comma-separated for multiple interfaces")
        self.keep_host = QCheckBox("Keep this user-started host running when the controller closes")
        self.keep_host.setChecked(saved.get("keep_running", False))
        form.addRow("Device name", self.host_name)
        form.addRow("Bind address", self.host_listen)
        form.addRow("Additional bind IPs", self.host_extra)
        form.addRow("Port", self.host_port)
        form.addRow("Shared root", self.host_root)
        form.addRow(self.keep_host)
        form_layout.addLayout(form)
        form_layout.addLayout(
            row(
                button("Start host & pairing", self.start_host, True),
                button("Stop host", self.stop_host),
                button("Restart & renew pairing", self.restart_host),
                button("Screen Recording permission", lambda: self.open_permissions("Privacy_ScreenCapture")),
                button("Accessibility permission", lambda: self.open_permissions("Privacy_Accessibility")),
                stretch=True,
            )
        )
        form_layout.addWidget(
            label(
                "127.0.0.1 allows local testing only. For access from other devices, bind to this computer's Tailscale IP or a LAN interface. Remote control and terminals act with your user account's permissions.",
                "muted",
                True,
            )
        )
        layout.addWidget(settings)
        layout.addLayout(
            row(
                button("Connection diagnostics", self.connection_diagnostics),
                button("Use local Tailscale IP", self.use_tailscale_ip),
                stretch=True,
            )
        )
        self.host_log = QPlainTextEdit()
        self.host_log.setReadOnly(True)
        self.host_log.setMaximumBlockCount(500)
        self.host_log.setPlaceholderText(
            "The host certificate fingerprint and one-use pairing code appear here when the agent starts."
        )
        layout.addWidget(self.host_log, 1)
        layout.addLayout(
            row(
                button("Edit selected device role", self.edit_device),
                button("Forget selected device", self.forget_device),
                button("Trusted controllers on host", self.trusted_controllers),
                stretch=True,
            )
        )
        layout.addWidget(
            label(
                "Personal alpha: local credentials are stored in a user-restricted file. Startup services, audio, hardware encoding, secure-desktop control, and automatic Git synchronization are not included yet.",
                "warning",
                True,
            )
        )
        return page

    def navigate(self, index):
        if index == 4 and self.pages.currentIndex() != 4:
            self.collab_tabs.setCurrentWidget(self.chat_panel)
        self.pages.setCurrentIndex(index)
        self.update_connection_controls()
        names = ["DEVICES", "WORKSPACE", "FILES", "TRANSFERS", "COLLABORATION", "ACTIVITY", "HOST & SETTINGS"]
        self.breadcrumb.setText("PERSONAL WORKSPACE  /  " + names[index])
        for i, item in enumerate(self.navigation):
            item.setChecked(index == i)
        if index == 2:
            if not self.local_files_loaded:
                self.refresh_local()
            if self.remote and self.remote.connected:
                self.refresh_remote()

    def update_connection_controls(self):
        agent_chat = self.pages.currentIndex() == 4 and self.collab_tabs.currentWidget() is self.chat_panel
        self.sidebar.setVisible(not agent_chat)
        self.breadcrumb.setVisible(not agent_chat)
        self.collab_tabs.tabBar().setVisible(not agent_chat)
        margins = (0, 0, 0, 0) if agent_chat else (30, 22, 30, 16)
        self.workspace_layout.setContentsMargins(*margins)
        self.collaboration_layout.setContentsMargins(0, 0 if agent_chat else 4, 0, 0)
        self.desktop_connection.setVisible(not agent_chat)
        self.connection_label.setVisible(not agent_chat)
        if agent_chat:
            self.chat_panel.refresh(force=True)

    def notice(self, message):
        self.statusBar().showMessage(str(message), 15000)

    def error(self, message):
        self.notice(message)
        QMessageBox.warning(self, "Presidential Link", str(message))

    def record(self, message):
        self.store.activity(message)
        self.refresh_activity()

    def require_remote(self):
        if not self.remote or not self.remote.connected:
            self.error("Connect to a paired device first.")
            return False
        return True

    def refresh_devices(self):
        self.chat_panel.refresh_devices()
        self.rooms_panel.refresh_devices()
        self.teams_panel.refresh_devices()
        devices = self.store.data["devices"]
        choices = [(device.get("label") or device["name"], device["id"]) for device in devices]
        for picker, items in (
            (self.device_picker, [("Choose a paired device", None), *choices]),
            (self.sync_device, choices),
        ):
            current = [(picker.itemText(i), picker.itemData(i)) for i in range(picker.count())]
            if current == items:
                continue
            selected = picker.currentData()
            picker.clear()
            for title, identity in items:
                picker.addItem(title, identity)
            picker.setCurrentIndex(max(0, picker.findData(selected)))
        clear_layout(self.device_grid)
        self.hero_pair.setText("Pair another device" if devices else "Pair your first device")
        paired_addresses = {d["address"] for d in devices}
        entries = (
            [
                {
                    "name": self.store.data.get("controller_label", "This computer"),
                    "role": "Local controller",
                    "local": True,
                }
            ]
            + devices
            + [d for d in self.store.data.get("pending_devices", []) if d["address"] not in paired_addresses]
        )
        for i, device in enumerate(entries):
            item, box = card()
            status = self.device_status.get(device.get("id"))
            box.addWidget(label("◫", "metric"))
            box.addWidget(label(device.get("label") or device["name"], "section"))
            box.addWidget(label(device.get("role", "Personal computer"), "muted", True))
            box.addWidget(
                label(
                    "●  This computer"
                    if device.get("local")
                    else "●  Online"
                    if status
                    else "○  Unreachable"
                    if device.get("id")
                    else "○  Host setup / pairing pending",
                    "pill" if status else "muted",
                )
            )
            if status:
                box.addWidget(
                    label(f"CPU {status['cpu']:.0f}%   ·   Memory {status['memory_percent']:.0f}%", "muted")
                )
            else:
                box.addWidget(
                    label(
                        "No self-pairing needed"
                        if device.get("local")
                        else device.get("address", "Host address needed"),
                        "muted",
                        True,
                    )
                )
            if device.get("local"):
                box.addWidget(button("Host settings →", lambda: self.navigate(6)))
            elif device.get("id"):
                box.addWidget(
                    button(
                        "Open workspace →",
                        lambda checked=False, identity=device["id"]: self.connect_device(identity),
                        True,
                    )
                )
            else:
                box.addWidget(button("Pair device →", self.pair_dialog))
            self.device_grid.addWidget(item, i // 3, i % 3)

    def poll_devices(self):
        if self.polling or self.closing:
            return
        self.polling = True
        devices = [dict(device) for device in self.store.data["devices"]]

        async def poll():
            local = await asyncio.to_thread(snapshot, Path.home())
            statuses = {}

            async def one(device):
                client = Remote(device)
                try:
                    statuses[device["id"]] = await client.request("GET", "/metrics")
                except Exception:
                    pass
                finally:
                    await client.close()

            await asyncio.gather(*(one(device) for device in devices))
            return local, statuses

        def done(result):
            self.polling = False
            local, self.device_status = result
            self.local_metrics.setText(
                f"{local['platform']} {local['machine']}  ·  CPU {local['cpu']:.0f}%  ·  Memory {format_bytes(local['memory_used'])} / {format_bytes(local['memory_total'])}  ·  {format_bytes(local['disk_free'])} free"
            )
            self.refresh_devices()

        def failed(message):
            self.polling = False
            self.notice(message)

        self.worker.submit(poll(), done, failed)

    def pair_dialog(self, checked=False):
        dialog = QDialog(self)
        dialog.setWindowTitle("Pair a trusted computer")
        dialog.setMinimumWidth(540)
        layout = QVBoxLayout(dialog)
        layout.addWidget(
            label(
                "Start the agent on the other computer.\nWe will compare its certificate before sending your pairing code.",
                "muted",
                True,
            )
        )
        form = QFormLayout()
        pending = self.store.data.get("pending_devices", [])
        candidate = pending[0] if pending else {}
        address, code, role = (
            QLineEdit(candidate.get("address", "")),
            QLineEdit(),
            QLineEdit(candidate.get("role", "")),
        )
        address.setPlaceholderText("100.x.y.z:9417 or computer-name:9417")
        code.setEchoMode(QLineEdit.EchoMode.Password)
        role.setPlaceholderText("Main development host / specialist tasks / controller")
        form.addRow("Agent address", address)
        form.addRow("One-use pairing code", code)
        form.addRow("Role (editable later)", role)
        layout.addLayout(form)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            endpoint = normalize_address(address.text())
            if not code.text().strip():
                raise ValueError("Enter the one-use pairing code")
        except ValueError as exc:
            return self.error(str(exc))
        self.notice("Reading host certificate…")

        def probed(fingerprint):
            answer = QMessageBox.question(
                self,
                "Compare certificate fingerprints",
                f"Address: {endpoint}\n\nSHA-256:\n{pretty_fingerprint(fingerprint)}\n\nDoes this exactly match the fingerprint displayed by the host agent?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            client = Remote({"address": endpoint, "fingerprint": fingerprint})

            async def pair():
                try:
                    return await client.pair(code.text().strip())
                finally:
                    await client.close()

            def paired(device):
                device["role"] = role.text().strip() or "Personal computer"
                self.store.data["pending_devices"] = [
                    item
                    for item in self.store.data.get("pending_devices", [])
                    if normalize_address(item["address"]) != endpoint
                ]
                self.store.add_device(device)
                self.refresh_devices()
                self.record(f"Paired {device['name']}")
                self.connect_device(device["id"])

            self.worker.submit(pair(), paired, self.error)

        self.worker.submit(probe_certificate(endpoint), probed, self.error)

    def network_routes(self):
        device = self.store.device(self.device_picker.currentData() or self.active_id)
        if not device:
            return self.error("Select a paired device first")
        RoutesDialog(self, device).exec()

    def connect_selected(self):
        identity = self.device_picker.currentData()
        if identity:
            self.connect_device(identity)
        else:
            self.pair_dialog()

    def connect_device(self, identity, retry=False):
        if self.connecting or self.closing:
            return
        if self.remote and self.remote.connected and self.active_id == identity and not retry:
            self.navigate(1)
            return
        device = self.store.device(identity)
        if not device:
            return
        if any(not future.done() for future in self.jobs.values()):
            self.error("Finish or cancel active transfers before switching connections.")
            return
        self.connecting = True
        self.generation += 1
        generation = self.generation
        self.active_id = identity
        self.connection_label.setText("Connecting…")
        self.connect_button.setEnabled(False)
        self.desktop.set_control(False)
        self.control_button.setChecked(False)
        self.control_button.setEnabled(False)
        self.terminal_id = None
        self.terminal.reset()
        self.latency_label.setText("RTT  —")
        if not retry:
            self.project_path.setText(".")
            self.remote_path = "."
            self.remote_entries = []
            self.remote_table.setRowCount(0)
        with self.frame_lock:
            self.latest_frame = None
        self.desktop.image = QImage()
        self.desktop.update()

        def notify(kind, value):
            if generation != self.generation:
                return
            if kind == "frame":
                with self.frame_lock:
                    self.latest_frame = value
            else:
                self.worker.notification.emit(kind, (generation, value))

        old = self.remote
        client = Remote(device, notify)
        client.bandwidth.kib_per_second = self.store.data.get("transfer_kib", 0)
        self.remote = client

        async def connect():
            if old:
                await old.close()
            try:
                return await client.connect()
            except BaseException:
                await client.close()
                raise

        def connected(info):
            self.connecting = False
            self.retry_count = 0
            self.remote_platform = info.get("capabilities", {}).get("platform")
            self.connect_button.setEnabled(True)
            self.device_picker.setCurrentIndex(self.device_picker.findData(identity))
            self.connection_label.setText("●  " + info["name"])
            self.root_label.setText("Shared root: " + info["root"])
            self.refresh_projects()
            self.refresh_sessions()
            self.record("Connected to " + info["name"])
            if not retry:
                self.navigate(1)
            self.notice("Connected. Files and terminals are ready; screen streaming starts on request.")

        def failed(message):
            self.connecting = False
            self.connect_button.setEnabled(True)
            self.connection_label.setText("○  Connection unavailable")
            if retry:
                self.retry_count += 1
                if self.retry_count <= 5:
                    QTimer.singleShot(
                        min(30000, 2000 * 2**self.retry_count),
                        lambda: self.connect_device(identity, True) if self.active_id == identity else None,
                    )
                self.notice("Reconnect failed: " + message)
            else:
                self.error(message)

        self.worker.submit(connect(), connected, failed)

    def disconnect_device(self):
        if self.connecting:
            return self.notice("Wait for the current connection attempt to finish")
        self.desktop.set_control(False)
        self.generation += 1
        self.active_id = None
        old, self.remote = self.remote, None
        for identity, future in self.jobs.items():
            if not future.done():
                future.cancel()
                for item in self.store.data["transfers"]:
                    if item["id"] == identity:
                        item["status"] = "Interrupted"
        self.store.save()
        self.refresh_transfers()
        self.control_button.setEnabled(False)
        self.connection_label.setText("No device connected")
        self.latency_label.setText("RTT  —")
        self.root_label.setText("Shared root: not connected")
        self.desktop.image = QImage()
        self.desktop.update()
        self.terminal_id = None
        self.terminal.reset("[Disconnected; terminal sessions remain on the host]\r\n")
        if old:
            self.worker.submit(old.close(), failure=self.notice)
        self.record("Disconnected from device")

    def handle_event(self, kind, payload):
        generation, value = payload
        if generation != self.generation or self.closing:
            return
        if kind == "metrics":
            self.device_status[self.active_id] = value
            summary = f"CPU {value['cpu']:.0f}%  ·  Memory {format_bytes(value['memory_used'])} / {format_bytes(value['memory_total'])}  ·  Disk {format_bytes(value['disk_free'])} free"
            if value.get("gpu"):
                gpu = value["gpu"]
                summary += f"\n{gpu['name']}  ·  GPU {gpu['usage']}%  ·  {gpu['temperature']}°C"
            self.monitor_summary.setText(summary)
            self.process_table.setRowCount(len(value["processes"]))
            for i, item in enumerate(value["processes"]):
                for col, text in enumerate(
                    [item["name"] or "—", str(item["pid"]), f"{item['memory_percent'] or 0:.1f}%"]
                ):
                    self.process_table.setItem(i, col, QTableWidgetItem(text))
        elif kind == "transfer_progress":
            for item in self.store.data["transfers"]:
                if item["id"] == value["id"]:
                    item["progress"] = value["progress"]
                    break
            self.refresh_transfers()
        elif kind == "terminal":
            if value["id"] == self.terminal_id:
                self.terminal.feed(value["text"])
            else:
                self.early_output[value["id"]] = (self.early_output.get(value["id"], "") + value["text"])[
                    -256000:
                ]
        elif kind == "latency":
            self.latency_label.setText(f"RTT  {value:.1f} ms")
        elif kind == "warning":
            if self.desktop.control:
                self.desktop.set_control(False)
                self.control_button.setChecked(False)
            self.notice(value)
        elif kind == "disconnected":
            self.control_button.setEnabled(False)
            self.connection_label.setText("○  Reconnecting…")
            self.retry_count = 0
            identity = self.active_id
            QTimer.singleShot(
                2000, lambda: self.connect_device(identity, True) if self.active_id == identity else None
            )
        elif kind == "desktop_state":
            self.notice("Desktop: " + value)
            if value in {"failed", "closed", "disconnected"}:
                self.handle_event("desktop_input_ready", (generation, False))
        elif kind == "desktop_input_ready":
            enabled = value
            self.control_button.setEnabled(enabled)
            if self.fullscreen_desktop:
                self.fullscreen_window.control.setEnabled(enabled)
            if not enabled:
                self.desktop.set_control(False)
        elif kind == "desktop_stopped":
            self.control_button.setEnabled(False)
            self.notice(value)
        elif kind == "displays":
            selected = self.display_picker.currentData()
            self.display_picker.clear()
            for display in value:
                self.display_picker.addItem(
                    f"Display {display['id']} · {display['width']}×{display['height']}", display["id"]
                )
            self.display_picker.setCurrentIndex(max(0, self.display_picker.findData(selected)))

    def draw_frame(self):
        with self.frame_lock:
            frame, self.latest_frame = self.latest_frame, None
        if frame:
            self.desktop.set_frame(frame)
            self.frame_count += 1
            elapsed = time.monotonic() - self.frames_started
            if elapsed > 1:
                self.stream_stats.setText(
                    f"{frame[1]}×{frame[2]}  ·  {self.frame_count / elapsed:.0f} fps received  ·  Software encoding  ·  Ctrl+Esc releases control  ·  F11 fullscreen"
                )
                self.frame_count, self.frames_started = 0, time.monotonic()

    def start_stream(self):
        if not self.require_remote():
            return
        width, fps = self.quality_picker.currentData()
        self.stream_button.setEnabled(False)
        self.control_button.setEnabled(False)
        self.desktop.set_control(False)
        self.control_button.setChecked(False)

        def finished(_):
            self.stream_button.setEnabled(True)
            self.record("Started desktop stream")

        def failed(message):
            self.stream_button.setEnabled(True)
            self.error(message)

        self.worker.submit(
            self.remote.desktop(self.display_picker.currentData() or 1, width, fps), finished, failed
        )

    def stop_stream(self):
        self.desktop.set_control(False)
        self.control_button.setChecked(False)
        self.control_button.setEnabled(False)
        if self.remote:
            self.worker.submit(self.remote.stop_desktop(), failure=self.notice)
        self.desktop.image = QImage()
        self.desktop.update()

    def send_input(self, data):
        if self.remote and self.remote.connected:
            self.worker.loop.call_soon_threadsafe(self.remote.send_input, data)

    def toggle_control(self):
        self.desktop.set_control(self.control_button.isChecked())

    def control_changed(self, enabled):
        self.control_button.setChecked(enabled)
        self.control_button.setText("Release control" if enabled else "Enable control")

    def push_clipboard(self):
        if self.require_remote():
            self.worker.submit(
                self.remote.request("POST", "/clipboard", json={"text": QGuiApplication.clipboard().text()}),
                lambda _: self.notice("Clipboard text sent to host"),
                self.error,
            )

    def pull_clipboard(self):
        if self.require_remote():

            def received(data):
                QGuiApplication.clipboard().setText(data["text"])
                self.notice("Host clipboard text copied locally")

            self.worker.submit(self.remote.request("GET", "/clipboard"), received, self.error)

    def toggle_fullscreen(self):
        if self.fullscreen_desktop:
            self.fullscreen_window.close()
            return
        self.navigate(1)
        self.tabs.setCurrentIndex(0)
        self.fullscreen_window = FullscreenDesktop(self)
        self.fullscreen_desktop = True
        self.fullscreen_window.showFullScreen()
        if self.desktop.control:
            self.desktop.setFocus()

    def refresh_projects(self):
        selected = self.project_picker.currentData()
        self.project_picker.blockSignals(True)
        self.project_picker.clear()
        self.project_picker.addItem("Saved projects", None)
        for item in self.store.data["projects"]:
            if item["device"] == self.active_id:
                self.project_picker.addItem(item["name"], item["id"])
        self.project_picker.setCurrentIndex(max(0, self.project_picker.findData(selected)))
        self.project_picker.blockSignals(False)

    def choose_project(self):
        selected = self.project_picker.currentData()
        for item in self.store.data["projects"]:
            if item["id"] == selected:
                self.project_path.setText(item["path"])

    def save_project(self):
        if not self.require_remote():
            return
        name, ok = QInputDialog.getText(
            self, "Save project", "Logical project name (use the same name on each device to link clones)"
        )
        if not ok or not name.strip():
            return
        item = self.store.map_project(name, self.active_id, self.project_path.text())
        self.refresh_projects()
        self.project_picker.setCurrentIndex(self.project_picker.findData(item["id"]))
        self.record("Saved project " + name)

    def refresh_sessions(self):
        def done(items):
            self.terminals = items
            self.session_picker.clear()
            for item in items:
                self.session_picker.addItem(
                    f"{item.get('provider') or 'Shell'} · {Path(item['cwd']).name} · {item['id'][:6]}"
                    + (" (ended)" if item["closed"] else ""),
                    item["id"],
                )
            if self.terminal_id:
                self.session_picker.setCurrentIndex(self.session_picker.findData(self.terminal_id))

        self.worker.submit(self.remote.rpc("terminal.list"), done, self.notice)

    def new_terminal(self, checked=False, provider=None):
        if not self.require_remote():
            return
        self.tabs.setCurrentIndex(1)

        def opened(result):
            self.terminal_id = result["id"]
            self.terminal.reset(result["buffer"])
            extra = self.early_output.pop(result["id"], "")
            if extra:
                self.terminal.feed(extra)
            self.refresh_sessions()
            self.terminal.setFocus()
            self.terminal_resize(self.terminal.screen.columns, self.terminal.screen.lines)
            self.record("Opened " + (provider or "shell") + " terminal")

        self.worker.submit(
            self.remote.rpc("terminal.open", cwd=self.project_path.text().strip() or ".", provider=provider),
            opened,
            self.error,
        )

    def attach_terminal(self):
        if not self.require_remote() or not self.session_picker.currentData():
            return

        def attached(result):
            self.terminal_id = result["id"]
            self.early_output.pop(result["id"], None)
            self.terminal.reset(result["buffer"])
            self.terminal.setFocus()

        self.worker.submit(
            self.remote.rpc("terminal.attach", terminal=self.session_picker.currentData()),
            attached,
            self.error,
        )

    def terminal_input(self, text):
        if self.remote and self.remote.connected and self.terminal_id:
            self.worker.submit(
                self.remote.rpc("terminal.input", terminal=self.terminal_id, text=text), failure=self.notice
            )

    def terminal_resize(self, cols, rows):
        if self.remote and self.remote.connected and self.terminal_id:
            self.worker.submit(
                self.remote.rpc("terminal.resize", terminal=self.terminal_id, cols=cols, rows=rows),
                failure=self.notice,
            )

    def close_terminal(self):
        if not self.require_remote() or not self.terminal_id:
            return

        def closed(_):
            self.terminal_id = None
            self.terminal.reset("[Terminal closed]\r\n")
            self.refresh_sessions()

        self.worker.submit(self.remote.rpc("terminal.close", terminal=self.terminal_id), closed, self.error)

    def open_preview(self):
        if not self.require_remote():
            return
        port, ok = QInputDialog.getInt(
            self,
            "Open development preview",
            "Port on the remote host (HTTP, WebSocket, or another TCP service)",
            3000,
            1024,
            65535,
        )
        if ok:
            self.forward_preview(port)

    def forward_preview(self, port):
        if self.require_remote():
            self.worker.submit(
                self.remote.preview(port),
                lambda local: QDesktopServices.openUrl(QUrl(f"http://127.0.0.1:{local}")),
                self.error,
            )

    def refresh_local(self):
        try:
            entries = sorted(
                self.local_path.iterdir(), key=lambda path: (not path.is_dir(), path.name.casefold())
            )
            self.local_table.setRowCount(len(entries))
            for i, path in enumerate(entries):
                try:
                    size = "—" if path.is_dir() else format_bytes(path.stat().st_size)
                except OSError:
                    size = "Unavailable"
                name = QTableWidgetItem(path.name)
                name.setData(Qt.ItemDataRole.UserRole, str(path))
                for col, item in enumerate(
                    [name, QTableWidgetItem(size), QTableWidgetItem("Folder" if path.is_dir() else "File")]
                ):
                    self.local_table.setItem(i, col, item)
            self.local_address.setText(str(self.local_path))
            self.local_files_loaded = True
        except OSError as exc:
            self.error(str(exc))

    def local_go(self):
        path = Path(self.local_address.text()).expanduser()
        if path.is_dir():
            self.local_path = path.resolve()
            self.refresh_local()
        else:
            self.error("Choose an existing local folder")

    def browse_local(self):
        value = QFileDialog.getExistingDirectory(self, "Local folder", str(self.local_path))
        if value:
            self.local_path = Path(value)
            self.refresh_local()

    def local_up(self):
        self.local_path = self.local_path.parent
        self.refresh_local()

    def local_open(self, index, column):
        item = self.local_table.item(index, 0)
        path = Path(item.data(Qt.ItemDataRole.UserRole))
        if path.is_dir():
            self.local_path = path
            self.refresh_local()

    def refresh_remote(self, path=None):
        if not self.require_remote():
            return
        path = path if isinstance(path, str) else self.remote_path

        def done(result):
            self.remote_path = result["path"]
            self.remote_address.setText(self.remote_path)
            self.remote_entries = result["entries"]
            self.remote_table.setRowCount(len(self.remote_entries))
            for i, item in enumerate(self.remote_entries):
                for col, text in enumerate(
                    [
                        item["name"],
                        "—" if item["directory"] else format_bytes(item["size"]),
                        "Folder" if item["directory"] else "File",
                    ]
                ):
                    self.remote_table.setItem(i, col, QTableWidgetItem(text))

        self.worker.submit(self.remote.request("GET", "/files", params={"path": path}), done, self.error)

    def remote_up(self):
        self.refresh_remote(str(PurePosixPath(self.remote_path).parent))

    def remote_open(self, index, column):
        if self.remote_entries[index]["directory"]:
            self.refresh_remote(self.remote_entries[index]["path"])

    def new_folder(self):
        if not self.require_remote():
            return
        name, ok = QInputDialog.getText(self, "New remote folder", "Folder name")
        if ok and name and "/" not in name and "\\" not in name and name not in {".", ".."}:
            path = str(PurePosixPath(self.remote_path) / name)
            self.worker.submit(
                self.remote.request("POST", "/folders", json={"path": path}),
                lambda _: self.refresh_remote(),
                self.error,
            )

    def upload_selected(self):
        if not self.require_remote():
            return
        index = self.local_table.currentRow()
        if index < 0:
            return self.notice("Select a local file or folder")
        source = Path(self.local_table.item(index, 0).data(Qt.ItemDataRole.UserRole))
        self.upload_path(source)

    def upload_dropped(self, paths):
        if self.require_remote():
            for path in paths:
                self.upload_path(Path(path))

    def upload_path(self, source):
        destination = str(PurePosixPath(self.remote_path) / source.name)
        overwrite = False
        existing = next((entry for entry in self.remote_entries if entry["name"] == source.name), None)
        if existing and not source.is_dir():
            overwrite = (
                QMessageBox.question(
                    self, "Replace remote file?", f"Replace {source.name} on the remote computer?"
                )
                == QMessageBox.StandardButton.Yes
            )
            if not overwrite:
                return
        item = {
            "id": uuid.uuid4().hex,
            "device": self.active_id,
            "name": source.name,
            "direction": "Upload",
            "source": str(source),
            "destination": destination,
            "directory": source.is_dir(),
            "overwrite": overwrite,
        }
        self.queue_transfer(item)

    def download_selected(self):
        if not self.require_remote():
            return
        index = self.remote_table.currentRow()
        if index < 0:
            return self.notice("Select a remote file or folder")
        entry = self.remote_entries[index]
        destination = self.local_path / entry["name"]
        overwrite = False
        if destination.exists() and not entry["directory"]:
            overwrite = (
                QMessageBox.question(self, "Replace local file?", f"Replace {destination}?")
                == QMessageBox.StandardButton.Yes
            )
            if not overwrite:
                return
        item = {
            "id": uuid.uuid4().hex,
            "device": self.active_id,
            "name": entry["name"],
            "direction": "Download",
            "source": entry["path"],
            "destination": str(destination),
            "directory": entry["directory"],
            "overwrite": overwrite,
        }
        self.queue_transfer(item)

    def queue_transfer(self, item):
        if not any(record["id"] == item["id"] for record in self.store.data["transfers"]):
            self.store.data["transfers"].insert(0, item)
        item.update(status="Transferring", progress="Preparing…")
        self.store.save()
        self.refresh_transfers()
        remote = self.remote

        def progress(done, total):
            self.worker.notification.emit(
                "transfer_progress",
                (
                    self.generation,
                    {"id": item["id"], "progress": f"{format_bytes(done)} / {format_bytes(total)}"},
                ),
            )

        async def run():
            if item["direction"] == "Upload":
                if item["directory"]:
                    await remote.upload_tree(Path(item["source"]), item["destination"], progress)
                else:
                    await remote.upload(
                        Path(item["source"]), item["destination"], progress, item["overwrite"]
                    )
            elif item["directory"]:
                await remote.download_tree(item["source"], Path(item["destination"]), progress)
            else:
                await remote.download(item["source"], Path(item["destination"]), progress, item["overwrite"])

        def complete(_):
            item.update(status="Verified", progress="SHA-256 verified")
            self.store.save()
            self.refresh_transfers()
            self.refresh_local()
            if self.remote and self.remote.connected:
                self.refresh_remote()
            self.record(f"{item['direction']} verified: {item['name']}")

        def failed(message):
            item.update(status="Failed", progress=message)
            self.store.save()
            self.refresh_transfers()
            self.notice(message)

        self.jobs[item["id"]] = self.worker.submit(run(), complete, failed)
        self.notice("Transfer started: " + item["name"])

    def refresh_transfers(self):
        entries = self.store.data["transfers"]
        self.transfer_table.setRowCount(len(entries))
        for i, item in enumerate(entries):
            device = self.store.device(item["device"])
            for col, text in enumerate(
                [
                    item["name"],
                    item["direction"],
                    device["name"] if device else "Removed device",
                    item.get("progress", ""),
                    item.get("status", "Interrupted"),
                ]
            ):
                self.transfer_table.setItem(i, col, QTableWidgetItem(str(text)))

    def cancel_transfer(self):
        index = self.transfer_table.currentRow()
        if index < 0:
            return
        item = self.store.data["transfers"][index]
        job = self.jobs.get(item["id"])
        if job and not job.done():
            job.cancel()
            item.update(status="Cancelled", progress="Checkpoint saved · retry to resume")
            self.store.save()
            self.refresh_transfers()

    def retry_transfer(self):
        if not self.require_remote():
            return
        index = self.transfer_table.currentRow()
        if index < 0:
            return
        item = self.store.data["transfers"][index]
        if item["device"] != self.active_id:
            return self.error("Connect to this transfer's device before retrying")
        job = self.jobs.get(item["id"])
        if job and not job.done():
            return
        self.queue_transfer(item)

    def clear_transfers(self):
        self.store.data["transfers"] = [
            item for item in self.store.data["transfers"] if item.get("status") != "Verified"
        ]
        self.store.save()
        self.refresh_transfers()

    def inspect_workspace(self):
        if self.require_remote():
            self.worker.submit(
                self.remote.request("POST", "/workspace/inspect", json={"project": self.project_path.text()}),
                lambda data: self.workspace_output.setPlainText(json.dumps(data, indent=2)),
                self.error,
            )

    def compare_clones(self):
        if not self.project_picker.currentData():
            return self.error("Save and select a logical project first. Use its same name on each device.")
        mapping = self.store.project_mapping(self.project_picker.currentText())
        devices = [(dict(d), mapping[d["id"]]) for d in self.store.data["devices"] if d["id"] in mapping]

        async def compare():
            async def one(device, path):
                remote = Remote(device)
                try:
                    result = await remote.request("POST", "/workspace/inspect", json={"project": path})
                    return {
                        "device": device["name"],
                        "path": path,
                        "revision": result.get("revision"),
                        "changes": result.get("changes"),
                        "notice": result.get("notice"),
                    }
                except Exception as exc:
                    return {"device": device["name"], "path": path, "error": str(exc)}
                finally:
                    await remote.close()

            return {
                "clones": await asyncio.gather(*(one(d, p) for d, p in devices)),
                "note": "Read-only revision comparison. Matching names are user-declared mappings, not proof of common Git history. No files, commits or branches synchronized.",
            }

        self.worker.submit(
            compare(), lambda data: self.workspace_output.setPlainText(json.dumps(data, indent=2)), self.error
        )

    def tools_doctor(self):
        if self.require_remote():
            self.notice("Checking CLI paths and versions on the host…")
            self.worker.submit(
                self.remote.request("GET", "/tools/doctor"),
                lambda data: self.workspace_output.setPlainText(json.dumps(data, indent=2)),
                self.error,
            )

    def create_worktree(self):
        if not self.require_remote():
            return
        branch, ok = QInputDialog.getText(
            self, "Isolated coding worktree", "New branch name (for example link/gemini-ui)"
        )
        if not ok or not branch:
            return
        destination, ok = QInputDialog.getText(
            self,
            "Worktree location",
            "New folder relative to this host's shared root",
            text="worktrees/" + branch.replace("/", "-"),
        )
        if not ok or not destination:
            return

        def done(data):
            self.project_path.setText(data["path"])
            self.workspace_output.setPlainText(json.dumps(data, indent=2))
            self.record("Created worktree on branch " + data["branch"])

        self.worker.submit(
            self.remote.request(
                "POST",
                "/workspace/worktree",
                json={"project": self.project_path.text(), "destination": destination, "branch": branch},
            ),
            done,
            self.error,
        )

    def write_handoff(self):
        if not self.require_remote():
            return
        notes, ok = QInputDialog.getMultiLineText(
            self,
            "Write explicit agent handoff",
            "Describe the task, changes made, checks run, and next steps.\nSaved as Markdown in the selected project's .presidential-link/handoffs folder.",
        )
        if ok and notes.strip():
            data = {
                "project": self.project_path.text(),
                "title": "Development handoff",
                "provider": self.provider_picker.currentData(),
                "notes": notes,
            }

            def done(result):
                self.workspace_output.setPlainText(result["content"])
                self.record("Wrote handoff " + result["path"])
                self.notice("Handoff saved: " + result["path"])

            self.worker.submit(self.remote.request("POST", "/workspace/handoff", json=data), done, self.error)

    def preview_skills(self):
        if not self.require_remote() or not self.sync_device.currentData():
            return
        destination = self.store.device(self.sync_device.currentData())
        project, source_project, claude = (
            self.sync_project.text(),
            self.project_path.text(),
            self.sync_claude.isChecked(),
        )
        source_remote = self.remote

        async def preview():
            if self.sync_remote:
                await self.sync_remote.close()
            self.sync_remote = Remote(destination)
            bundle = await source_remote.request("POST", "/skills/export", json={"project": source_project})
            return await self.sync_remote.request(
                "POST", "/skills/preview", json={"project": project, "bundle": bundle, "claude": claude}
            )

        def done(result):
            self.sync_plan = result["plan"]
            self.skills_table.setRowCount(len(result["actions"]))
            for i, action in enumerate(result["actions"]):
                for col, text in enumerate([action["path"], action["status"], action["sha256"][:16] + "…"]):
                    self.skills_table.setItem(i, col, QTableWidgetItem(text))
            self.notice("Review the proposed changes. Conflicting files will be skipped.")

        self.worker.submit(preview(), done, self.error)

    def apply_skills(self):
        if not self.sync_plan or not self.sync_remote:
            return self.notice("Preview skill sync first")
        plan, self.sync_plan = self.sync_plan, None

        def done(result):
            message = f"Applied {result['applied']} files. Skipped {len(result['conflicts'])} conflicts."
            self.record("Skill sync: " + message)
            self.notice(message)

        self.worker.submit(
            self.sync_remote.request("POST", "/skills/apply", json={"plan": plan}), done, self.error
        )

    def refresh_activity(self):
        entries = self.store.data["activity"]
        self.activity_table.setRowCount(len(entries))
        for i, item in enumerate(entries):
            self.activity_table.setItem(
                i, 0, QTableWidgetItem(datetime.fromtimestamp(item["time"]).strftime("%b %d, %H:%M:%S"))
            )
            self.activity_table.setItem(i, 1, QTableWidgetItem(item["message"]))

    def save_host_settings(self):
        self.store.data["host_settings"] = {
            "name": self.host_name.text().strip(),
            "listen": self.host_listen.text().strip(),
            "port": self.host_port.value(),
            "root": self.host_root.text(),
            "keep_running": self.keep_host.isChecked(),
            "extra_listen": self.host_extra.text().strip(),
        }
        self.store.save()

    def refresh_host_output(self):
        text = self.managed_host.output()
        if self.managed_host.process():
            text = "Host running. Pairing codes expire after ten minutes.\n" + text
        else:
            text = "Host stopped / unavailable.\n" + text
        if text != self.host_log.toPlainText():
            self.host_log.setPlainText(text)

    def start_host(self):
        self.save_host_settings()
        try:
            self.managed_host.start(
                listen=self.host_listen.text().strip(),
                port=self.host_port.value(),
                root=self.host_root.text(),
                name=self.host_name.text(),
                extra_listen=[a.strip() for a in self.host_extra.text().split(",") if a.strip()],
            )
        except (ValueError, OSError) as exc:
            return self.error(str(exc))
        self.record("Started local managed host; no model calls")
        self.refresh_host_output()

    def stop_host(self):
        self.managed_host.stop()
        self.refresh_host_output()
        self.record("Stopped local managed host; active host sessions end")

    def restart_host(self):
        if (
            self.managed_host.process()
            and QMessageBox.question(
                self,
                "Restart host?",
                "This disconnects controllers and ends this host's terminals and active jobs. Restart and open a new pairing window?",
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        self.stop_host()
        self.start_host()

    def use_tailscale_ip(self):
        def done(report):
            addresses = report.get("tailscale", {}).get("ips", [])
            ipv4 = next((ip for ip in addresses if ":" not in ip), None)
            if not ipv4:
                return self.error(
                    "No connected Tailscale IPv4 address found. Sign in/connect Tailscale first."
                )
            self.host_listen.setText(ipv4)
            self.save_host_settings()
            self.notice("Bind address updated. Start or explicitly restart the host to apply it.")

        self.worker.submit(asyncio.to_thread(network_report), done, self.error)

    def connection_diagnostics(self):
        addresses = list(
            dict.fromkeys(
                d["address"] for d in self.store.data["devices"] + self.store.data.get("pending_devices", [])
            )
        )

        async def check():
            network, peers = await asyncio.gather(
                asyncio.to_thread(network_report), asyncio.gather(*(probe_endpoint(a) for a in addresses))
            )
            return {
                "network": network,
                "host_ports": peers,
                "note": "Read-only. TCP timing is not video latency; no pairing or sign-in occurred.",
            }

        def done(result):
            dialog = QDialog(self)
            dialog.setWindowTitle("Connection diagnostics")
            dialog.resize(850, 600)
            layout = QVBoxLayout(dialog)
            output = QPlainTextEdit(json.dumps(result, indent=2))
            output.setReadOnly(True)
            layout.addWidget(output)
            dialog.exec()

        self.worker.submit(check(), done, self.error)

    def device_checks(self):
        identity = self.device_picker.currentData() or "local"
        device = self.store.device(identity)
        name = device.get("label") or device["name"] if device else "This controller"
        saved = self.store.data.get("acceptance", {}).get(identity, {})
        dialog = QDialog(self)
        dialog.setWindowTitle("Manual device acceptance · " + name)
        layout = QVBoxLayout(dialog)
        layout.addWidget(
            label(
                "Record only checks you performed on the physical device. These confirmations are not automated test results.",
                "muted",
                True,
            )
        )
        checks = {}
        for title in [
            "Authenticated pairing and fingerprint compared",
            "Monitoring and file transfer verified",
            "Terminal reconnect after controller disconnect",
            "Screen Recording / Accessibility or Windows input verified",
            "Keyboard shortcuts and IME verified",
            "Display scaling and monitor selection verified",
            "Network interruption and recovery verified",
            "Real provider task, review and checks completed",
        ]:
            item = QCheckBox(title)
            item.setChecked(bool(saved.get("checks", {}).get(title)))
            checks[title] = item
            layout.addWidget(item)
        notes = QPlainTextEdit(saved.get("notes", ""))
        notes.setPlaceholderText("Evidence, observed latency, blockers and tested versions")
        layout.addWidget(notes)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.store.data.setdefault("acceptance", {})[identity] = {
                "checks": {title: item.isChecked() for title, item in checks.items()},
                "notes": notes.toPlainText()[:16000],
                "updated": time.time(),
                "device": name,
            }
            self.store.save()
            self.notice("Saved your manual acceptance notes for " + name)

    def set_transfer_limit(self, value):
        self.store.data["transfer_kib"] = value
        self.store.save()
        if self.remote:
            self.remote.bandwidth.kib_per_second = value

    def check_skills(self):
        if self.require_remote():
            self.worker.submit(
                self.remote.request("POST", "/skills/check", json={"project": self.project_path.text()}),
                lambda data: QMessageBox.information(
                    self, "Skill dependency checks", json.dumps(data, indent=2)
                ),
                self.error,
            )

    def detect_previews(self):
        if not self.require_remote():
            return

        def done(result):
            listeners = result.get("listeners", [])
            if not listeners:
                return self.notice(result.get("error", "No eligible listening development ports found"))
            choices = [f"{r['port']} · {r['bind']} · PID {r['pid']}" for r in listeners]
            choice, ok = QInputDialog.getItem(
                self,
                "Detected listeners",
                "Protocol unknown. Choose a service you recognize to forward:",
                choices,
                editable=False,
            )
            if ok:
                self.forward_preview(listeners[choices.index(choice)]["port"])

        self.worker.submit(self.remote.request("GET", "/workspace/previews"), done, self.error)

    def open_permissions(self, section):
        if sys.platform == "darwin":
            QDesktopServices.openUrl(
                QUrl("x-apple.systempreferences:com.apple.preference.security?" + section)
            )
        else:
            self.notice(
                "On Windows, allow this application through the firewall for your private network. Elevated and secure desktops are not supported in this build."
            )

    def edit_device(self):
        device = self.store.device(self.device_picker.currentData())
        if not device:
            return self.notice("Select a paired device")
        value, ok = QInputDialog.getText(
            self, "Device role", "Role (a label; does not change permissions)", text=device.get("role", "")
        )
        if ok:
            device["role"] = value
            self.store.save()
            self.refresh_devices()

    def forget_device(self):
        identity = self.device_picker.currentData()
        device = self.store.device(identity)
        if not device:
            return
        if (
            QMessageBox.question(
                self,
                "Forget device",
                f"Forget {device['name']} on this controller?\nFor revocation on the host, use Trusted controllers before forgetting it.",
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        if identity == self.active_id:
            self.active_id = None
            self.generation += 1
            if self.remote:
                self.worker.submit(self.remote.close(), failure=self.notice)
                self.remote = None
            self.connection_label.setText("No device connected")
        self.store.data["devices"] = [item for item in self.store.data["devices"] if item["id"] != identity]
        self.store.save()
        self.refresh_devices()

    def trusted_controllers(self):
        if not self.require_remote():
            return

        def listed(items):
            labels = [
                item["name"] + " · " + item["id"] + (" (this controller)" if item["current"] else "")
                for item in items
            ]
            selected, ok = QInputDialog.getItem(
                self, "Revoke a trusted controller", "Choose a controller to revoke", labels, editable=False
            )
            if ok and selected:
                identity = items[labels.index(selected)]["id"]
                if (
                    QMessageBox.question(
                        self, "Revoke access", "Revoke this controller's access and end its sessions?"
                    )
                    == QMessageBox.StandardButton.Yes
                ):
                    self.worker.submit(
                        self.remote.request("DELETE", "/controllers/" + identity),
                        lambda _: self.notice("Controller access revoked"),
                        self.error,
                    )

        self.worker.submit(self.remote.request("GET", "/controllers"), listed, self.error)

    def command_palette(self):
        actions = {
            "Pair a device": self.pair_dialog,
            "Go to devices": lambda: self.navigate(0),
            "Go to workspace": lambda: self.navigate(1),
            "Go to files": lambda: self.navigate(2),
            "Go to collaboration": lambda: self.navigate(4),
            "New terminal": self.new_terminal,
            "Launch Codex": lambda: self.new_terminal(provider="codex"),
            "Open preview": self.open_preview,
            "Tools diagnostics": self.tools_doctor,
            "Stop desktop stream": self.stop_stream,
        }
        selected, ok = QInputDialog.getItem(
            self, "Command palette", "Type or select an action", list(actions), editable=True
        )
        if ok and selected in actions:
            actions[selected]()

    def closeEvent(self, event):
        if self.fullscreen_desktop:
            self.fullscreen_window.close()
        self.closing = True
        self.poll_timer.stop()
        self.frame_timer.stop()
        for job in self.jobs.values():
            if not job.done():
                job.cancel()
        for item in self.store.data["transfers"]:
            if item.get("status") == "Transferring":
                item["status"] = "Interrupted"
        self.store.save()

        async def cleanup():
            await self.rooms_panel.shutdown()
            await self.teams_panel.shutdown()
            if self.remote:
                await self.remote.close()
            if self.sync_remote:
                await self.sync_remote.close()

        try:
            asyncio.run_coroutine_threadsafe(cleanup(), self.worker.loop).result(timeout=4)
        except Exception:
            pass
        self.host_timer.stop()
        self.save_host_settings()
        if not self.keep_host.isChecked():
            self.managed_host.stop()
        self.worker.shutdown()
        event.accept()
