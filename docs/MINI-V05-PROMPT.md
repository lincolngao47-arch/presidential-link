# Mini v0.5 / ZeroTier setup prompt

Paste into Codex on the mini after the private network ID is available.

```text
Configure ZeroTier alongside the existing Tailscale connection, preserving all Presidential Link state, trusted-controller credentials, certificates and existing project files.

The MacBook sent ZeroTier One.pkg and the Presidential-Link-0.5.0 macOS/source archives through Taildrop. Check Downloads; if needed receive with `tailscale file get --conflict=rename "$HOME/Downloads"`. Do not invent files if a transfer has not completed.

Install the official signed/notarized ZeroTier package. Request necessary local administrator/system approval without asking for a password in chat. Join the private network ID supplied by me, without default/global route takeover. Report the mini's node ID for authorization in ZeroTier Central. Do not assume joined means authorized. Keep Tailscale enabled.

Once authorized and assigned an address, report its ZeroTier IPv4. Identify the verified existing Presidential Link listener. When ready to upgrade, stop only that host (this disconnects remote desktop and ends its terminals/jobs), install v0.5 from the transferred archive preserving state, and restart one host with BOTH interfaces:

"/Applications/Presidential Link.app/Contents/MacOS/Presidential Link" --agent --listen HOST_TAILSCALE_IP --also-listen HOST_ZEROTIER_IP --port 9417 --root "$HOME" --name "Primary Mac Host"

Keep that Terminal open. Do not revoke trust or regenerate certificates. Verify both listeners, installed version and certificate consistency. If any step needs human approval or a missing archive/network ID, report it precisely instead of claiming success. Do not launch model sessions to test collaboration.

On the MacBook, the existing paired mini can then use Network routes → Add & verify address → https://ACTUAL_MINI_ZEROTIER_IP:9417. Compare both routes before selecting one. This update does not create an unplugged monitor or promise lower latency.
```
