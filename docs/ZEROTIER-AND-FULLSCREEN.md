# v0.5: parallel network routes and fullscreen

## Current readiness

ZeroTier is an optional network alongside Tailscale. Its installer was downloaded from the official ZeroTier site, and macOS verified its Developer ID Installer signature and notarization. Network membership and real ZeroTier latency require user-created private network ID and authorization of both devices. Do not interpret the software tests as a successful ZeroTier connection.

## Join and keep both networks

1. Install/open ZeroTier on both Macs. Its GUI may require administrator approval. Create one private network in ZeroTier Central, join it on both Macs, and authorize both device IDs. Do not enable default-route/global-route takeover for this test. Keep Tailscale running.
2. Find the mini's assigned ZeroTier IPv4. Install v0.5 on the mini, preserving its existing application state and certificates. Stop only the verified original Presidential Link host before replacing/restarting it. Keep other work intact.
3. Start one host bound to both existing Tailscale and new ZeroTier addresses:

```sh
"/Applications/Presidential Link.app/Contents/MacOS/Presidential Link" --agent --listen HOST_TAILSCALE_IP --also-listen HOST_ZEROTIER_IP --port 9417 --root "$HOME" --name "Primary Mac Host"
```

The addresses must exist on the mini. No public/wildcard binding is necessary. All listeners share the same identity, certificate, controller authorization and agent state. If any bind fails, startup aborts before loading/recovering host jobs or emitting a pairing code.

Alternatively, Host & settings has Additional bind IPs; managed hosts preserve these settings. Restart is explicit and ends host sessions. Existing external Terminal hosts are managed separately.

4. In v0.5 on the MacBook select the saved mini, then **Network routes → Add & verify address**. Enter `https://MINI_ZEROTIER_IP:9417`, labeled ZeroTier. The app requires the already-saved certificate and authenticated device ID before saving. It does not pair a new device or replace credentials.
5. **Compare routes** measures three authenticated control pings per route. **Use selected route** re-verifies the route and explicitly reconnects. Active transfers must finish/cancel first. Both addresses remain saved. Existing task rooms retain their original addresses; start new rooms after changing networks if required.

Control RTT is not input-to-display latency. ZeroTier can also relay; compare actual results before choosing a preferred route. There is no automatic route failover in this release.

## Fullscreen remote canvas

Workspace → Desktop → **Fullscreen** (or F11) opens a dedicated remote-screen view. Project panels, sidebar and other outer chrome stay behind it. The full captured image is fitted without cropping, including remote menu/Dock edges. A small bar retains Enable/Release control and Exit fullscreen. F11 or Ctrl+Alt+Escape exits; Ctrl+Escape releases input. Exit restores the same live canvas to its original workspace and releases held input.

An unplugged monitor is still unavailable; fullscreen enlarges the display macOS currently captures, not an absent physical monitor. The remote Dock may require moving the pointer to its edge if auto-hide is enabled on the mini.

## Validation scope

Automated tests cover fullscreen entry/exit and canvas restoration, pinned certificate/device checks for alternate routes, and host-startup collision handling. The packaged smoke check verifies two loopback listeners with shared identity and authorization. Physical ZeroTier route comparison remains pending network membership, both devices being online, and host deployment.

## Physical ZeroTier check — November 19, 2026

Both verified nodes were authorized and joined a private ZeroTier network (`<ZEROTIER_NETWORK_ID>`). Five ICMP probes averaged 10.0 ms with no loss; the peer table reported DIRECT. Existing-certificate TLS, existing controller authentication, device identity and monitoring were verified through `https://<HOST_ZEROTIER_IP>:9417`; five control RPCs had a 10.0 ms median. The comparison Tailscale control median was 61.8 ms on that local network, not an away-from-home network. No away-from-home performance guarantee is established.

Two active provider terminals prevented a host restart during testing. To preserve them, a temporary bounded asyncio TCP forwarder (`scripts/mini_zerotier_forward.py`) was used to bind `<HOST_ZEROTIER_IP>:9417` and forward opaque TLS bytes locally to the existing host at `<HOST_TAILSCALE_IP>:9417`. It does not terminate TLS, change pairing or start a second agent. Its PID/log are `zt-forward.pid` / `zt-forward.log` in the private state folder. It is not a login/boot service.

Before a future native v0.5 dual-listener upgrade, finish active coding work, verify the PID still refers to this forwarder, then stop it to free the ZeroTier listener. Stop/restart only the verified original host, preserving its state. Do not run two agent instances against the same state. The forwarded control connection does not force a particular WebRTC ICE candidate; desktop media routing/performance needs a separate test.

Both routes are saved for the paired mini. If an already-open controller has cached the older device record, use Network routes → Add & verify address with the ZeroTier URL, then Use selected route. This explicit UI action saves the selection in the live controller without interrupting host coding sessions.
