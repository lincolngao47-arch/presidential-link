import socket
import subprocess
import sys


def test_occupied_port_cannot_emit_pairing_code_or_touch_state(tmp_path):
    state = tmp_path / "uncreated-state"
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "presidential_link.agent",
                "--listen",
                "127.0.0.1",
                "--port",
                str(port),
                "--state",
                str(state),
                "--root",
                str(tmp_path),
                "--pair",
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
    assert result.returncode != 0
    assert "Host did not start" in result.stderr
    assert "Pairing code (one use" not in result.stdout
    assert "Listening:" not in result.stdout
    assert not state.exists()
