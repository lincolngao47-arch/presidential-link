#!/bin/zsh
set -eu
cd "${0:A:h:h}"
link_python="${PRESIDENTIAL_LINK_PYTHON:-python3}"
"$link_python" -c 'import sys; assert sys.version_info >= (3, 11), "Install Python 3.11 or newer from python.org, then run setup again."'
"$link_python" -m venv .venv
.venv/bin/python -m pip install -e .
echo "Ready. Open Launch.command to start Presidential Link."

