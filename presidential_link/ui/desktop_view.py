from __future__ import annotations

import sys
import time

from PySide6.QtCore import QEvent, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter
from PySide6.QtWidgets import QWidget

PHYSICAL_CONTROL = (
    Qt.KeyboardModifier.MetaModifier if sys.platform == "darwin" else Qt.KeyboardModifier.ControlModifier
)
REMOTE_ACTION_MODIFIERS = PHYSICAL_CONTROL | Qt.KeyboardModifier.AltModifier


class DesktopView(QWidget):
    input = Signal(object)
    control_changed = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.image = QImage()
        self.message = "Your desktop, one connection away"
        self.detail = "Start a stream to see this device. Enable control when you're ready."
        self.control = False
        self.last_move = 0
        self.active_buttons = set()
        self.immersive = False
        self.key_map = {}
        self.setMinimumHeight(260)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_InputMethodEnabled, True)

    def set_frame(self, data):
        raw, width, height = data
        self.image = QImage(raw, width, height, width * 3, QImage.Format.Format_RGB888).copy()
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#0c1016"))
        if not self.image.isNull():
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(self.frame_rect(), self.image)
        else:
            painter.setPen(QColor("#3a5147"))
            rect = QRectF(self.width() / 2 - 38, self.height() / 2 - 90, 76, 48)
            painter.drawRoundedRect(rect, 6, 6)
            painter.drawLine(
                int(self.width() / 2), int(rect.bottom()), int(self.width() / 2), int(rect.bottom() + 12)
            )
            painter.drawLine(
                int(self.width() / 2 - 15),
                int(rect.bottom() + 12),
                int(self.width() / 2 + 15),
                int(rect.bottom() + 12),
            )
            painter.setPen(QColor("#e1e9e4"))
            painter.setFont(QFont("", 17))
            painter.drawText(self.rect().adjusted(20, 10, -20, 0), Qt.AlignmentFlag.AlignCenter, self.message)
            painter.setFont(QFont("", 11))
            painter.setPen(QColor("#8a99a9"))
            painter.drawText(
                self.rect().adjusted(30, 80, -30, 0),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                self.detail,
            )

    def frame_rect(self):
        if self.image.isNull():
            return QRectF()
        size = self.image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        return QRectF(
            (self.width() - size.width()) / 2,
            (self.height() - size.height()) / 2,
            size.width(),
            size.height(),
        )

    def frame_position(self, position, *, clamp=False):
        target = self.frame_rect()
        if target.isEmpty() or (not clamp and not target.contains(position)):
            return {}
        return {
            "x": max(0.0, min(1.0, (position.x() - target.x()) / target.width())),
            "y": max(0.0, min(1.0, (position.y() - target.y()) / target.height())),
        }

    def set_control(self, enabled):
        self.control = enabled
        self.active_buttons.clear()
        self.key_map.clear()
        self.control_changed.emit(enabled)
        self.input.emit({"type": "control", "enabled": enabled})
        if enabled:
            self.setFocus()

    def mouseMoveEvent(self, event):
        position = self.frame_position(event.position(), clamp=self.immersive)
        if not self.control or not position:
            return
        now = time.monotonic()
        if now - self.last_move < 0.008:
            return
        self.last_move = now
        self.input.emit({"type": "move", **position})

    def mousePressEvent(self, event):
        self.setFocus()
        if self.control:
            self._button(event, True)

    def mouseReleaseEvent(self, event):
        if self.control:
            self._button(event, False)

    def _button(self, event, down):
        name = {
            Qt.MouseButton.LeftButton: "left",
            Qt.MouseButton.RightButton: "right",
            Qt.MouseButton.MiddleButton: "middle",
        }.get(event.button())
        if not name:
            return
        position = self.frame_position(event.position(), clamp=self.immersive and not down)
        if down:
            if not position:
                return
            self.active_buttons.add(name)
        elif name in self.active_buttons:
            self.active_buttons.remove(name)
        else:
            return
        self.input.emit({"type": "button", "button": name, "down": down, **position})

    def wheelEvent(self, event):
        if self.control:
            self.input.emit(
                {
                    "type": "scroll",
                    "x": round(event.angleDelta().x() / 120),
                    "y": round(event.angleDelta().y() / 120),
                }
            )
            event.accept()

    def _key(self, event):
        keys = {
            Qt.Key.Key_Return: "enter",
            Qt.Key.Key_Enter: "enter",
            Qt.Key.Key_Backspace: "backspace",
            Qt.Key.Key_Tab: "tab",
            Qt.Key.Key_Escape: "esc",
            Qt.Key.Key_Space: "space",
            Qt.Key.Key_Up: "up",
            Qt.Key.Key_Down: "down",
            Qt.Key.Key_Left: "left",
            Qt.Key.Key_Right: "right",
            Qt.Key.Key_Control: "cmd" if sys.platform == "darwin" else "ctrl",
            Qt.Key.Key_Shift: "shift",
            Qt.Key.Key_Alt: "alt",
            Qt.Key.Key_Meta: "ctrl" if sys.platform == "darwin" else "cmd",
            Qt.Key.Key_Delete: "delete",
            Qt.Key.Key_Home: "home",
            Qt.Key.Key_End: "end",
            Qt.Key.Key_PageUp: "page_up",
            Qt.Key.Key_PageDown: "page_down",
        }
        if Qt.Key.Key_F1 <= event.key() <= Qt.Key.Key_F20:
            return "f" + str(event.key() - Qt.Key.Key_F1 + 1)
        if event.key() in keys:
            return keys[event.key()]
        if Qt.Key.Key_A <= event.key() <= Qt.Key.Key_Z:
            return chr(event.key()).lower()
        return event.text() if len(event.text()) == 1 else None

    def event(self, event):
        if event.type() == QEvent.Type.ShortcutOverride and self.control:
            # Reserve local escape hatches and the fullscreen remote-action shortcuts.
            modifiers = event.modifiers()
            release = event.key() == Qt.Key.Key_Escape and modifiers == PHYSICAL_CONTROL
            action = (
                self.immersive
                and modifiers == REMOTE_ACTION_MODIFIERS
                and event.key()
                in {
                    Qt.Key.Key_Escape,
                    Qt.Key.Key_Tab,
                    Qt.Key.Key_W,
                    Qt.Key.Key_M,
                    Qt.Key.Key_D,
                }
            )
            if not (event.key() == Qt.Key.Key_F11 or action or release):
                event.accept()
                return True
        return super().event(event)

    def focusNextPrevChild(self, next):
        if self.control:
            return False
        return super().focusNextPrevChild(next)

    def send_chord(self, keys):
        if not self.control:
            return
        self.input.emit({"type": "release"})
        self.key_map.clear()
        for key in keys:
            self.input.emit({"type": "key", "key": key, "down": True})
        for key in reversed(keys):
            self.input.emit({"type": "key", "key": key, "down": False})
        self.setFocus()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and event.modifiers() == PHYSICAL_CONTROL:
            self.set_control(False)
            event.accept()
            return
        if self.control:
            key = self._key(event)
            if key:
                self.key_map[event.key()] = key
                self.input.emit({"type": "key", "key": key, "down": True})
            event.accept()

    def keyReleaseEvent(self, event):
        if self.control and not event.isAutoRepeat():
            key = self.key_map.pop(event.key(), None)
            if key:
                self.input.emit({"type": "key", "key": key, "down": False})
            event.accept()

    def focusOutEvent(self, event):
        self.input.emit({"type": "release"})
        self.active_buttons.clear()
        self.key_map.clear()
        super().focusOutEvent(event)

    def inputMethodEvent(self, event):
        if self.control and event.commitString():
            self.input.emit({"type": "text", "text": event.commitString()})
        event.accept()
