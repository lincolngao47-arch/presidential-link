# Pair the MacBook controller and Mac mini

## Current progress

Tailscale was connected on the MacBook during setup. The Mac mini was online and its SSH service was reachable. The Presidential Link agent was not listening. No SSH credentials or known host keys were present on this controller, and remote authentication to the mini was unavailable. **The devices are not yet paired.** No network-accessible Presidential Link host was started on the MacBook.

The mini's discovered address is saved as a pending setup record on this controller, outside the repository. It pre-fills the Pair device dialog. This record is not a trusted-device credential.

## When terminal access to the mini is available

1. Copy the v0.4 macOS application ZIP to the mini, extract it, and place **Presidential Link.app** in **Applications**. Tailscale must be connected under the same account as the MacBook.
2. Open Presidential Link on the mini. Under **Host & settings**, enter its own Tailscale IPv4 address, choose a shared root such as your home folder, and click **Start host & pairing**. Leave that app running, or explicitly enable the option to keep its managed host running after the controller closes. This does not install a login/boot service.
3. Alternatively, use `scripts/Start-Mac-Host.command` from the source bundle. It discovers the local Tailscale IP and starts the installed app's host in a terminal. Keep that terminal open. It does not install a persistent background service.
4. On the MacBook, click **Pair device**. Use the mini's Tailscale address with port **9417**, then enter the one-use code from the mini. Compare the complete certificate fingerprint before accepting.
5. Connect. First test monitoring, files, and a terminal. For desktop control, grant Screen Recording and Accessibility to the host process on the mini, then restart it. Do not send your login password in chat.

The code is valid for ten minutes and one controller. Restart with pairing enabled to generate another code. A successful Tailscale connection alone is not a Presidential Link pairing.

## Connection quality

The connection observed during setup was relayed through Tailscale DERP. One network probe was about 500 ms; a direct path was not established during that probe. This is not an app input-to-display measurement. Pairing and terminals can still work over a relay, but the low-latency desktop goal needs a better route. Recheck `tailscale status` and `tailscale ping` after both ends are configured before judging streaming latency.

## Read-only readiness checks (v0.4)

On either host, run `scripts/check_host.py` using its project-local Python. Optional arguments: `--project /path/to/clone` and `--peer https://OTHER-HOST-IP:9417`. The report checks CLI discovery/version, Tailscale state, listening ports and declared skill dependencies without calling models, changing settings, or pairing. In the controller, use **Host & settings → Connection diagnostics**. **Use local Tailscale IP** fills only that machine’s bind address.

Record real device checks under **Devices → Device acceptance checks** after selecting the paired device. These are manual evidence notes, not generated success claims.
