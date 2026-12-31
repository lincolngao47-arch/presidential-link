"""Review project handoffs before importing them into a conversation."""

from __future__ import annotations

import re
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QPlainTextEdit,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..chats import CONTEXT_LIMIT
from .components import button, label, row

PROVIDERS = {"Codex": "codex", "Gemini": "gemini"}
HANDOFF_PROMPT = (
    "Prepare a Markdown handoff for another agent working on this project. "
    "Use project information from this chat and relevant project memory you can actually access. "
    "Include the goal, what is built, decisions and constraints, verified status, next actions, "
    "and open questions. Mark uncertainty. Omit credentials, personal details, and unrelated work. "
    "Keep the handoff under 3,000 characters. Return only the handoff."
)


def merge_handoff(notes, provider, handoff):
    handoff = handoff.strip()
    if not handoff:
        raise ValueError("Open a handoff file or paste text to preview.")
    if "<!-- presidential-link:" in handoff:
        raise ValueError("Remove existing Presidential Link markers from the handoff text.")
    key = PROVIDERS[provider]
    start = f"<!-- presidential-link:{key}:begin -->"
    end = f"<!-- presidential-link:{key}:end -->"
    section = f"{start}\n## {provider} handoff\n\n{handoff}\n{end}"
    matches = list(re.finditer(rf"(?ms)^{re.escape(start)}\n.*?^{re.escape(end)}(?=\n|$)", notes))
    if notes.count(start) != len(matches) or notes.count(end) != len(matches) or len(matches) > 1:
        raise ValueError("This provider’s saved section is incomplete or duplicated. Review it under Edit notes.")
    if matches:
        match = matches[0]
        return notes[: match.start()] + section + notes[match.end() :]
    return f"{notes.rstrip()}\n\n{section}" if notes.strip() else section


class SharedContextDialog(QDialog):
    def __init__(self, parent, title, notes):
        super().__init__(parent)
        self.setWindowTitle("Shared context")
        self.resize(690, 550)
        layout = QVBoxLayout(self)
        heading = label("", wrap=True)
        heading.setText(f"Project context for {title}")
        heading.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(heading)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.notes = QPlainTextEdit(notes)
        self.notes.setAccessibleName("Saved shared context")
        self.notes.setPlaceholderText("Project facts and preferences agents should remember")
        self.tabs.addTab(self.notes, "Edit notes")

        handoff_tab = QWidget()
        handoff_layout = QVBoxLayout(handoff_tab)
        self.provider = QComboBox()
        self.provider.setAccessibleName("Handoff provider")
        self.provider.addItems(PROVIDERS)
        handoff_layout.addLayout(
            row(
                self.provider,
                button("Open file…", self.open_handoff),
                button("Copy handoff prompt", self.copy_prompt),
                stretch=True,
            )
        )
        self.handoff = QPlainTextEdit()
        self.handoff.setAccessibleName("Handoff text")
        self.handoff.setPlaceholderText("Paste the project handoff from Codex or Gemini")
        handoff_layout.addWidget(self.handoff, 1)
        handoff_layout.addWidget(label("Shared context after import"))
        self.preview = QPlainTextEdit()
        self.preview.setAccessibleName("Proposed shared context")
        self.preview.setReadOnly(True)
        handoff_layout.addWidget(self.preview, 2)
        self.tabs.addTab(handoff_tab, "Import handoff")
        self.status = label("", wrap=True)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.save_button = buttons.button(QDialogButtonBox.StandardButton.Save)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.tabs.currentChanged.connect(self.update_preview)
        self.notes.textChanged.connect(self.update_preview)
        self.handoff.textChanged.connect(self.update_preview)
        self.provider.currentTextChanged.connect(self.update_preview)
        self.result_notes = notes
        self.update_preview()

    def copy_prompt(self):
        QApplication.clipboard().setText(HANDOFF_PROMPT)
        self.status.setText(f"Prompt copied. Paste it into your project chat in {self.provider.currentText()}.")

    def open_handoff(self):
        filename, _ = QFileDialog.getOpenFileName(
            self, "Open a project handoff", "", "Text and Markdown (*.txt *.md *.markdown)"
        )
        if not filename:
            return
        try:
            with Path(filename).open("rb") as stream:
                contents = stream.read(32769)
            if len(contents) > 32768:
                raise ValueError("Choose a project handoff under 32 KB.")
            self.handoff.setPlainText(contents.decode("utf-8-sig"))
        except (OSError, UnicodeError, ValueError):
            self.status.setText("Choose a readable UTF-8 text or Markdown handoff under 32 KB.")

    def update_preview(self):
        notes = self.notes.toPlainText().strip()
        importing = self.tabs.currentIndex() == 1
        self.save_button.setText("Import and save" if importing else "Save")
        if importing:
            try:
                notes = merge_handoff(notes, self.provider.currentText(), self.handoff.toPlainText())
            except ValueError as exc:
                self.preview.clear()
                self.status.setText(str(exc))
                self.save_button.setEnabled(False)
                return
            self.preview.setPlainText(notes)
        self.result_notes = notes
        within_limit = len(notes) <= CONTEXT_LIMIT
        self.status.setText(
            f"{len(notes):,} / {CONTEXT_LIMIT:,} characters"
            + ("" if within_limit else " · Shorten the notes or handoff to save.")
        )
        self.save_button.setEnabled(within_limit)
