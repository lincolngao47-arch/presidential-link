from __future__ import annotations

import asyncio
import threading
from concurrent.futures import CancelledError

from PySide6.QtCore import QMimeData, QObject, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QDrag
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QVBoxLayout,
)


class Worker(QObject):
    result = Signal(int, object, object)
    notification = Signal(str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.loop = asyncio.new_event_loop()
        self.callbacks = {}
        self.counter = 0
        self.thread = threading.Thread(target=self._run, daemon=True, name="link-network")
        self.thread.start()
        self.result.connect(self._deliver)

    def _run(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()
        tasks = asyncio.all_tasks(self.loop)
        for task in tasks:
            task.cancel()
        self.loop.run_until_complete(asyncio.gather(*tasks, return_exceptions=True))
        self.loop.run_until_complete(self.loop.shutdown_asyncgens())
        self.loop.close()

    def submit(self, coroutine, success=None, failure=None):
        self.counter += 1
        identity = self.counter
        self.callbacks[identity] = (success, failure)
        future = asyncio.run_coroutine_threadsafe(coroutine, self.loop)

        def finished(done):
            try:
                self.result.emit(identity, done.result(), None)
            except BaseException as exc:
                self.result.emit(identity, None, exc)

        future.add_done_callback(finished)
        return future

    @Slot(int, object, object)
    def _deliver(self, identity, value, error):
        success, failure = self.callbacks.pop(identity, (None, None))
        if error is not None:
            if failure and not isinstance(error, (CancelledError, asyncio.CancelledError)):
                failure(str(error))
        elif success:
            success(value)

    def shutdown(self):
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=4)


def label(text, name=None, wrap=False):
    widget = QLabel(text)
    if name:
        widget.setObjectName(name)
    widget.setWordWrap(wrap)
    return widget


def button(text, callback=None, primary=False):
    widget = QPushButton(text)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    if primary:
        widget.setObjectName("primary")
    if callback:
        widget.clicked.connect(callback)
    return widget


def row(*widgets, stretch=False):
    layout = QHBoxLayout()
    layout.setSpacing(10)
    for widget in widgets:
        if isinstance(widget, str):
            widget = label(widget)
        layout.addWidget(widget)
    if stretch:
        layout.addStretch()
    return layout


def card():
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(20, 18, 20, 18)
    layout.setSpacing(12)
    return frame, layout


class FileTable(QTableWidget):
    files_dropped = Signal(object)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event):
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            self.files_dropped.emit(paths)
            event.acceptProposedAction()

    def startDrag(self, actions):
        item = self.item(self.currentRow(), 0)
        path = item.data(Qt.ItemDataRole.UserRole) if item else None
        if isinstance(path, str):
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(path)])
            drag = QDrag(self)
            drag.setMimeData(mime)
            drag.exec(Qt.DropAction.CopyAction)


def table(headers, files=False):
    widget = FileTable(0, len(headers)) if files else QTableWidget(0, len(headers))
    widget.setHorizontalHeaderLabels(headers)
    widget.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    widget.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    widget.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    widget.verticalHeader().hide()
    widget.verticalHeader().setDefaultSectionSize(42)
    widget.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    widget.setAlternatingRowColors(True)
    return widget


def format_bytes(value):
    value = float(value)
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}"
        value /= 1024


def clear_layout(layout):
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().deleteLater()
        elif item.layout():
            clear_layout(item.layout())
