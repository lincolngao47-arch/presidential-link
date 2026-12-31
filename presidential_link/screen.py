from __future__ import annotations

import asyncio
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction

from aiortc import VideoStreamTrack
from av import VideoFrame
from PIL import Image


class ScreenTrack(VideoStreamTrack):
    """One capture worker per track; no growing frame queue or stale-frame backlog."""

    def __init__(self, monitor: int = 1, width: int = 1920, fps: int = 30):
        super().__init__()
        self.monitor = monitor
        self.width = min(3840, max(640, width))
        self.fps = min(30, max(5, fps))
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="capture")
        self.capture = None
        self.geometry = None
        self.started = time.monotonic()
        self.last_frame = self.started

    def _grab(self):
        if self.capture is None:
            import mss

            if sys.platform == "darwin":
                from mss import darwin

                # Ask CoreGraphics for backing pixels on Retina/scaled displays.
                nominal = darwin.kCGWindowImageNominalResolution
                if self.width >= 2560:
                    darwin.IMAGE_OPTIONS &= ~nominal
                else:
                    darwin.IMAGE_OPTIONS |= nominal
            self.capture = mss.mss()
        monitors = self.capture.monitors
        if self.monitor < 1 or self.monitor >= len(monitors):
            raise ValueError("Display is unavailable")
        self.geometry = monitors[self.monitor]
        raw = self.capture.grab(self.geometry)
        image = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
        if image.width > self.width:
            height = int(image.height * self.width / image.width)
            resampling = Image.Resampling.LANCZOS if self.width >= 2560 else Image.Resampling.BILINEAR
            image = image.resize((self.width, height), resampling)
        # Encoders require even dimensions.
        image = image.crop((0, 0, image.width - image.width % 2, image.height - image.height % 2))
        return VideoFrame.from_image(image)

    async def prepare(self):
        await asyncio.get_running_loop().run_in_executor(self.pool, self._grab)

    async def recv(self):
        await asyncio.sleep(max(0, 1 / self.fps - (time.monotonic() - self.last_frame)))
        frame = await asyncio.get_running_loop().run_in_executor(self.pool, self._grab)
        now = time.monotonic()
        self.last_frame = now
        frame.pts = int((now - self.started) * 90000)
        frame.time_base = Fraction(1, 90000)
        return frame

    def stop(self):
        if self.readyState == "ended":
            return
        super().stop()
        if self.capture:
            self.pool.submit(self.capture.close)
        self.pool.shutdown(wait=False)


class InputController:
    def __init__(self, track: ScreenTrack):
        self.track = track
        self.keyboard = None
        self.mouse = None
        self.pressed = set()
        self.buttons = set()
        self.enabled = False
        self.button_position = None

    def _init(self):
        if self.keyboard is None:
            from pynput.keyboard import Controller as Keyboard
            from pynput.mouse import Controller as Mouse

            if sys.platform == "darwin":
                import Quartz

                controller = self

                class MacMouse(Mouse):
                    def _position_get(self):
                        if controller.button_position is not None:
                            return controller.button_position
                        point = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
                        return point.x, point.y

                Mouse = MacMouse
            self.keyboard, self.mouse = Keyboard(), Mouse()

    def display_position(self, data):
        geometry = self.track.geometry
        if not geometry:
            return None
        return tuple(
            geometry[origin] + min(0.9999, max(0, float(data[axis]))) * geometry[size]
            for axis, origin, size in (("x", "left", "width"), ("y", "top", "height"))
        )

    def apply(self, raw: str):
        data = json.loads(raw)
        if data.get("type") == "control":
            from .system import capabilities

            if data.get("enabled") and not capabilities()["control"]:
                raise PermissionError("Enable Accessibility permission on the host first")
            self.release_all()
            self.enabled = bool(data.get("enabled"))
            return
        if not self.enabled:
            return
        self._init()
        kind = data.get("type")
        if kind == "move":
            if (position := self.display_position(data)) is not None:
                self.mouse.position = position
        elif kind == "button":
            from pynput.mouse import Button

            button = {"left": Button.left, "right": Button.right, "middle": Button.middle}.get(
                data.get("button")
            )
            if button:
                if "x" in data and "y" in data:
                    self.button_position = self.display_position(data)
                try:
                    if self.button_position is not None and sys.platform != "darwin":
                        self.mouse.position = self.button_position
                    if data.get("down"):
                        self.mouse.press(button)
                        self.buttons.add(button)
                    else:
                        self.mouse.release(button)
                        self.buttons.discard(button)
                finally:
                    self.button_position = None
        elif kind == "scroll":
            self.mouse.scroll(
                max(-10, min(10, int(data.get("x", 0)))), max(-10, min(10, int(data.get("y", 0))))
            )
        elif kind == "key":
            from pynput.keyboard import Key

            name = str(data.get("key", ""))
            key = name if len(name) == 1 else getattr(Key, name, None)
            if key is not None:
                if data.get("down"):
                    self.keyboard.press(key)
                    self.pressed.add(key)
                else:
                    self.keyboard.release(key)
                    self.pressed.discard(key)
        elif kind == "text":
            self.keyboard.type(str(data.get("text", ""))[:16000])
        elif kind == "release":
            self.release_all()

    def release_all(self):
        if self.keyboard:
            for key in self.pressed:
                self.keyboard.release(key)
            for button in self.buttons:
                self.mouse.release(button)
        self.pressed.clear()
        self.buttons.clear()
