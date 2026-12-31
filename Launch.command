#!/bin/zsh
set -eu
cd "${0:A:h}"
if [[ -x .venv/bin/python ]]; then
  exec .venv/bin/python -m presidential_link.app
elif [[ -x .venv-clean/bin/python ]]; then
  exec .venv-clean/bin/python -m presidential_link.app
else
  echo "Run scripts/Setup.command first to install the project environment."
  read -r "?Press Return to close."
fi

