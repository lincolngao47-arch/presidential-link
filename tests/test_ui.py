import os
from pathlib import Path

from PySide6.QtCore import QPointF, Qt, QTimer, QUrl
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QComboBox, QDialogButtonBox, QInputDialog, QPlainTextEdit

from presidential_link.ui.theme import STYLE
from presidential_link.ui.window import Window


def test_desktop_click_uses_current_letterbox_geometry_before_repaint():
    from types import SimpleNamespace

    from presidential_link.ui.desktop_view import DesktopView

    app = QApplication.instance() or QApplication([])
    view = DesktopView()
    view.image = QImage(1280, 720, QImage.Format.Format_RGB888)
    view.control = True
    events = []
    view.input.connect(events.append)
    view.resize(1000, 800)
    view.resize(1600, 1000)

    def click(x, y):
        return SimpleNamespace(position=lambda: QPointF(x, y), button=lambda: Qt.MouseButton.LeftButton)

    view.mousePressEvent(click(0, 0))  # Top letterbox margin.
    view.mouseReleaseEvent(click(0, 0))
    assert not events
    view.mousePressEvent(click(400, 275))
    assert events == [{"type": "button", "button": "left", "down": True, "x": 0.25, "y": 0.25}]
    view.immersive = True
    assert view.frame_position(QPointF(400, 0), clamp=True) == {"x": 0.25, "y": 0.0}
    view.close()
    app.processEvents()


def test_desktop_ui_all_pages_and_screenshot(tmp_path):
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    window = Window(tmp_path)
    window.show()
    app.processEvents()
    assert window.pages.count() == 7
    assert not window.local_files_loaded
    original_parent = window.desktop.parentWidget()
    window.toggle_fullscreen()
    app.processEvents()
    assert window.desktop.parentWidget() == window.fullscreen_window
    assert window.fullscreen_window.isFullScreen()
    window.desktop.set_control(True)
    assert window.fullscreen_window.bar.isHidden()
    window.desktop.set_control(False)
    assert not window.fullscreen_window.bar.isHidden()
    window.toggle_fullscreen()
    app.processEvents()
    assert window.desktop.parentWidget() == original_parent
    assert not window.fullscreen_desktop
    for index in range(7):
        window.navigate(index)
        app.processEvents()
        assert window.pages.currentIndex() == index
    assert window.local_files_loaded
    window.navigate(4)
    window.resize(1050, 720)
    app.processEvents()
    assert window.collab_tabs.count() == 6
    assert window.collab_tabs.tabText(0) == "Agent chat"
    tab_bar = window.collab_tabs.tabBar()
    assert tab_bar.isHidden()
    assert window.sidebar.isHidden()
    window.collab_tabs.setCurrentIndex(1)
    app.processEvents()
    assert tab_bar.isVisible() and window.sidebar.isVisible()
    assert tab_bar.tabRect(tab_bar.count() - 1).right() < tab_bar.width()
    chat = window.chat_panel
    window.collab_tabs.setCurrentWidget(chat)
    app.processEvents()
    assert chat.tools_button.isVisible()
    assert chat.empty_action.text() == "Pair a computer"
    chat.host_state = "legacy"
    chat.show_empty()
    assert chat.empty_action.text() == "Open Advanced"
    assert not chat.new_chat.isEnabled()
    chat.empty_action.click()
    assert window.collab_tabs.currentWidget() is window.rooms_panel
    window.collab_tabs.setCurrentWidget(chat)
    chat.host, chat.selected = "host", "first"
    chat.composer.setPlainText("Draft for the lead")
    chat.save_draft()
    chat.selected = "second"
    chat.restore_draft()
    assert not chat.composer.toPlainText()
    chat.selected = "first"
    chat.restore_draft()
    assert chat.composer.toPlainText() == "Draft for the lead"
    chat.host = None
    if os.environ.get("LINK_SCREENSHOT"):
        window.grab().save(str(Path(os.environ["LINK_SCREENSHOT"]).with_name("collaboration.png")))
        window.collab_tabs.setCurrentIndex(2)
        app.processEvents()
        window.grab().save(str(Path(os.environ["LINK_SCREENSHOT"]).with_name("device-teams.png")))
    window.navigate(0)
    app.processEvents()
    destination = Path(os.environ.get("LINK_SCREENSHOT", str(tmp_path / "dashboard.png")))
    destination.parent.mkdir(parents=True, exist_ok=True)
    assert window.grab().save(str(destination))
    window.close()
    app.processEvents()


def test_task_dialog_requires_explicit_participants_and_mode(tmp_path):
    from presidential_link.ui.rooms import NewTask

    app = QApplication.instance() or QApplication([])
    devices = [{"id": "a" * 32, "name": "Mac mini"}, {"id": "b" * 32, "name": "RTX workstation"}]
    dialog = NewTask(devices, devices[0]["id"], "projects/example")
    dialog.title.setText("Review a feature")
    dialog.objective.setPlainText("Implement and review the feature within its acceptance checks.")
    assert dialog.participants.rowCount() == 2
    dialog.participants.cellWidget(1, 0).setCurrentIndex(1)
    dialog.participants.cellWidget(1, 3).setText("Code/example")
    dialog.participants.cellWidget(0, 4).setCurrentIndex(1)
    result = dialog.configuration()
    assert result["participants"][0]["mode"] == "work"
    assert result["participants"][1]["mode"] == "discuss"
    assert result["participants"][1]["device"]["id"] == devices[1]["id"]
    assert result["max_turns"] == 12
    assert [g["representative"] for g in result["groups"]] == ["p1", "p2"]
    dialog.close()
    app.processEvents()


def test_registered_team_dialog_uses_capabilities_and_distinct_identities(tmp_path):
    from presidential_link.ui.rooms import NewTask

    app = QApplication.instance() or QApplication([])
    device = {"id": "a" * 32, "name": "Mac mini"}
    agents = [
        {
            "id": "b" * 32,
            "name": "Builder",
            "job": "Implement",
            "provider": "codex",
            "capabilities": ["code"],
            "enabled": True,
            "cli_available": True,
        },
        {
            "id": "c" * 32,
            "name": "Reviewer",
            "job": "Review",
            "provider": "gemini",
            "capabilities": ["review"],
            "enabled": True,
            "cli_available": True,
        },
    ]
    dialog = NewTask(
        [device],
        device["id"],
        "project",
        inventories={
            device["id"]: {"name": "Development team", "responsibility": "Main development", "agents": agents}
        },
    )
    result = dialog.configuration()
    assert result["participants"][0]["agent_id"] == agents[0]["id"]
    assert result["participants"][1]["agent_id"] == agents[1]["id"]
    assert result["groups"][0]["responsibility"] == "Main development"
    assert dialog.participants.cellWidget(1, 5).text() == "review"
    dialog.close()
    app.processEvents()


def test_new_chat_roster_fits_and_hides_duplicate_desktop_agents(tmp_path):
    from presidential_link.ui.chat import TeamDialog

    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(STYLE)
    window = Window(tmp_path)
    panel = window.chat_panel
    panel.host = "chat-host"
    chat_host = {
        "id": panel.host,
        "name": "Mac mini — Agent chat",
        "role": "Collaboration host",
        "address": "https://100.100.100.100:9427",
    }
    desktop = {
        "id": "desktop",
        "name": "Primary Mac Host",
        "address": "https://100.100.100.100:9417",
    }
    windows = {"id": "windows", "name": "Windows workstation", "address": "https://100.100.100.101:9417"}

    def agent(identity, name):
        return {
            "id": identity,
            "name": name,
            "job": name,
            "provider": "codex",
            "enabled": True,
            "cli_available": True,
        }

    dialog = TeamDialog(
        panel,
        [
            (desktop, {"name": "Desktop", "agents": [agent("old", "Codex Planner")]}),
            (chat_host, {"name": "Development", "agents": [agent("lead", "Codex Planner")]}),
            (windows, {"name": "Windows", "agents": [agent("review", "Codex Reviewer")]}),
        ],
        {},
        True,
    )
    dialog.show()
    app.processEvents()
    assert [member["id"] for member in dialog.members] == ["lead", "review"]
    assert dialog.lead.currentData() == "lead"
    field = dialog.grid.cellWidget(0, 2)
    assert field.height() >= field.sizeHint().height()
    assert abs(dialog.grid.horizontalHeader().length() - dialog.grid.viewport().width()) <= 2
    dialog.includes[0].setChecked(False)
    assert dialog.lead.currentData() == "review"
    dialog.includes[1].setChecked(False)
    assert not dialog.save_button.isEnabled()
    if os.environ.get("LINK_SCREENSHOT"):
        dialog.includes[0].setChecked(True)
        dialog.grab().save(str(Path(os.environ["LINK_SCREENSHOT"]).with_name("new-chat.png")))
    dialog.close()
    window.close()
    app.processEvents()


def test_chat_agents_and_mention_recipient(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(STYLE)
    window = Window(tmp_path)
    panel = window.chat_panel
    members = [
        {
            "id": "planner",
            "name": "Planner",
            "device": "Mac mini",
            "handle": "Planner",
            "team_handle": "Mini",
            "team": "Development",
            "representative": True,
        },
        {
            "id": "reviewer",
            "name": "Reviewer",
            "device": "Mac mini",
            "handle": "Reviewer",
            "team_handle": "Mini",
            "team": "Development",
            "representative": False,
        },
    ]
    chat = {
        "id": "primary",
        "title": "Team Lead",
        "primary": True,
        "quiet": False,
        "members": members,
        "lead": "planner",
        "requests": [],
    }
    panel.host_state = "ready"
    panel.host_features = {"codex_model_selection": 1, "work_log": 1}
    chat["model"] = "long-model-id-" * 8
    chat["requests"] = [
        {
            "id": str(index), "text": "Previous message\n" * 35, "members": members,
            "approved": False, "status": "finished", "room": None, "attention": [],
        }
        for index in range(4)
    ]
    chat["requests"][0]["room"] = {
        "participants": [{
            "id": "p1", "agent_id": "planner", "name": "Planner", "device_name": "Mac mini",
        }, {
            "id": "p2", "agent_id": "reviewer", "name": "Reviewer", "device_name": "Mac mini",
        }],
        "events": [
            {"id": "reply", "kind": "message", "sender": "p1", "text": "Implementation proposal"},
            {"id": "handoff", "kind": "assignment", "sender": "p1", "audience": ["p2"],
             "text": "Verify the proposed change."},
        ],
    }
    window.show()
    window.navigate(4)
    window.resize(1050, 720)
    panel.update([chat], chat)
    app.processEvents()
    assert window.size().width() == 1050
    assert window.desktop_connection.isHidden()
    assert window.connection_label.isHidden()
    assert panel.latest_work.isVisible()
    assert panel.send_button.geometry().right() < panel.composer_area.width()
    assert panel.content.width() <= 820
    assert panel.timeline.viewport().height() >= 140
    assert panel.model_button.text().endswith("…")
    assert chat["model"] in panel.model_button.toolTip()
    scrollbar = panel.timeline.verticalScrollBar()
    assert scrollbar.maximum() > 0 and scrollbar.value() == scrollbar.maximum()
    panel.show_notice("Request could not be sent.")
    panel.render()
    assert panel.notice.isVisible() and panel.notice.text() == "Request could not be sent."
    assert panel.agents.count() == 2
    assert panel.agents.item(0).text() == "Team Lead\nMac mini · Done"
    assert panel.agents.item(1).text() == "Reviewer\nMac mini"
    assert "Planner → Reviewer · Mac mini" in panel.timeline.toPlainText()
    assert "Verify the proposed change." in panel.timeline.toPlainText()
    assert not panel.send_button.isEnabled()
    monkeypatch.setattr(QInputDialog, "getItem", lambda *args, **kwargs: (args[-1][0], True))
    panel.action_link(QUrl("link:ask:reply"))
    assert panel.composer.toPlainText() == "@Reviewer "
    assert panel.reply_to == "reply"
    assert "Implementation proposal" in panel.reply_preview.text()
    panel.clear_reply()
    panel.composer.setPlainText("@Reviewer check this")
    assert panel.recipient.text() == "To Reviewer · Mac mini"
    assert panel.send_button.isEnabled()
    changes = []
    panel.change = lambda *args: changes.append(args)
    panel.composer.setPlainText("@Unknown check this")
    assert not panel.send_button.isEnabled()
    panel.send()
    assert not changes
    window.collab_tabs.setCurrentIndex(1)
    assert window.desktop_connection.isVisible()
    window.close()
    app.processEvents()


def test_model_picker_and_work_log_dialog(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(Window, "poll_devices", lambda self: None)
    window = Window(tmp_path)
    panel = window.chat_panel
    panel.host = "host"
    panel.host_state = "ready"
    panel.host_features = {"work_log": 1}
    panel.devices = {"host": {"id": "host"}}
    panel.chat = {"id": "chat", "model": "", "requests": [{"id": "request"}]}
    window.show()
    app.processEvents()
    saved = []
    monkeypatch.setattr(panel, "change", lambda *args: saved.append(args))

    def respond_with(value):
        def submit(coroutine, success, failure):
            coroutine.close()
            QTimer.singleShot(0, lambda: success(value))
        monkeypatch.setattr(panel.worker, "submit", submit)

    respond_with([{"id": "model-fixture", "name": "Fixture model"}])

    def select_model():
        dialog = app.activeModalWidget()
        picker = dialog.findChild(QComboBox)
        assert picker.isEnabled()
        picker.setCurrentIndex(picker.findData("model-fixture"))
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()

    QTimer.singleShot(50, select_model)
    panel.choose_model()
    assert saved == [("settings", {"model": "model-fixture"})]

    respond_with({
        "status": "finished", "turns": 1, "unavailable": {},
        "runs": [{
            "status": "completed", "agent": "Planner", "device": "Mac mini", "provider": "codex",
            "diagnostics": "Line from tool output\n" * 120, "activity": [],
        }],
    })
    observed = []

    def inspect_log():
        dialog = app.activeModalWidget()
        log = dialog.findChild(QPlainTextEdit)
        bar = log.verticalScrollBar()
        observed.append(log.toPlainText().startswith("Finished") and bar.value() == 0 < bar.maximum())
        dialog.reject()

    QTimer.singleShot(50, inspect_log)
    panel.show_latest_work()
    assert observed == [True]
    monkeypatch.setattr(panel, "refresh", lambda **kwargs: None)
    window.navigate(4)
    panel.open_activity(panel.chat["requests"][0])
    app.processEvents()
    assert panel.activity_panel.isVisible()
    assert "Line from tool output" in panel.activity_output.toPlainText()
    assert not panel.activity_timer.isActive()
    panel.close_activity()
    assert panel.activity_panel.isHidden()
    window.close()
    app.processEvents()


def test_shared_context_handoff_reviews_and_replaces_only_its_source():
    from presidential_link.ui.shared_context import SharedContextDialog, merge_handoff

    app = QApplication.instance() or QApplication([])
    notes = merge_handoff("Keep these project facts.", "Gemini", "Existing requirements.")
    notes = merge_handoff(notes, "Codex", "Old implementation summary.")
    dialog = SharedContextDialog(None, "Project planning", notes)
    dialog.tabs.setCurrentIndex(1)
    assert not dialog.save_button.isEnabled()
    dialog.handoff.setPlainText("Current implementation summary.")
    assert dialog.save_button.isEnabled()
    preview = dialog.preview.toPlainText()
    assert "Current implementation summary." in preview
    assert "Old implementation summary." not in preview
    assert "Existing requirements." in preview
    assert "Keep these project facts." in preview
    assert dialog.notes.toPlainText() == notes
    dialog.handoff.setPlainText("x" * 8001)
    assert not dialog.save_button.isEnabled()
    dialog.close()
    app.processEvents()
