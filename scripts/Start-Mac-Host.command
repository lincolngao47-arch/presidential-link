#!/bin/zsh
set -eu
cd "${0:A:h:h}"
link_tailscale="$(command -v tailscale || true)"
if [[ -z "$link_tailscale" && -x /Applications/Tailscale.app/Contents/MacOS/Tailscale ]]; then
  link_tailscale=/Applications/Tailscale.app/Contents/MacOS/Tailscale
fi
if [[ -z "$link_tailscale" ]]; then
  echo "Install Tailscale and sign in to the same account as your controller first."
  read -r "?Press Return to close."
  exit 1
fi
link_ip="$("$link_tailscale" ip -4)"
if [[ -z "$link_ip" ]]; then
  echo "Connect Tailscale, then run this script again."
  exit 1
fi
link_bundle="/Applications/Presidential Link.app/Contents/MacOS/Presidential Link"
if [[ ! -x "$link_bundle" ]]; then
  link_bundle="$PWD/dist/Presidential Link.app/Contents/MacOS/Presidential Link"
fi
if [[ -x "$link_bundle" ]]; then
  exec "$link_bundle" --agent --listen "$link_ip" --root "$HOME" --name "$(scutil --get ComputerName)" --pair
elif [[ -x .venv/bin/python ]]; then
  exec .venv/bin/python -m presidential_link.agent --listen "$link_ip" --root "$HOME" --pair
else
  echo "Install Presidential Link.app in Applications or run scripts/Setup.command first."
  read -r "?Press Return to close."
  exit 1
fi
