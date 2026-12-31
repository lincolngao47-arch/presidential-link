import asyncio
from types import SimpleNamespace

from PIL import Image


def test_click_position_is_sent_before_button_despite_queued_motion():
    import json

    from presidential_link.client import Remote

    sent = []
    channel = SimpleNamespace(
        readyState="open", bufferedAmount=65536, send=lambda data: sent.append(json.loads(data))
    )
    client = SimpleNamespace(channel=channel, positioned_buttons=False)
    Remote.send_input(client, {"type": "move", "x": 0, "y": 0})
    click = {"type": "button", "button": "left", "down": True, "x": 0.25, "y": 0.75}
    Remote.send_input(client, click)
    assert sent == [{"type": "move", "x": 0.25, "y": 0.75}, click]
    client.positioned_buttons = True
    sent.clear()
    Remote.send_input(client, click)
    assert sent == [click]


async def test_real_webrtc_video_and_input_channel(linked, monkeypatch):
    import aioice.ice
    import mss

    import presidential_link.agent as module
    from presidential_link import screen

    _, client, _ = linked

    class SyntheticCapture:
        monitors = [{}, {"left": 0, "top": 0, "width": 640, "height": 360}]

        def grab(self, monitor):
            image = Image.new("RGB", (640, 360), (32, 160, 96))
            return SimpleNamespace(size=image.size, bgra=image.tobytes("raw", "BGRX"))

        def close(self):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

    received_input = asyncio.Event()
    messages = []

    class FakeInput:
        def __init__(self, track):
            pass

        def apply(self, raw):
            messages.append(raw)
            received_input.set()

        def release_all(self):
            pass

    monkeypatch.setattr(mss, "mss", SyntheticCapture)
    # Bind real UDP sockets to loopback, independent of VPN/firewall interface routing.
    monkeypatch.setattr(aioice.ice, "get_host_addresses", lambda **kwargs: ["127.0.0.1"])
    monkeypatch.setattr(module, "capabilities", lambda: {"screen": True, "control": True})
    monkeypatch.setattr(screen, "InputController", FakeInput)
    frame = asyncio.Event()
    frames = []
    channel_ready = asyncio.Event()

    def notify(kind, value):
        if kind == "frame":
            frames.append(value)
            frame.set()
        if kind == "desktop_state" and value == "connected":
            channel_ready.set()

    client.notify = notify
    await client.connect()
    await client.desktop(width=640, fps=15)
    await asyncio.wait_for(frame.wait(), 15)
    assert frames[0][1:] == (640, 360)
    assert len(frames[0][0]) == 640 * 360 * 3
    await asyncio.wait_for(channel_ready.wait(), 5)
    ready = asyncio.Event()
    if client.channel.readyState == "open":
        ready.set()
    else:
        client.channel.on("open", lambda: ready.set())
    await asyncio.wait_for(ready.wait(), 5)
    client.send_input({"type": "key", "key": "a", "down": True})
    await asyncio.wait_for(received_input.wait(), 5)
    assert '"key": "a"' in messages[0]
    await client.stop_desktop()
