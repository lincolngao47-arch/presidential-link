from __future__ import annotations

from html import escape

import pyte
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont, QGuiApplication, QKeySequence
from PySide6.QtWidgets import QTextEdit


class TerminalView(QTextEdit):
    input = Signal(str)
    resized = Signal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setFont(QFont("Menlo" if __import__("sys").platform == "darwin" else "Consolas", 12))
        self.setStyleSheet("QTextEdit { background: #0d1117; color: #dce5ef; border: none; padding: 12px; }")
        self.screen = pyte.HistoryScreen(110, 30, history=1000)
        self.stream = pyte.Stream(self.screen)
        self.setAcceptRichText(False)
        self.setPlaceholderText(
            "Open a terminal or launch Codex on this device.\nSessions stay on the host when you disconnect."
        )
        self.setInputMethodHints(Qt.InputMethodHint.ImhNoPredictiveText)
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self.context_menu)

    def context_menu(self, point):
        menu = self.createStandardContextMenu()
        action = menu.addAction("Paste to remote terminal")
        action.triggered.connect(lambda: self.input.emit(QGuiApplication.clipboard().text()))
        menu.exec(self.mapToGlobal(point))

    def feed(self, text):
        self.stream.feed(text)
        self.render_screen()

    def reset(self, text=""):
        self.screen.reset()
        self.stream.feed(text)
        self.render_screen()

    def render_screen(self):
        # Render ANSI colors and cursor; OSC clipboard/title escapes are never executed.
        palette = {
            "default": "#dce5ef",
            "black": "#27313e",
            "red": "#ed8b92",
            "green": "#a9dfb5",
            "brown": "#e5cf8e",
            "blue": "#8dbcf0",
            "magenta": "#c9a8e8",
            "cyan": "#8ed7df",
            "white": "#e8edf3",
            "brightblack": "#8190a3",
            "brightred": "#ffabb2",
            "brightgreen": "#c3f2cc",
            "brightyellow": "#f5dfa0",
            "brightblue": "#b3d3ff",
            "brightmagenta": "#e0c8ff",
            "brightcyan": "#b0f3f9",
            "brightwhite": "#ffffff",
        }

        def color(value, background=False):
            if value == "default" and background:
                return "#0d1117"
            if value in palette:
                return palette[value]
            if len(value) == 6 and all(c in "0123456789abcdefABCDEF" for c in value):
                return "#" + value
            return "#dce5ef"

        lines = []
        for y in range(self.screen.lines):
            spans, previous, chunk = [], None, ""
            for x in range(self.screen.columns):
                cell = self.screen.buffer[y][x]
                fg, bg = color(cell.fg), color(cell.bg, True)
                if cell.reverse:
                    fg, bg = bg, fg
                if (x, y) == (self.screen.cursor.x, self.screen.cursor.y) and self.hasFocus():
                    bg, fg = "#badcc8", "#102218"
                style = (fg, bg, cell.bold, cell.underscore)
                if style != previous and chunk:
                    spans.append(self._span(chunk, previous))
                    chunk = ""
                previous = style
                chunk += cell.data or " "
            if chunk:
                spans.append(self._span(chunk, previous))
            lines.append("".join(spans))
        scroll = self.verticalScrollBar().value()
        self.setHtml(
            '<pre style="white-space:pre; margin:0; font-family:monospace;">' + "\n".join(lines) + "</pre>"
        )
        self.verticalScrollBar().setValue(scroll)

    @staticmethod
    def _span(text, style):
        fg, bg, bold, underscore = style
        return f'<span style="color:{fg};background-color:{bg};font-weight:{700 if bold else 400};text-decoration:{"underline" if underscore else "none"}">{escape(text)}</span>'

    def keyPressEvent(self, event):
        # Cmd+C/Cmd+V on macOS; Ctrl+Shift+C/V on other platforms preserve terminal Ctrl+C.
        import sys

        if (
            sys.platform == "darwin"
            and event.matches(QKeySequence.StandardKey.Copy)
            or (
                event.modifiers() & Qt.KeyboardModifier.ControlModifier
                and event.modifiers() & Qt.KeyboardModifier.ShiftModifier
                and event.key() == Qt.Key.Key_C
            )
        ):
            self.copy()
            return
        if (
            sys.platform == "darwin"
            and event.matches(QKeySequence.StandardKey.Paste)
            or (
                event.modifiers() & Qt.KeyboardModifier.ControlModifier
                and event.modifiers() & Qt.KeyboardModifier.ShiftModifier
                and event.key() == Qt.Key.Key_V
            )
        ):
            self.input.emit(QGuiApplication.clipboard().text())
            return
        keys = {
            Qt.Key.Key_Return: "\r",
            Qt.Key.Key_Enter: "\r",
            Qt.Key.Key_Backspace: "\x7f",
            Qt.Key.Key_Tab: "\t",
            Qt.Key.Key_Escape: "\x1b",
            Qt.Key.Key_Up: "\x1b[A",
            Qt.Key.Key_Down: "\x1b[B",
            Qt.Key.Key_Right: "\x1b[C",
            Qt.Key.Key_Left: "\x1b[D",
            Qt.Key.Key_Home: "\x1b[H",
            Qt.Key.Key_End: "\x1b[F",
            Qt.Key.Key_Delete: "\x1b[3~",
            Qt.Key.Key_PageUp: "\x1b[5~",
            Qt.Key.Key_PageDown: "\x1b[6~",
        }
        if (
            event.modifiers() & Qt.KeyboardModifier.ControlModifier
            and Qt.Key.Key_A <= event.key() <= Qt.Key.Key_Z
        ):
            text = chr(event.key() - Qt.Key.Key_A + 1)
        else:
            text = keys.get(event.key(), event.text())
        if text:
            self.input.emit(text)

    def inputMethodEvent(self, event):
        if event.commitString():
            self.input.emit(event.commitString())
        event.accept()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        metrics = self.fontMetrics()
        cols = max(20, min(300, (self.viewport().width() - 30) // max(1, metrics.horizontalAdvance("M"))))
        rows = max(5, min(100, (self.viewport().height() - 24) // max(1, metrics.height())))
        self.screen.resize(rows, cols)
        self.resized.emit(cols, rows)
