"""Dedicated remote canvas: no project panels or outer navigation taking screen space."""

import sys

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget


class FullscreenDesktop(QDialog):
    def __init__(self, window):
        super().__init__(window, Qt.WindowType.Window)
        self.window = window
        self.view = window.desktop
        self.original_layout = self.view.parentWidget().layout()
        self.original_index = self.original_layout.indexOf(self.view)
        self.setWindowTitle("Remote desktop · F11 to exit")
        self.view.immersive = True
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.bar = QWidget()
        bar = QHBoxLayout(self.bar)
        self.control = QPushButton("Enable control")
        self.control.setCheckable(True)
        self.control.setEnabled(window.control_button.isEnabled())
        self.control.setChecked(self.view.control)
        self.control.toggled.connect(self.view.set_control)
        bar.addWidget(self.control)
        bar.addWidget(QLabel("Ctrl+Esc shows controls · Ctrl+Alt+Esc exits"))
        bar.addStretch()
        exit_button = QPushButton("Exit fullscreen · F11")
        exit_button.clicked.connect(self.close)
        bar.addWidget(exit_button)
        layout.addWidget(self.bar)
        self.original_layout.removeWidget(self.view)
        layout.addWidget(self.view, 1)
        self.view.control_changed.connect(self.control_status)
        self.control_status(self.view.control)
        QShortcut(QKeySequence("F11"), self, activated=self.close)
        prefix = "Meta+Alt+" if sys.platform == "darwin" else "Ctrl+Alt+"
        QShortcut(QKeySequence(prefix + "Escape"), self, activated=self.close)
        actions = {"Tab": ("cmd", "tab"), "W": ("cmd", "`"), "M": ("ctrl", "f2"), "D": ("ctrl", "f3")}
        if window.remote_platform == "Windows":
            actions = {"Tab": ("alt", "tab"), "W": ("alt", "f6"), "M": ("alt", "space"), "D": ("cmd", "t")}
        for key, chord in actions.items():
            QShortcut(
                QKeySequence(prefix + key), self, activated=lambda keys=chord: self.view.send_chord(keys)
            )
        self.restored = False
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)

    def control_status(self, enabled):
        self.control.blockSignals(True)
        self.control.setChecked(enabled)
        self.control.setText("Release control" if enabled else "Enable control")
        self.control.blockSignals(False)
        self.bar.setVisible(not enabled)

    def reject(self):
        if not self.view.control:
            self.close()

    def closeEvent(self, event):
        if not self.restored:
            self.restored = True
            self.view.immersive = False
            self.view.set_control(False)
            self.view.control_changed.disconnect(self.control_status)
            self.layout().removeWidget(self.view)
            self.original_layout.insertWidget(self.original_index, self.view, 1)
            self.view.show()
            self.window.fullscreen_desktop = False
            self.window.fullscreen_window = None
        event.accept()
