# Set up Presidential Link on Windows

Copy the v0.6.0 source ZIP to the Windows workstation. Paste the following into Codex **on the workstation**.

```text
Install and test Presidential Link on this Windows GPU workstation. My laptop is the controller and my primary home server coordinates development tasks. Preserve existing projects, CLI credentials, Tailscale settings, and Presidential Link state.

1. Locate Presidential-Link-0.6.0-source.zip in Downloads or in this workspace. Extract it to a stable user-owned directory. Read README.md and scripts/Setup.ps1, Start-Controller.ps1, Start-Agent.ps1, and check_host.py. Do not guess the archive location or a download URL if it is missing.
2. Check Python 3.11+ and Git. Run scripts\Setup.ps1 to create the project-local .venv. If script execution is blocked, use the direct Python commands in README.md and keep machine-wide policy. Verify the package reports 0.6.0 and run pip check. Use trusted official installers for missing prerequisites. Let me complete interactive admin or sign-in prompts on this PC.
3. Check Tailscale and obtain this PC's Tailscale IPv4. Keep Tailscale enabled. If I also want ZeroTier, join private network <YOUR_ZEROTIER_NETWORK_ID> without default-route takeover, tell me this PC's ZeroTier node ID so I can authorize it, and wait for its assigned IP. Tailscale alone is sufficient for first pairing.
4. Check port 9417 and avoid replacing an active host or ending coding jobs without my agreement. Start one Presidential Link agent in a visible PowerShell window under my logged-in interactive Windows user. Bind to this PC's Tailscale IP and share only my chosen project parent directory. If both networks are ready, pass --also-listen with the PC's ZeroTier IP to the same agent. Use the exact command below with real values. Keep the host window open.

   .\.venv\Scripts\python.exe -m presidential_link.agent --listen TAILSCALE_IPV4 --port 9417 --root 'C:\path\to\projects' --name 'Windows Workstation' --pair

5. If Windows Firewall blocks it, scope the inbound rule to TCP 9417 on the private interface and the MacBook's private VPN IP. Keep the firewall enabled and keep the service off public interfaces. Report the address and complete SHA-256 fingerprint. Show the temporary pairing code on this workstation. On the MacBook I will use Pair device and verify the fingerprint.
6. After authenticated pairing, verify monitoring, nvidia-smi, and Codex CLI version. Verify one temporary file round trip using SHA-256 and one non-destructive terminal command. Test streaming and click location in a temporary window on the regular logged-in Windows desktop. UAC and the Windows sign-in screen are separate from normal desktop control.
7. Register a Windows specialist and reviewer under Device teams if supported. Record GPU discovery and CLI discovery as capability checks. Do not launch provider models, spend API credits, or claim live cross-device collaboration until I ask for that test. Keep work in mapped project clones or isolated worktrees.

Report the install path, host version, listen addresses, certificate fingerprint, checks that actually passed, and any manual action still needed. No indefinite polling.
```
