"""Build a local ad hoc signed Apple Silicon app. Requires .[packaging]."""

import argparse
import plistlib
import subprocess
import sys
from pathlib import Path

from presidential_link import __version__

root = Path(__file__).resolve().parent.parent
parser = argparse.ArgumentParser()
parser.add_argument("--distpath", type=Path, default=root / "dist")
destination = parser.parse_args().distpath.resolve()
subprocess.run(
    [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--distpath",
        str(destination),
        "--windowed",
        "--onedir",
        "--name",
        "Presidential Link",
        "--osx-bundle-identifier",
        "com.presidentiallink.personal",
        "--collect-submodules",
        "aiortc",
        "--collect-submodules",
        "av",
        "--collect-all",
        "mss",
        "--hidden-import",
        "pynput.keyboard._darwin",
        "--hidden-import",
        "pynput.mouse._darwin",
        "--hidden-import",
        "pyperclip",
        "--hidden-import",
        "presidential_link.agent",
        str(root / "scripts/desktop_entry.py"),
    ],
    cwd=root,
    check=True,
)
bundle = destination / "Presidential Link.app"
info_file = bundle / "Contents/Info.plist"
with info_file.open("rb") as stream:
    info = plistlib.load(stream)
info.update(CFBundleShortVersionString=__version__, CFBundleVersion=__version__)
with info_file.open("wb") as stream:
    plistlib.dump(info, stream)
subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(bundle)], check=True)
