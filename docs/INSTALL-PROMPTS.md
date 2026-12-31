# Installation prompts — Presidential Link v0.4

Use each prompt in Codex on its target computer. The archives are local artifacts on the controller, not publicly hosted downloads. Transfer them using your existing trusted file-transfer method. An existing remote session works from away; otherwise setup waits until you can access the host. Being on different networks is supported through Tailscale after both ends are configured.

## Mac mini

Transfer `Presidential-Link-0.4.0-macOS-arm64.zip`. Also transfer `Presidential-Link-0.4.0-source.zip` for documentation and optional source diagnostics.

```text
Install and configure Presidential Link on this macOS host (e.g. Mac mini). Perform the installation and bounded checks, not just give instructions.

This is my main development host and initial task coordinator. My MacBook is the controller, on a different network. All are my personal devices. Codex is installed here. Preserve existing projects, provider credentials, Tailscale settings and Presidential Link state.

1. Locate the transferred Presidential-Link-0.4.0-macOS-arm64.zip and source archive in Downloads or this workspace. Ask for their location if absent; do not invent a repository or download URL. Extract documentation and read README.md, docs/PAIRING.md and docs/IMPROVEMENT-LEADERBOARD.md.
2. Check for existing Presidential Link processes. Do not replace a running host or interrupt active work silently. Install the Apple Silicon application into /Applications and verify version 0.4.0 and its ad hoc signature. Do not disable Gatekeeper globally or delete application state. The packaged app does not need a source Python environment.
3. Check Tailscale installation, connected state and this mini's current IPv4 address. Preserve its route/exit-node settings. Ask for interactive sign-in only if needed. Do not assume an old IP is still correct.
4. Open the app. In Host & settings select this mini's Tailscale IPv4, port 9417, shared root equal to my home folder, and a recognizable device name. Explicitly enable keeping this user-started host running after the controller closes, then start hosting and pairing. This does not install a login/boot service.
5. If native UI interaction is unavailable, use scripts/Start-Mac-Host.command from the source archive to start the installed packaged host in a separate visible Terminal window. Keep that window open; clearly report that this externally started process is managed separately from the UI's managed-host buttons. Do not leave this Codex turn sleeping to keep it alive.
6. Verify port readiness. Report the HTTPS address, full SHA-256 certificate fingerprint and current one-use pairing code privately in this chat. Never put codes or tokens in source files. Codes expire after ten minutes; if I am not ready, tell me how to renew pairing later without claiming it succeeded.
7. Guide any required Screen Recording and Accessibility permission actions for the actual host process. Report manual steps, required restart and actual permission state. Do not claim physical keyboard/mouse control was tested without doing it.
8. If source Python is available, optionally run scripts/check_host.py with the project-local environment for read-only diagnostics. Capture fresh Gemini CLI version errors if present. Do not spend time guessing old errors, modify provider settings or launch model sessions.
9. After authenticated pairing is actually completed, configure the team as “Mac mini — Main development” with coordination, planning, implementation and integration responsibilities. Register distinct Codex planner/representative, implementer and reviewer agents if the supported UI/API is available. Otherwise list the precise remaining configuration steps. Do not invent capability evidence.
10. Use a shared logical project name to map existing clones when I identify the repository. Do not initialize, commit or alter an unrelated project. New v0.4 tasks should default to one concurrent contribution and 12,000 history characters; these controls do not impose a financial cap.

Do not start other model runs, purchase credits, switch to API billing, copy provider credentials, merge/push code, change router port forwarding, or install automatic startup services.

Finish with installed version/path, process and bind address, pairing details, verified checks, manual actions and remaining blockers. Distinguish host readiness, authenticated pairing, physical remote control and live agent collaboration. End when complete; no indefinite sleep or polling.
```

## Windows GPU workstation

Transfer `Presidential-Link-source.zip`. The Mac application archive cannot run on Windows.

```text
Install and configure Presidential Link on this Windows GPU workstation. Perform the installation and bounded checks, not just give instructions.

This PC handles Windows, GPU and heavier specialist tasks. My MacBook controls it remotely and my Mac mini normally coordinates coding tasks. They may be on different networks. Codex is already installed. Preserve existing projects, provider credentials, network settings and Presidential Link state.

1. Locate Presidential-Link-0.4.0-source.zip in Downloads or this workspace. Ask for its location if absent; do not invent a download URL or repository. Extract it into a stable user-owned folder and read README.md, docs/PAIRING.md, docs/IMPROVEMENT-LEADERBOARD.md and the Windows setup scripts.
2. Verify Git and a compatible Python 3.11+ installation; prefer a supported Python 3.12 installation when available. Install missing prerequisites only through trusted official methods, preserving existing environments. Do not overwrite a running Presidential Link host or interrupt active jobs silently.
3. Run scripts\Setup.ps1 and verify installed application version 0.4.0 and pip dependency consistency. If execution policy blocks the script, use the equivalent explicit commands in README.md; do not weaken machine-wide policy.
4. Check Tailscale installation, connection and this PC's current IPv4 address, preserving existing settings. Ask for interactive sign-in only when required.
5. Launch scripts\Start-Controller.ps1. In Host & settings choose this PC's Tailscale IPv4, port 9417, my user home as shared root and name “Windows Workstation.” Explicitly enable keeping this user-started host running after the controller closes and start host/pairing. No login/boot service is included.
6. If UI interaction is unavailable, launch scripts\Start-Agent.ps1 -Listen <THIS-PC-TAILSCALE-IP> -Port 9417 -Root $env:USERPROFILE -Name 'Windows Workstation' -Pair in a separate visible PowerShell window that stays open. Report that an externally started host is managed separately from the controller's managed-host controls. Do not keep this Codex turn sleeping.
7. Verify port readiness. If blocked, diagnose Windows Firewall/Tailscale access and propose or apply only the narrowly scoped rule needed for this host and my controller. Do not disable the firewall, open a public interface or configure router forwarding. Report any required administrative action.
8. Run .\.venv\Scripts\python.exe scripts\check_host.py for read-only readiness diagnostics. Check nvidia-smi separately. CLI discovery/version and GPU detection do not prove provider authentication or model competence.
9. Report https://TAILSCALE-IP:9417, the complete certificate SHA-256 fingerprint and current one-use pairing code privately in this chat. Never save codes/tokens in the repository. Codes expire after ten minutes; explain renewal if I am not ready. Do not claim pairing without a successful authenticated exchange.
10. After pairing, configure “Windows — Specialist workstation” with Windows compatibility, GPU workloads and heavier tests/builds as responsibilities. Register distinct Codex specialist and reviewer/tester identities where supported; otherwise report exact remaining UI actions. Do not fabricate capability evidence or start model work.
11. Map an existing project clone only when I identify it, using the same logical project name as the mini. Keep paths specific to this PC. New tasks should use one concurrent contribution and 12,000 history characters by default; these are workload controls, not billing caps.

Do not purchase credits, switch to API billing, copy provider credentials, automatically launch other models, merge/push code, alter unrelated projects, or install automatic startup services.

Finish with installed paths/version, host process/bind address, pairing details, CLI/GPU results and manual actions. Explicitly separate local readiness from actual remote desktop and live cross-device collaboration tests. End when complete; no indefinite sleep or polling.
```

## Controller pairing

On the MacBook, use **Pair device** with each host's current HTTPS address and code. Compare the entire fingerprint against the host's output before trusting it. After connecting, start with monitoring, a small file transfer and a terminal, then desktop permissions and a deliberately small agent task. Never share login passwords or provider API keys in a handoff.
