# Implementation roadmap

## Confirmed collaboration target

The implemented v0.3 architecture is [teams of agents across devices](AGENT-TEAMS-PLAN.md): device teams with responsibilities, registered agents and capability evidence, representatives, direct specialist routing, durable delivery receipts, reviewed patch transfer and coordinator checkpoints. Live acceptance on the actual physical machines remains required.

## v0.4 personal-use improvement batch

Implemented: truthful local/pending/paired device states; read-only connection reports and host check script; persistent host preferences and optional detached hosting across controller closure; managed stop/restart; per-room concurrency and history controls; prepared-prompt observations (not account billing); logical clone mapping and revision comparison; explicit acceptance checks/manual device evidence; skill dependency presence checks; controller-side transfer pacing; detected listening ports; and a ranked leaderboard containing development and during-use Codex estimates. See [the leaderboard](IMPROVEMENT-LEADERBOARD.md).

Physical pairing, input/latency measurements and a live cross-device provider task remain pending access to the real hosts. Login/boot services, advanced terminal persistence and OS credential vaults are not included in this batch.

## Personal alpha delivered in this repository

- Native Qt controller and separately runnable macOS/Windows device agent.
- Flexible device roles: Mac mini main host, RTX workstation specialist host, MacBook primary controller.
- Authenticated real services for terminals, metrics, files, previews, desktop transport, and skill copies.
- Manual provider launches and provider-neutral Git worktrees/handoffs.
- Host-based persistent task rooms, selected-agent messaging/delegation, parallel contributions, bounded headless CLI jobs, scoped runner credentials, and per-participant worktrees.
- Source launchers, installation scripts, automated integration checks, and Mac app packaging.

## Required before calling this the complete personal product

1. Install and pair a physical macOS host, Windows GPU workstation, and laptop controller. Test all primary connection directions and diagnose provider CLIs from fresh error reports.
2. Verify physical input, display geometry, keyboard layouts/IME, Retina text, multiple monitors, reconnect, large files and long-running coding sessions on each machine.
3. Replace/extend capture and encoding with ScreenCaptureKit/VideoToolbox on Mac and native Windows capture/NVENC. Benchmark input-to-display median and tail latency, text clarity, CPU usage, battery use and file-transfer interference. Current control-channel RTT is insufficient for these conclusions.
4. Add audio, OS credential-vault storage, durable preferences, configurable bandwidth scheduling, robust terminal history/rendering, and installation/startup service lifecycle.
5. Test home Ethernet/Wi-Fi, travel networks, Tailscale direct/relayed paths, suspend/resume, permission changes, session revocation and disconnect during every active operation. Provide per-device recovery instructions.

## Required collaboration expansion

- Complete physical-device and live-provider acceptance of the device-team, representative, individual-routing, capability and recovery features in [the team plan](AGENT-TEAMS-PLAN.md).

- Git remote/clone mapping and explicit fetch/push/review flows, with conflict reporting.
- Skill inventory/import for selected user-owned global skills, dependencies and provider adapters.
- Richer task/handoff records and provider-specific resume adapters, using supported interfaces.
- Live acceptance testing of task dispatch with the actual Codex, Gemini, Antigravity and future Claude installations; richer structured artifacts and provider-specific approval/resume adapters.
- Provider chat histories, authentication tokens, approval settings and proprietary plugin packages are not general-purpose sync data.

## Public product gate

Signed/notarized installers, signed updates, a complete threat model and external security review, dependency/license and distribution review, onboarding outside a personal tailnet, account/device lifecycle, optional relay operations, crash recovery, accessibility and support tooling. No public release has been made.
